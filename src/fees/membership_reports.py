"""Confirmed association membership reports; no transmission or financial effects."""

import hashlib
import hmac
import json
from copy import copy

from django import forms
from django.conf import settings
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import OuterRef, Q, Subquery
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.crypto import constant_time_compare, salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods

from accounts import role_admin
from accounts.permissions import PermissionCode
from members import member_admin, reporting_clock
from members.models import (
    ColonyCountRevision,
    ColonyReportingYear,
    Member,
    Membership,
    MembershipStatusPeriod,
)
from payments import access

from .forms import date_field
from .models import (
    AnnualSelection,
    AssociationReport,
    AssociationReportCoverage,
    AssociationReportRow,
    FeeAudit,
    FeeItem,
)
from .report_baseline import MAX_REPORTS, compare_snapshot, effective_snapshot, report_history

MAX_MEMBERS = 250
MAX_HISTORY_ROWS = 5000
LEGACY_ATTESTATION_TOKEN_AGE = 30 * 60
LEGACY_ATTESTATION_SALT = "fees.legacy-membership-report-attestation.v1"
LEGACY_REVIEW_SALT = "fees.legacy-membership-report-review.v1"
MAX_LEGACY_REVIEW_BYTES = 2 * 1024 * 1024


class ReportForm(forms.Form):
    reporting_date = date_field("Mitgliedschaftsstichtag", required=True)
    occurred_on = date_field("Datum der tatsächlichen Meldung", required=True)
    recipient = forms.CharField(label="Tatsächlicher Empfänger", max_length=180,
                                widget=forms.TextInput(attrs={"readonly": True}))
    kind = forms.ChoiceField(label="Meldeart", widget=forms.HiddenInput, choices=[
        (AssociationReport.Kind.FULL, "Vollmeldung"),
        (AssociationReport.Kind.PARTIAL, "Teilmeldung"),
    ])
    predecessor = forms.IntegerField(label="Basis-Meldung", required=False, min_value=1, widget=forms.HiddenInput)
    reference = forms.CharField(label="Externe Belegreferenz", max_length=160)
    original_reviewed = forms.BooleanField(
        label="Original der eingereichten Meldung geprüft", required=False,
    )
    digest = forms.CharField(widget=forms.HiddenInput)
    signature = forms.CharField(widget=forms.HiddenInput, required=False)
    confirm = forms.BooleanField(
        label="Ich bestätige, dass genau die angezeigten Daten tatsächlich gemeldet wurden.", required=False,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["reporting_date"].widget.attrs["readonly"] = True

    def clean(self):
        data = super().clean()
        if data.get("occurred_on") and data["occurred_on"] > reporting_clock.today():
            self.add_error("occurred_on", "Das Datum darf nicht in der Zukunft liegen.")
        return data


class LegacyAttestationForm(forms.Form):
    external_reference = forms.CharField(
        label="Referenz des externen Originals", max_length=160,
        help_text="Das Original bleibt außerhalb des Portals und wird hier nicht hochgeladen.",
    )
    external_count = forms.IntegerField(
        label="Im Original ausgewiesene Anzahl", min_value=0, max_value=MAX_MEMBERS,
    )
    confirm_all = forms.BooleanField(required=True)


def report_rows(campaign, day):
    """Bounded projection of current evidence for members effective at the selected date."""
    effective = Q(valid_from__lte=day, superseded=False) & (Q(valid_until__isnull=True) | Q(valid_until__gt=day))
    status = MembershipStatusPeriod.objects.filter(effective, member_id=OuterRef("pk"),
                                                    status__in=["active", "suspended"])
    membership = Membership.objects.filter(effective, member_id=OuterRef("pk"))
    revision = ColonyCountRevision.objects.filter(report__member_id=OuterRef("pk"), report__reporting_year=campaign,
                                                   reference_date__lte=day).order_by("-reported_at", "-pk")
    # This is a current working projection, not a reconstruction of past database
    # state. A selection has no business-effective date; created_at is evidence of
    # local recording, not an effective date for the selected reporting deadline.
    selection = AnnualSelection.objects.filter(
        member_id=OuterRef("pk"), campaign=campaign,
    ).order_by("-number")
    members = Member.objects.annotate(
        effective_status=Subquery(status.values("status")[:1]),
        type_name=Subquery(membership.values("membership_type__name")[:1]),
        count=Subquery(revision.values("count")[:1]),
        revision_id=Subquery(revision.values("pk")[:1]),
        selection_id=Subquery(selection.values("pk")[:1]),
        selection_items=Subquery(selection.values("items")[:1]),
    ).filter(effective_status__isnull=False).order_by("family_name", "given_names", "pk")
    records = list(members.values("id", "member_number", "given_names", "family_name", "organization_name",
                                  "person_kind", "effective_status", "type_name", "count", "revision_id",
                                  "selection_id", "selection_items")[:MAX_MEMBERS + 1])
    if len(records) > MAX_MEMBERS:
        raise ValidationError("Meldegrenze überschritten; es wird kein unvollständiger Stand gespeichert.")
    item_ids = {item for row in records for item in (row["selection_items"] or [])}
    names = dict(FeeItem.objects.filter(pk__in=item_ids).values_list("pk", "name"))
    for row in records:
        row["id"] = str(row["id"])
        items = row.pop("selection_items")
        # A missing catalog entry is not an implicit empty selection.
        row["insurance"] = ([{"id": item, "name": names.get(item, "Unbekannte Option")} for item in items]
                            if items is not None else None)
    return records


def confirmation_signature(campaign, user, data):
    """Bind the final confirmation to the authenticated actor and all displayed inputs."""
    payload = json.dumps([
        str(campaign.pk), str(user.pk), data["reporting_date"].isoformat(), data["occurred_on"].isoformat(),
        data["recipient"], data["kind"], data["predecessor"], data["reference"], data["digest"],
        sorted(data["selected"]), data["original_reviewed"], sorted(data["coverage"]),
    ], ensure_ascii=False, separators=(",", ":"))
    return salted_hmac("fees.membership-report-confirmation", payload, algorithm="sha256").hexdigest()


def previous_snapshot(campaign, recipient, reports, predecessor):
    if not reports and predecessor is None:
        return None, None
    predecessors = {report.predecessor_id for report in reports}
    heads = [report for report in reports if report.pk not in predecessors]
    if len(heads) != 1 or heads[0].pk != predecessor:
        raise ValidationError("Bitte den aktuellen eindeutigen Meldestand als Basis auswählen.")
    rows_by_report = {report.pk: [] for report in reports}
    coverage_by_report = {report.pk: [] for report in reports}
    stored = AssociationReportRow.objects.filter(report_id__in=rows_by_report).order_by("report_id", "pk")
    for index, row in enumerate(stored[:MAX_HISTORY_ROWS + 1].iterator(chunk_size=500)):
        if index >= MAX_HISTORY_ROWS:
            raise ValidationError("Der Meldeverlauf ist für einen sicheren Vergleich zu umfangreich.")
        entries = rows_by_report[row.report_id]
        entries.append(row)
        if len(entries) > MAX_MEMBERS:
            raise ValidationError("Ein Meldestand überschreitet die sichere Meldegrenze.")
    coverage_links = list(
        AssociationReportCoverage.objects.filter(anchor_id__in=rows_by_report)
        .select_related("legacy_report").order_by("anchor_id", "legacy_report_id")[:MAX_REPORTS + 1]
    )
    if len(coverage_links) > MAX_REPORTS:
        raise ValidationError("Die Altberichts-Abdeckung überschreitet die sichere Meldegrenze.")
    for link in coverage_links:
        coverage_by_report[link.anchor_id].append(link.legacy_report)
    for report in reports:
        if report.kind == AssociationReport.Kind.UNKNOWN:
            continue
        rows = rows_by_report[report.pk]
        if (report.snapshot_evidence_status != "verified" or report.snapshot_count is None
                or report.snapshot_digest is None or report.snapshot_digest_version != 2
                or report.snapshot_key_id is None):
            raise ValidationError("Für diesen historischen Meldestand fehlt ein geprüfter Integritätsnachweis; bitte manuell dokumentiert klären.")
        if len(rows) != report.snapshot_count:
            raise ValidationError("Ein Meldestand ist unvollständig oder beschädigt; Vergleich und Nachmeldung bleiben gesperrt.")
        for row in rows:
            if not valid_snapshot_payload(row.snapshot, row.member_id):
                raise ValidationError("Ein Meldestand enthält beschädigte oder unvollständige Angaben; Vergleich bleibt gesperrt.")
        matching_key = next(
            (key for key_id, key in settings.MEMBERSHIP_REPORT_HMAC_KEYS
             if key_id == report.snapshot_key_id),
            None,
        )
        if matching_key is None:
            raise ValidationError("Der Schlüssel für diesen Integritätsnachweis ist nicht verfügbar; Vergleich bleibt gesperrt.")
        if not constant_time_compare(
            snapshot_digest(report, rows, key=matching_key, coverage=coverage_by_report[report.pk]),
            report.snapshot_digest,
        ):
            raise ValidationError("Ein Meldestand ist unvollständig oder beschädigt; Vergleich und Nachmeldung bleiben gesperrt.")
    snapshot = effective_snapshot(reports, rows_by_report, campaign_id=campaign.pk, recipient=recipient)
    if len(snapshot) > MAX_MEMBERS:
        raise ValidationError("Der wirksame Meldestand überschreitet die sichere Meldegrenze.")
    return snapshot, heads[0].reference


def valid_snapshot_payload(payload, member_id):
    expected = {"id", "member_number", "given_names", "family_name", "organization_name", "person_kind",
                "effective_status", "type_name", "count", "revision_id", "selection_id", "insurance"}
    if not isinstance(payload, dict) or set(payload) != expected or payload["id"] != str(member_id):
        return False
    string_fields = ("member_number", "given_names", "family_name", "organization_name", "person_kind",
                     "effective_status")
    if any(not isinstance(payload[field], str) for field in string_fields):
        return False
    if payload["type_name"] is not None and not isinstance(payload["type_name"], str):
        return False
    if payload["effective_status"] not in ("active", "suspended"):
        return False
    if payload["person_kind"] not in {"unknown", "adult", "minor", "legal"}:
        return False
    if (payload["count"] is None) != (payload["revision_id"] is None):
        return False
    if payload["count"] is not None and (
        not isinstance(payload["count"], int) or isinstance(payload["count"], bool) or payload["count"] < 0
    ):
        return False
    for field in ("revision_id", "selection_id"):
        if payload[field] is not None and (
            not isinstance(payload[field], (str, int)) or isinstance(payload[field], bool)
            or payload[field] == "" or (isinstance(payload[field], int) and payload[field] < 1)
        ):
            return False
    insurance = payload["insurance"]
    return insurance is None or (
        isinstance(insurance, list)
        and all(isinstance(item, dict) and set(item) == {"id", "name"}
                and isinstance(item["id"], (str, int)) and not isinstance(item["id"], bool)
                and item["id"] != "" and not (isinstance(item["id"], int) and item["id"] < 1)
                and isinstance(item["name"], str) for item in insurance)
        and len({item["id"] for item in insurance}) == len(insurance)
    )


def snapshot_digest(report, rows, *, key=None, coverage=None):
    """Authenticate the complete immutable report envelope, coverage, and sorted snapshot set."""
    digest_version = report.snapshot_digest_version
    key_id = report.snapshot_key_id
    if key is None:
        key = next((value for candidate, value in settings.MEMBERSHIP_REPORT_HMAC_KEYS
                    if candidate == key_id), None)
    if key is None:
        raise ValidationError("Der Schlüssel für diesen Integritätsnachweis ist nicht verfügbar.")
    if coverage is None:
        coverage = list(
            report.legacy_coverage.select_related("legacy_report").order_by("legacy_report_id")
        )
    else:
        coverage = list(coverage)
    covered_reports = [
        item.legacy_report if isinstance(item, AssociationReportCoverage) else item
        for item in coverage
    ]
    payload = {
        "version": digest_version,
        "report": {
            "id": str(report.pk),
            "campaign_id": report.campaign_id,
            "recipient": report.recipient,
            "kind": report.kind,
            "predecessor_id": report.predecessor_id,
            "reporting_date": report.reporting_date.isoformat(),
            "occurred_on": report.occurred_on.isoformat(),
            "reference": report.reference,
            "actor_id": report.actor_id,
            "created_at": report.created_at.isoformat(),
            "original_reviewed": report.original_reviewed,
            "snapshot_count": report.snapshot_count,
            "snapshot_key_id": key_id,
            "coverage": [
                {
                    "id": str(item.pk),
                    "campaign_id": item.campaign_id,
                    "recipient": item.recipient,
                    "kind": item.kind,
                    "predecessor_id": item.predecessor_id,
                    "reporting_date": item.reporting_date.isoformat(),
                    "occurred_on": item.occurred_on.isoformat(),
                    "reference": item.reference,
                    "actor_id": item.actor_id,
                    "created_at": item.created_at.isoformat(),
                    "original_reviewed": item.original_reviewed,
                }
                for item in sorted(covered_reports, key=lambda report: report.pk)
            ],
        },
        "rows": sorted(
            ([str(row.member_id), row.snapshot] for row in rows),
            key=lambda item: item[0],
        ),
    }
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    message = b"imkerverein:fees:association-report-snapshot:v2\0" + canonical.encode("utf-8")
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def report_comparison(campaign, day, recipient, kind, *, predecessor, selected=()):
    """Build the same bounded comparison for preview and transactional validation."""
    if kind not in (AssociationReport.Kind.FULL, AssociationReport.Kind.PARTIAL):
        raise ValidationError("Bitte eine gültige Meldeart auswählen.")
    reports, uncovered = report_history(campaign, recipient)
    if kind == AssociationReport.Kind.PARTIAL and (not reports or uncovered):
        raise ValidationError("Ohne belegte Vollmeldung und Abdeckung aller Altberichte bleibt der Vergleich offen.")
    snapshot, basis_reference = previous_snapshot(campaign, recipient, reports, predecessor)
    rows = report_rows(campaign, day)
    comparison = None if snapshot is None or uncovered else compare_snapshot(snapshot, rows)
    if kind == AssociationReport.Kind.FULL:
        if selected:
            raise ValidationError("Eine Vollmeldung erlaubt keine Auswahl einzelner Fälle.")
        included = rows
    else:
        included = selected_cases(comparison, selected, len(snapshot))
    legacy_evidence = [[report.pk, report.reference, report.reporting_date.isoformat(), report.occurred_on.isoformat()]
                       for report in uncovered]
    payload = json.dumps([day.isoformat(), recipient, kind, predecessor, rows, comparison,
                          sorted(selected), legacy_evidence],
                         sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    digest = salted_hmac("fees.membership-report-preview", payload, algorithm="sha256").hexdigest()
    return rows, comparison, included, digest, uncovered, basis_reference


def selected_cases(comparison, selected, snapshot_size):
    candidates = comparison["added"] + comparison["changed"]
    candidate_ids = {row["id"] for row in candidates}
    if len(selected) != len(set(selected)) or not set(selected) <= candidate_ids:
        raise ValidationError("Die Auswahl ist ungültig oder nicht mehr aktuell. Bitte erneut auswählen.")
    if snapshot_size + sum(row["id"] in selected for row in comparison["added"]) > MAX_MEMBERS:
        raise ValidationError("Der wirksame Meldestand würde die sichere Meldegrenze überschreiten.")
    return [row for row in candidates if row["id"] in selected]


def validate_submission(campaign, data):
    day, occurred_on = data["reporting_date"], data["occurred_on"]
    if day.year != campaign.pk or day > occurred_on or occurred_on > reporting_clock.today():
        raise ValidationError("Der Stichtag muss im Meldejahr liegen und darf nicht nach dem Meldedatum liegen.")
    _, _, included, digest, uncovered, basis_reference = report_comparison(
        campaign, day, data["recipient"], data["kind"], predecessor=data["predecessor"], selected=data["selected"],
    )
    if not constant_time_compare(digest, data["digest"]):
        raise ValidationError("Die Daten haben sich geändert. Bitte die Vorschau erneut prüfen.")
    if data["kind"] == AssociationReport.Kind.PARTIAL and not included:
        raise ValidationError("Bitte mindestens einen tatsächlich gemeldeten Fall auswählen.")
    if sorted(data["coverage"]) != sorted(str(legacy.pk) for legacy in uncovered):
        raise ValidationError("Bitte die Abdeckung jedes offenen Altberichts einzeln bestätigen.")
    if (data["predecessor"] is None or uncovered) and not data["original_reviewed"]:
        raise ValidationError("Bitte die Prüfung des Originals der eingereichten Vollmeldung bestätigen.")
    if data["kind"] == AssociationReport.Kind.PARTIAL and data["original_reviewed"]:
        raise ValidationError("Die Bestätigung der Originalprüfung ist hier nur für Vollmeldungen vorgesehen.")
    if any(legacy.occurred_on >= occurred_on for legacy in uncovered) or AssociationReport.objects.filter(
        campaign=campaign, recipient=data["recipient"], pk=data["predecessor"], occurred_on__gte=occurred_on,
    ).exists():
        raise ValidationError(
            "Die zeitliche Reihenfolge ist nicht eindeutig belegt. Gleich datierte oder spätere "
            "Meldungen können nicht abgedeckt werden; der Vergleich bleibt offen."
        )
    return included, uncovered, basis_reference


@transaction.atomic
def record_report(request, campaign, data):
    role_admin.lock_control()
    actor = member_admin.actor_for(request, lock=True)
    access.require(request, manage=True)
    member_scopes = member_admin.scopes_many(request, PermissionCode.MEMBERS_READ, PermissionCode.MEMBERS_MANAGE)
    if not any(scope is None for scope in member_scopes.values()):
        raise PermissionDenied
    if actor is None:
        raise PermissionDenied
    if not data["confirm"] or not constant_time_compare(
        data["signature"], confirmation_signature(campaign, request.user, data)
    ):
        raise ValidationError("Bitte die vollständigen Angaben erneut prüfen und bestätigen.")
    campaign = ColonyReportingYear.objects.select_for_update().get(pk=campaign.pk)
    history = AssociationReport.objects.filter(campaign=campaign, recipient=data["recipient"])
    if history.filter(reference=data["reference"]).exists():
        raise ValidationError("Diese Belegreferenz wurde bereits erfasst.")
    if history.count() >= MAX_REPORTS:
        raise ValidationError("Der Meldeverlauf hat die Grenze von 250 Meldungen erreicht; bitte dokumentiert klären.")
    included, uncovered, _ = validate_submission(campaign, data)
    if AssociationReportRow.objects.filter(report__in=history).count() + len(included) > MAX_HISTORY_ROWS:
        raise ValidationError("Der Meldeverlauf hat die Grenze von 5.000 Snapshotzeilen erreicht; bitte dokumentiert klären.")
    if not settings.MEMBERSHIP_REPORT_HMAC_KEYS:
        raise ValidationError("Der unabhängige Integritätsschlüssel ist nicht konfiguriert; die Meldung wurde nicht gespeichert.")
    day = data["reporting_date"]
    report = AssociationReport.objects.create(
        campaign=campaign, reporting_date=day, occurred_on=data["occurred_on"],
        recipient=data["recipient"], reference=data["reference"], actor=actor,
        kind=AssociationReport.Kind.UNKNOWN, predecessor=None, original_reviewed=False,
        snapshot_evidence_status="legacy",
    )
    AssociationReportRow.objects.bulk_create([
        AssociationReportRow(report=report, member_id=row["id"], snapshot=row) for row in included
    ])
    report.snapshot_count = len(included)
    report.snapshot_digest_version = 2
    report.snapshot_key_id, active_key = settings.MEMBERSHIP_REPORT_HMAC_KEYS[0]
    report.kind = data["kind"]
    report.predecessor_id = data["predecessor"]
    report.original_reviewed = data["original_reviewed"]
    report.snapshot_evidence_status = "verified"
    AssociationReportCoverage.objects.bulk_create([
        AssociationReportCoverage(anchor=report, legacy_report=legacy) for legacy in uncovered
    ])
    report.snapshot_digest = snapshot_digest(
        report, list(report.rows.order_by("pk")), key=active_key, coverage=uncovered,
    )
    report.save(update_fields=[
        "kind", "predecessor", "original_reviewed", "snapshot_count", "snapshot_digest",
        "snapshot_digest_version", "snapshot_key_id", "snapshot_evidence_status",
    ])
    FeeAudit.objects.create(target_kind="association_report", target_id=report.pk, action="create", before={},
                            after={"reporting_date": day.isoformat(), "occurred_on": data["occurred_on"].isoformat(),
                                    "recipient": report.recipient, "reference": report.reference,
                                    "kind": report.kind, "predecessor": report.predecessor_id,
                                    "original_reviewed": report.original_reviewed,
                                    "covered_count": len(uncovered),
                                    "covered_reports": [{"id": legacy.pk, "reference": legacy.reference}
                                                        for legacy in uncovered],
                                    "members": len(included), "sha256": data["digest"]},
                             reason="Einreichung der Verbandsmeldung bestätigt", actor=actor)
    return report


def build_preview(campaign, inputs, filters, *, action):
    if action is None and ("selected" in inputs or "coverage" in inputs):
        raise ValidationError("Die Fall- und Altberichtsauswahl muss geschützt per Formular erfolgen.")
    day = ReportForm.base_fields["reporting_date"].clean(filters["day"])
    if day.year != campaign.pk or day > reporting_clock.today():
        raise ValidationError("Der Stichtag muss im Meldejahr liegen und darf nicht zukünftig sein.")
    recipient = ReportForm.base_fields["recipient"].clean(filters["recipient"])
    kind = ReportForm.base_fields["kind"].clean(filters["kind"])
    predecessor = ReportForm.base_fields["predecessor"].clean(filters["predecessor"])
    selected = inputs.getlist("selected") if action else []
    if action == "select":
        if kind != AssociationReport.Kind.PARTIAL:
            raise ValidationError("Die Auswahl ist nur für Teilmeldungen möglich.")
        _, _, _, original_digest, _, _ = report_comparison(campaign, day, recipient, kind, predecessor=predecessor)
        if not constant_time_compare(original_digest, inputs.get("digest", "")):
            raise ValidationError("Die Daten haben sich geändert. Bitte die Vorschau erneut prüfen.")
    rows, comparison, included, digest, uncovered, _ = report_comparison(
        campaign, day, recipient, kind, predecessor=predecessor, selected=selected,
    )
    if action in ("prepare", "save") and not constant_time_compare(digest, inputs.get("digest", "")):
        raise ValidationError("Die Daten haben sich geändert. Bitte die Vorschau erneut prüfen.")
    initial = {
        "reporting_date": day, "recipient": recipient, "kind": kind, "predecessor": predecessor, "digest": digest,
    }
    return {
        "preview": initial, "rows": rows, "comparison": comparison, "included": included, "uncovered": uncovered,
        "review_required": kind == AssociationReport.Kind.FULL and (predecessor is None or bool(uncovered)),
    }


def saved_report_context(request, campaign):
    report_id = request.GET.get("bericht")
    if not report_id:
        return {}
    if not report_id.isdecimal():
        raise Http404
    saved = get_object_or_404(AssociationReport.objects.select_related("actor"), campaign=campaign, pk=report_id)
    saved_rows = Paginator(saved.rows.order_by("pk"), 25).get_page(request.GET.get("seite"))
    saved_coverage = saved.legacy_coverage.filter(
        legacy_report__campaign=campaign, legacy_report__recipient=saved.recipient,
        legacy_report__kind=AssociationReport.Kind.UNKNOWN, legacy_report__occurred_on__lt=saved.occurred_on,
    ).values_list("legacy_report__reference", "legacy_report__occurred_on").order_by(
        "legacy_report__occurred_on", "legacy_report__reference",
    )[:MAX_REPORTS] if saved.original_reviewed else ()
    attestation = FeeAudit.objects.filter(
        target_kind="association_report", target_id=saved.pk, action="attest_original",
    ).select_related("actor").order_by("-pk").first()
    return {
        "saved": saved, "saved_rows": saved_rows, "saved_coverage": saved_coverage,
        "saved_attestation": attestation,
    }


def require_report_manager(request, *, lock=False):
    """Recheck the global finance right and global member scope for each request."""
    if lock:
        role_admin.lock_control()
    actor = member_admin.actor_for(request, lock=lock)
    if actor is None:
        raise PermissionDenied
    access.require(request, manage=True)
    member_scopes = member_admin.scopes_many(
        request, PermissionCode.MEMBERS_READ, PermissionCode.MEMBERS_MANAGE,
    )
    if not any(scope is None for scope in member_scopes.values()):
        raise PermissionDenied
    return actor


def legacy_report_review_data(campaign, report, *, lock=False, allow_verified=False):
    """Bound and validate the exact old report rows and both coverage directions."""
    if report.campaign_id != campaign.pk or report.kind not in {
        AssociationReport.Kind.FULL, AssociationReport.Kind.PARTIAL,
    }:
        raise ValidationError("Unbekannte oder nicht zuordenbare Altmeldungen bleiben unverändert gesperrt.")
    if (report.reporting_date.year != campaign.pk
            or report.reporting_date > report.occurred_on
            or report.occurred_on > reporting_clock.today()
            or not report.recipient.strip() or not report.reference.strip()):
        raise ValidationError("Meldejahr oder zeitliche Reihenfolge des Altberichts ist ungültig.")
    if report.snapshot_evidence_status == "legacy":
        if any((report.snapshot_count is not None, report.snapshot_digest is not None,
                report.snapshot_digest_version is not None, report.snapshot_key_id is not None)):
            raise ValidationError("Der Altbericht hat widersprüchliche Integritätsfelder und bleibt gesperrt.")
    elif not (allow_verified and report.snapshot_evidence_status == "verified"
              and report.snapshot_count is not None and report.snapshot_digest is not None
              and report.snapshot_digest_version == 2 and report.snapshot_key_id is not None):
        raise ValidationError("Nur ein unveränderter bekannter Altbericht ohne Integritätsnachweis kann geprüft werden.")

    known, _uncovered = report_history(campaign, report.recipient)
    if len(known) > MAX_REPORTS or report.pk not in {item.pk for item in known}:
        raise ValidationError("Der Altbericht lässt sich keinem begrenzten, eindeutigen Empfänger-Meldeverlauf zuordnen.")
    known_ids = [item.pk for item in known]
    known_query = AssociationReport.objects.filter(pk__in=known_ids).order_by("pk")
    if lock:
        known_query = known_query.select_for_update()
    known = list(known_query)
    by_id = {item.pk: item for item in known}
    if report.pk not in by_id:
        raise ValidationError("Der Altbericht wurde während der Prüfung geändert.")
    report = by_id[report.pk]

    successors = {}
    roots = []
    for item in known:
        if (item.reporting_date.year != campaign.pk or item.reporting_date > item.occurred_on
                or item.occurred_on > reporting_clock.today()
                or not item.recipient.strip() or not item.reference.strip()):
            raise ValidationError("Der Empfänger-Meldeverlauf enthält ungültige Datumsangaben.")
        if item.kind == AssociationReport.Kind.PARTIAL and item.original_reviewed:
            raise ValidationError("Die Originalprüfungsmarkierung ist für eine Teilmeldung unzulässig.")
        if item.predecessor_id is None:
            roots.append(item)
            continue
        predecessor = by_id.get(item.predecessor_id)
        if predecessor is None or item.predecessor_id in successors:
            raise ValidationError("Die Vorgänger-Meldekette ist unvollständig oder verzweigt.")
        if predecessor.occurred_on >= item.occurred_on:
            raise ValidationError("Die Vorgänger-Meldekette hat keine eindeutige zeitliche Reihenfolge.")
        successors[predecessor.pk] = item
    if len(roots) != 1 or roots[0].kind != AssociationReport.Kind.FULL or not roots[0].original_reviewed:
        raise ValidationError("Eine eindeutige, geprüfte Vollmeldung als Kettenwurzel fehlt.")
    chain_ids = set()
    current = roots[0]
    while current is not None:
        if current.pk in chain_ids:
            raise ValidationError("Die Empfänger-Meldekette ist zyklisch.")
        chain_ids.add(current.pk)
        current = successors.get(current.pk)
    if chain_ids != set(known_ids):
        raise ValidationError("Der Empfänger-Meldeverlauf ist nicht vollständig verkettet.")

    row_query = AssociationReportRow.objects.filter(report_id__in=known_ids).order_by("report_id", "pk")
    if lock:
        row_query = row_query.select_for_update()
    all_rows = list(row_query[: MAX_HISTORY_ROWS + 1])
    if len(all_rows) > MAX_HISTORY_ROWS:
        raise ValidationError("Der Empfänger-Meldeverlauf überschreitet die sichere Prüfgrenze.")
    rows_by_report = {report_id: [] for report_id in known_ids}
    for row in all_rows:
        rows_by_report[row.report_id].append(row)
    rows = rows_by_report[report.pk]
    if len(rows) > MAX_MEMBERS:
        raise ValidationError("Der Altbericht überschreitet die sichere Grenze von 250 Zeilen; eine Attestierung ist gesperrt.")
    if any(not valid_snapshot_payload(row.snapshot, row.member_id) for row in all_rows):
        raise ValidationError("Der Empfänger-Meldeverlauf enthält beschädigte gespeicherte Zeilen; eine Attestierung ist gesperrt.")
    if any(item.kind == AssociationReport.Kind.PARTIAL and not rows_by_report[item.pk] for item in known):
        raise ValidationError("Eine Teilmeldung ohne gespeicherte Fälle bleibt unverifiziert.")

    coverage_query = AssociationReportCoverage.objects.filter(anchor_id__in=known_ids).select_related(
        "legacy_report",
    ).order_by("anchor_id", "pk")
    if lock:
        coverage_query = coverage_query.select_for_update()
    coverage_links = list(coverage_query[: MAX_REPORTS + 1])
    if len(coverage_links) > MAX_REPORTS:
        raise ValidationError("Die Abdeckungsbeziehungen überschreiten die sichere Prüfgrenze.")
    coverage_by_report = {report_id: [] for report_id in known_ids}
    for link in coverage_links:
        coverage_by_report[link.anchor_id].append(link)

    for item in known:
        if item.snapshot_evidence_status == "legacy":
            if any((item.snapshot_count is not None, item.snapshot_digest is not None,
                    item.snapshot_digest_version is not None, item.snapshot_key_id is not None)):
                raise ValidationError("Ein Altbericht in der Meldekette hat widersprüchliche Integritätsfelder.")
            continue
        if (item.snapshot_evidence_status != "verified" or item.snapshot_count is None
                or item.snapshot_count != len(rows_by_report[item.pk]) or item.snapshot_digest is None
                or item.snapshot_digest_version != 2 or item.snapshot_key_id is None):
            raise ValidationError("Ein anderer Stand der Vorgänger-/Nachfolgerkette ist nicht vollständig belegt.")
        item_key = next(
            (key for key_id, key in settings.MEMBERSHIP_REPORT_HMAC_KEYS
             if key_id == item.snapshot_key_id),
            None,
        )
        if item_key is None or not constant_time_compare(
            snapshot_digest(
                item, rows_by_report[item.pk], key=item_key, coverage=coverage_by_report[item.pk],
            ),
            item.snapshot_digest,
        ):
            raise ValidationError("Ein anderer Stand der Vorgänger-/Nachfolgerkette ist beschädigt oder nicht prüfbar.")

    outgoing_query = AssociationReportCoverage.objects.filter(
        anchor_id=report.pk,
    ).select_related("legacy_report").order_by("pk")
    if lock:
        outgoing_query = outgoing_query.select_for_update()
    outgoing = list(outgoing_query[: MAX_REPORTS + 1])
    incoming_query = AssociationReportCoverage.objects.filter(
        legacy_report_id=report.pk,
    ).select_related("anchor").order_by("pk")
    if lock:
        incoming_query = incoming_query.select_for_update()
    incoming = list(incoming_query.order_by("pk")[: MAX_REPORTS + 1])
    if len(outgoing) > MAX_REPORTS or len(incoming) > MAX_REPORTS:
        raise ValidationError("Die Altbericht-Abdeckung überschreitet die sichere Grenze; eine Attestierung ist gesperrt.")
    for link in outgoing:
        legacy = link.legacy_report
        if (link.anchor_id != report.pk or legacy.campaign_id != campaign.pk
                or legacy.recipient != report.recipient or legacy.kind != AssociationReport.Kind.UNKNOWN
                or legacy.reporting_date.year != campaign.pk
                or legacy.reporting_date > legacy.occurred_on
                or legacy.occurred_on > reporting_clock.today()
                or not legacy.recipient.strip() or not legacy.reference.strip()
                or legacy.occurred_on >= report.occurred_on
                or report.kind != AssociationReport.Kind.FULL or not report.original_reviewed):
            raise ValidationError("Die gespeicherte Altbericht-Abdeckung ist widersprüchlich; eine Attestierung ist gesperrt.")
    for link in incoming:
        anchor = link.anchor
        if (link.legacy_report_id != report.pk or anchor.campaign_id != campaign.pk
                or anchor.recipient != report.recipient or anchor.kind != AssociationReport.Kind.FULL
                or not anchor.original_reviewed or report.kind != AssociationReport.Kind.UNKNOWN
                or report.occurred_on >= anchor.occurred_on):
            raise ValidationError("Eine gespeicherte Abdeckungsbeziehung ist widersprüchlich; eine Attestierung ist gesperrt.")
    if not settings.MEMBERSHIP_REPORT_HMAC_KEYS:
        raise ValidationError("Der unabhängige Integritätsschlüssel ist nicht verfügbar; eine Attestierung ist gesperrt.")

    report_for_digest = copy(report)
    report_for_digest.snapshot_count = len(rows)
    report_for_digest.snapshot_digest_version = 2
    report_for_digest.snapshot_key_id = settings.MEMBERSHIP_REPORT_HMAC_KEYS[0][0]
    key_id, active_key = settings.MEMBERSHIP_REPORT_HMAC_KEYS[0]
    digest = snapshot_digest(
        report_for_digest, rows, key=active_key,
        coverage=[link.legacy_report for link in outgoing],
    )
    manifest = {
        "report": {
            "id": report.pk, "campaign_id": report.campaign_id, "kind": report.kind,
            "predecessor_id": report.predecessor_id, "reporting_date": report.reporting_date.isoformat(),
            "occurred_on": report.occurred_on.isoformat(), "recipient": report.recipient,
            "reference": report.reference, "actor_id": str(report.actor_id),
            "created_at": report.created_at.isoformat(), "original_reviewed": report.original_reviewed,
            "snapshot_count": report.snapshot_count, "snapshot_digest": report.snapshot_digest,
            "snapshot_digest_version": report.snapshot_digest_version,
            "snapshot_key_id": report.snapshot_key_id,
            "snapshot_evidence_status": report.snapshot_evidence_status,
        },
        "chain": [legacy_report_metadata(item) for item in known],
        "rows": [
            {
                "id": row.pk, "report_id": row.report_id,
                "member_id": str(row.member_id), "snapshot": row.snapshot,
            }
            for row in rows
        ],
        "outgoing_coverage": [
            {"id": link.pk, "anchor_id": link.anchor_id, "legacy_report_id": link.legacy_report_id,
             "legacy_report_digest": legacy_report_metadata(link.legacy_report)}
            for link in outgoing
        ],
        "incoming_coverage": [
            {"id": link.pk, "anchor_id": link.anchor_id, "legacy_report_id": link.legacy_report_id,
             "anchor_digest": legacy_report_metadata(link.anchor)}
            for link in incoming
        ],
    }
    canonical_manifest = json.dumps(
        manifest, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
    ).encode("utf-8")
    manifest_digest = hashlib.sha256(canonical_manifest).hexdigest()
    encoded_review_bytes = len(canonical_manifest)
    if encoded_review_bytes > MAX_LEGACY_REVIEW_BYTES:
        raise ValidationError(
            "Der vollständige Altbericht überschreitet die sichere Anzeigegröße; eine Attestierung bleibt gesperrt.",
        )
    return {
        "report": report, "chain": known, "rows": rows, "outgoing": outgoing, "incoming": incoming,
        "row_count": len(rows), "key_id": key_id, "digest": digest,
        "manifest_digest": manifest_digest, "encoded_review_bytes": encoded_review_bytes,
    }


def legacy_report_metadata(report):
    return {
        "id": report.pk, "campaign_id": report.campaign_id, "kind": report.kind,
        "predecessor_id": report.predecessor_id, "reporting_date": report.reporting_date.isoformat(),
        "occurred_on": report.occurred_on.isoformat(), "recipient": report.recipient,
        "reference": report.reference, "actor_id": str(report.actor_id),
        "created_at": report.created_at.isoformat(), "original_reviewed": report.original_reviewed,
        "snapshot_count": report.snapshot_count, "snapshot_digest": report.snapshot_digest,
        "snapshot_digest_version": report.snapshot_digest_version,
        "snapshot_key_id": report.snapshot_key_id,
        "snapshot_evidence_status": report.snapshot_evidence_status,
    }


def legacy_review_page_context(
    report, review, *, form=None, confirmation=None, review_token="", error="", blocked=False,
    restart_required=False, verified_existing=False,
):
    if blocked:
        return {
            "report": report, "error": error, "blocked": True, "form": form,
            "restart_required": restart_required,
            "verified_existing": verified_existing,
        }
    exact_rows = [
        {
            "row": row, "snapshot_json": json.dumps(
                row.snapshot, sort_keys=True, ensure_ascii=False, indent=2, allow_nan=False,
            ),
        }
        for row in review["rows"]
    ]
    exact_outgoing = [
        {"link": link, "metadata_json": json.dumps(
            legacy_report_metadata(link.legacy_report), sort_keys=True,
            ensure_ascii=False, indent=2, allow_nan=False,
        )}
        for link in review["outgoing"]
    ]
    exact_incoming = [
        {"link": link, "metadata_json": json.dumps(
            legacy_report_metadata(link.anchor), sort_keys=True,
            ensure_ascii=False, indent=2, allow_nan=False,
        )}
        for link in review["incoming"]
    ]
    return {
        "report": report, "review_rows": exact_rows, "review_count": review["row_count"],
        "review_bytes": review["encoded_review_bytes"],
        "outgoing_coverage": exact_outgoing, "incoming_coverage": exact_incoming,
        "report_metadata_json": json.dumps(
            legacy_report_metadata(report), sort_keys=True,
            ensure_ascii=False, indent=2, allow_nan=False,
        ),
        "chain_metadata_json": json.dumps(
            [legacy_report_metadata(item) for item in review["chain"]],
            sort_keys=True, ensure_ascii=False, indent=2, allow_nan=False,
        ),
        "active_key_id": review["key_id"], "error": error, "form": form,
        "confirmation": confirmation, "review_token": review_token, "blocked": False,
    }


def legacy_review_token_payload(request, campaign, report, review, actor):
    return {
        "version": 1,
        "purpose": "initial-review",
        "campaign_id": campaign.pk,
        "report_id": report.pk,
        "user_id": str(request.user.pk),
        "actor_id": str(actor.pk),
        "scope": ["payments.manage:global", "members.global"],
        "manifest_digest": review["manifest_digest"],
        "snapshot_digest": review["digest"],
        "snapshot_count": review["row_count"],
        "snapshot_key_id": review["key_id"],
    }


def verify_legacy_review_token(token, request, campaign, report, review, actor):
    try:
        payload = signing.loads(
            token, salt=LEGACY_REVIEW_SALT, max_age=LEGACY_ATTESTATION_TOKEN_AGE,
        )
    except signing.BadSignature:
        raise ValidationError("Der zuerst angezeigte Prüfstand ist ungültig oder abgelaufen. Bitte vollständig neu beginnen.") from None
    expected = legacy_review_token_payload(request, campaign, report, review, actor)
    if not isinstance(payload, dict) or any(payload.get(key) != value for key, value in expected.items()):
        raise ValidationError(
            "Bericht, Zeilen, Abdeckung, Person oder Berechtigungsumfang weichen vom zuerst angezeigten Prüfstand ab. Bitte vollständig neu beginnen.",
        )
    return payload


def legacy_attestation_payload(request, campaign, report, review, form_data, actor, review_token):
    return {
        "version": 1,
        "purpose": "final-attestation",
        "campaign_id": campaign.pk,
        "report_id": report.pk,
        "user_id": str(request.user.pk),
        "actor_id": str(actor.pk),
        "scope": ["payments.manage:global", "members.global"],
        "manifest_digest": review["manifest_digest"],
        "snapshot_digest": review["digest"],
        "snapshot_count": review["row_count"],
        "snapshot_key_id": review["key_id"],
        "source_review_token_digest": hashlib.sha256(review_token.encode("ascii")).hexdigest(),
        "external_reference": form_data["external_reference"],
        "external_count": form_data["external_count"],
        "manual_confirmation": True,
    }


@transaction.atomic
def prepare_legacy_attestation(request, campaign_id, report_id, review_token, form_data):
    """Revalidate the first displayed snapshot under current authorization and row locks."""
    actor = require_report_manager(request, lock=True)
    campaign = ColonyReportingYear.objects.select_for_update().filter(pk=campaign_id).first()
    report = AssociationReport.objects.select_for_update().filter(
        pk=report_id, campaign_id=campaign_id,
    ).first()
    if campaign is None or report is None:
        raise Http404
    review = legacy_report_review_data(campaign, report, lock=True)
    verify_legacy_review_token(review_token, request, campaign, report, review, actor)
    if form_data["external_count"] != review["row_count"]:
        raise ValidationError(
            "Die im externen Original angegebene Anzahl stimmt nicht exakt mit den gespeicherten Zeilen überein.",
        )
    payload = legacy_attestation_payload(
        request, campaign, report, review, form_data, actor, review_token,
    )
    confirmation = {
        "token": signing.dumps(payload, salt=LEGACY_ATTESTATION_SALT),
        "source_review_token": review_token,
        "external_reference": form_data["external_reference"],
        "external_count": form_data["external_count"],
        "reviewed_count": review["row_count"],
        "digest": review["digest"],
    }
    return campaign, report, review, confirmation


@transaction.atomic
def record_legacy_attestation(request, campaign_id, report_id, token, review_token):
    actor = require_report_manager(request, lock=True)
    campaign = ColonyReportingYear.objects.select_for_update().filter(pk=campaign_id).first()
    report = AssociationReport.objects.select_for_update().filter(
        pk=report_id, campaign_id=campaign_id,
    ).first()
    if campaign is None or report is None:
        raise Http404
    try:
        payload = signing.loads(
            token, salt=LEGACY_ATTESTATION_SALT, max_age=LEGACY_ATTESTATION_TOKEN_AGE,
        )
    except signing.BadSignature:
        raise ValidationError("Die Prüfbestätigung ist ungültig oder abgelaufen. Bitte erneut prüfen.") from None
    expected_scope = ["payments.manage:global", "members.global"]
    if (not isinstance(payload, dict) or payload.get("version") != 1
            or payload.get("purpose") != "final-attestation" or payload.get("campaign_id") != campaign.pk
            or payload.get("report_id") != report.pk or payload.get("user_id") != str(request.user.pk)
            or payload.get("actor_id") != str(actor.pk) or payload.get("scope") != expected_scope
            or payload.get("manual_confirmation") is not True):
        raise ValidationError("Prüfbestätigung, Person, Objekt oder Berechtigungsumfang passen nicht mehr.")

    review = legacy_report_review_data(campaign, report, lock=True, allow_verified=True)
    verify_legacy_review_token(review_token, request, campaign, report, review, actor)
    review_token_digest = hashlib.sha256(review_token.encode("ascii")).hexdigest()
    if payload.get("source_review_token_digest") != review_token_digest:
        raise ValidationError("Die abschließende Bestätigung gehört nicht zum zuerst angezeigten Prüfstand.")
    audit_identity = hashlib.sha256(token.encode("ascii")).hexdigest()
    if payload.get("manifest_digest") != review["manifest_digest"]:
        raise ValidationError("Bericht, Zeilen oder Abdeckung wurden seit der Prüfung geändert. Bitte vollständig neu prüfen.")

    if report.snapshot_evidence_status == "verified":
        prior = FeeAudit.objects.filter(
            target_kind="association_report", target_id=report.pk, action="attest_original",
            actor=actor, after__attestation_id=audit_identity,
        ).first()
        matching_key = next(
            (key for key_id, key in settings.MEMBERSHIP_REPORT_HMAC_KEYS
             if key_id == report.snapshot_key_id),
            None,
        )
        if (prior is not None and report.snapshot_count == payload.get("snapshot_count")
                and report.snapshot_digest == payload.get("snapshot_digest")
                and report.snapshot_digest_version == 2
                and report.snapshot_key_id == payload.get("snapshot_key_id")
                and matching_key is not None
                and constant_time_compare(
                    snapshot_digest(
                        report, review["rows"], key=matching_key,
                        coverage=[link.legacy_report for link in review["outgoing"]],
                    ),
                    report.snapshot_digest,
                )):
            return report
        raise ValidationError("Dieser Altbericht besitzt bereits einen Integritätsnachweis und wird nicht überschrieben.")
    if report.snapshot_evidence_status != "legacy":
        raise ValidationError("Der gespeicherte Evidenzstatus ist ungültig; der Bericht bleibt gesperrt.")
    if payload.get("snapshot_count") != review["row_count"] or payload.get("snapshot_key_id") != review["key_id"]:
        raise ValidationError("Anzahl oder Integritätsschlüssel haben sich geändert. Bitte erneut prüfen.")
    if payload.get("external_count") != review["row_count"]:
        raise ValidationError("Die im externen Original angegebene Anzahl stimmt nicht exakt mit den gespeicherten Zeilen überein.")

    report.snapshot_count = review["row_count"]
    report.snapshot_digest = review["digest"]
    report.snapshot_digest_version = 2
    report.snapshot_key_id = review["key_id"]
    report.snapshot_evidence_status = "verified"
    report.save(update_fields=[
        "snapshot_count", "snapshot_digest", "snapshot_digest_version",
        "snapshot_key_id", "snapshot_evidence_status",
    ])
    before = {
        "snapshot_evidence_status": "legacy", "snapshot_count": None,
        "snapshot_digest": None, "snapshot_digest_version": None, "snapshot_key_id": None,
    }
    after = {
        "snapshot_evidence_status": "verified", "snapshot_count": report.snapshot_count,
        "snapshot_digest": report.snapshot_digest, "snapshot_digest_version": report.snapshot_digest_version,
        "snapshot_key_id": report.snapshot_key_id,
        "external_original_reference": payload["external_reference"],
        "external_original_reported_count": payload["external_count"],
        "reviewed_stored_row_count": review["row_count"],
        "reviewed_row_manifest_sha256": review["manifest_digest"],
        "outgoing_coverage_count": len(review["outgoing"]),
        "incoming_coverage_count": len(review["incoming"]),
        "manual_external_original_attestation": True,
        "portal_independently_verified_original": False,
        "attestation_id": audit_identity,
    }
    FeeAudit.objects.create(
        target_kind="association_report", target_id=report.pk, action="attest_original",
        before=before, after=after,
        reason="Manueller Originalabgleich bestätigt; das externe Original bleibt außerhalb des Portals.",
        actor=actor,
    )
    return report


@never_cache
@csrf_protect
@require_http_methods(["GET", "HEAD", "POST"])
def attest_legacy_report(request, year, report_id):
    actor = require_report_manager(request)
    campaign = get_object_or_404(ColonyReportingYear, pk=year)
    report = get_object_or_404(AssociationReport, pk=report_id, campaign=campaign)
    action = request.POST.get("action") if request.method == "POST" else None
    form = LegacyAttestationForm(request.POST if request.method == "POST" and action != "save" else None)
    review_token = request.POST.get("review_token", "") if request.method == "POST" else ""
    error = ""
    confirmation = None
    restart_required = False
    review = None

    if request.method == "POST" and action == "prepare" and form.is_valid():
        try:
            campaign, report, review, confirmation = prepare_legacy_attestation(
                request, campaign.pk, report.pk, review_token, form.cleaned_data,
            )
        except ValidationError as exc:
            error = " ".join(exc.messages)
            restart_required = True
    elif request.method == "POST" and action == "save":
        if request.POST.get("confirm") != "on":
            error = "Bitte den vollständigen manuellen Originalabgleich ausdrücklich bestätigen."
            restart_required = True
        else:
            try:
                report = record_legacy_attestation(
                    request, campaign.pk, report.pk, request.POST.get("token", ""), review_token,
                )
            except ValidationError as exc:
                error = " ".join(exc.messages)
                restart_required = True
            else:
                return redirect(
                    reverse("payments:association_membership_report", args=[campaign.pk])
                    + f"?bericht={report.pk}",
                )
    if request.method == "POST" and action == "prepare" and not form.is_valid():
        error = "Bitte Referenz, Originalumfang und die vollständige manuelle Prüfung bestätigen."
    elif request.method == "POST" and action not in {"prepare", "save"}:
        error = "Bitte den vollständigen Prüfablauf erneut starten."
        restart_required = True

    if not restart_required:
        try:
            review = review or legacy_report_review_data(campaign, report)
        except ValidationError as exc:
            error = " ".join(exc.messages)
            context = legacy_review_page_context(
                report, {}, form=form, error=error, blocked=True,
                verified_existing=report.snapshot_evidence_status == "verified",
            )
        else:
            report = review["report"]
            if request.method in {"GET", "HEAD"}:
                review_token = signing.dumps(
                    legacy_review_token_payload(request, campaign, report, review, actor),
                    salt=LEGACY_REVIEW_SALT,
                )
            elif request.method == "POST" and action == "prepare":
                if confirmation is None:
                    try:
                        verify_legacy_review_token(
                            review_token, request, campaign, report, review, actor,
                        )
                    except ValidationError as exc:
                        error = " ".join(exc.messages)
                        restart_required = True
                if confirmation is None and not error:
                    error = "Bitte Referenz, Originalumfang und die vollständige manuelle Prüfung bestätigen."
            if restart_required:
                context = legacy_review_page_context(
                    report, {}, form=form, error=error, blocked=True, restart_required=True,
                )
            else:
                context = legacy_review_page_context(
                    report, review, form=form, confirmation=confirmation,
                    review_token=review_token, error=error,
                )
    if restart_required:
        context = legacy_review_page_context(
            report, {}, form=form, error=error, blocked=True, restart_required=True,
        )
    return render(request, "fees/legacy_report_attestation.html", {
        "year": campaign, "can_manage": True, **context,
    }, status=400 if error or context.get("blocked") else 200)


def recipient_context(campaign, filters):
    recipient = filters["recipient"].strip()
    if not recipient:
        return {}
    history = AssociationReport.objects.filter(campaign=campaign, recipient=recipient)
    heads = list(history.filter(kind__in=[AssociationReport.Kind.FULL, AssociationReport.Kind.PARTIAL],
                                successors__isnull=True).order_by("pk")[:2])
    return {
        "recipient_filter": recipient,
        "reports": history.order_by("-occurred_on", "reference")[:50],
        "head": heads[0] if len(heads) == 1 else None,
    }


def preview_response_context(campaign, inputs, filters, *, action):
    """Render a preview; recover from input errors only if the submitted preview is still current."""
    try:
        if action not in (None, "select", "prepare", "save"):
            raise ValidationError("Bitte eine gültige Formularaktion wählen.")
        context = build_preview(campaign, inputs, filters, action=action)
    except ValidationError as exc:
        return {"error": " ".join(exc.messages)}
    if action in (None, "select"):
        context["form"] = ReportForm(initial=context["preview"])
    if action == "select" and not context["included"]:
        context["error"] = "Bitte mindestens einen tatsächlich gemeldeten Fall auswählen."
    return context


@never_cache
@csrf_protect
@require_http_methods(["GET", "HEAD", "POST"])
def index(request, year):
    granted = access.require(request, manage=request.method == "POST")
    member_scopes = member_admin.scopes_many(request, PermissionCode.MEMBERS_READ, PermissionCode.MEMBERS_MANAGE)
    if not any(scope is None for scope in member_scopes.values()):
        raise PermissionDenied
    campaign = get_object_or_404(ColonyReportingYear, pk=year)
    preview_context = {}
    confirmation = None
    is_post = request.method == "POST"
    action = request.POST.get("action", "") if is_post else None
    is_submission = action in ("prepare", "save")
    form = ReportForm(request.POST if is_submission else None)
    inputs = request.POST if is_post else request.GET
    filters = {
        "day": inputs.get("reporting_date" if is_submission else "stichtag", ""),
        "recipient": inputs.get("recipient", ""),
        "kind": inputs.get("kind", ""),
        "predecessor": inputs.get("predecessor", ""),
    }
    if is_submission and form.is_valid():
        data = form.cleaned_data | {
            "selected": request.POST.getlist("selected"),
            "coverage": request.POST.getlist("coverage"),
        }
        try:
            if action == "save":
                report = record_report(request, campaign, data)
                return redirect(f"{request.path}?bericht={report.pk}")
            included, uncovered, basis_reference = validate_submission(campaign, data)
            confirmation = {
                "data": data,
                "signature": confirmation_signature(campaign, request.user, data),
                "kind_label": AssociationReport.Kind(data["kind"]).label,
                "basis_reference": basis_reference,
            }
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            preview_context = {"included": included, "uncovered": uncovered}
    wants_preview = is_post or any(key in inputs for key in ("stichtag", "selected", "coverage"))
    if wants_preview and not confirmation:
        preview_context = preview_response_context(campaign, inputs, filters, action=action)
    return render(request, "fees/membership_reports.html", {
        "year": campaign, "form": form, "filters": filters,
        "can_manage": access.MANAGE in granted,
        "confirmation": confirmation,
        "checked_coverage": inputs.getlist("coverage") if is_submission else (),
        **preview_context,
        **recipient_context(campaign, filters),
        **saved_report_context(request, campaign),
    }, status=400 if preview_context.get("error") or (is_submission and not confirmation) else 200)
