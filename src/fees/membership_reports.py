"""Confirmed association membership reports; no transmission or financial effects."""

import json

from django import forms
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import OuterRef, Q, Subquery
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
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
    stored = AssociationReportRow.objects.filter(report_id__in=rows_by_report).order_by("report_id", "pk")
    for index, row in enumerate(stored[:MAX_HISTORY_ROWS + 1].iterator(chunk_size=500)):
        if index >= MAX_HISTORY_ROWS:
            raise ValidationError("Der Meldeverlauf ist für einen sicheren Vergleich zu umfangreich.")
        entries = rows_by_report[row.report_id]
        entries.append(row)
        if len(entries) > MAX_MEMBERS:
            raise ValidationError("Ein Meldestand überschreitet die sichere Meldegrenze.")
    snapshot = effective_snapshot(reports, rows_by_report, campaign_id=campaign.pk, recipient=recipient)
    if len(snapshot) > MAX_MEMBERS:
        raise ValidationError("Der wirksame Meldestand überschreitet die sichere Meldegrenze.")
    return snapshot, heads[0].reference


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
    if AssociationReport.objects.filter(campaign=campaign, recipient=data["recipient"],
                                        reference=data["reference"]).exists():
        raise ValidationError("Diese Belegreferenz wurde bereits erfasst.")
    included, uncovered, _ = validate_submission(campaign, data)
    day = data["reporting_date"]
    report = AssociationReport.objects.create(
        campaign=campaign, reporting_date=day, occurred_on=data["occurred_on"],
        recipient=data["recipient"], reference=data["reference"], actor=actor,
        kind=data["kind"], predecessor_id=data["predecessor"], original_reviewed=data["original_reviewed"],
    )
    AssociationReportRow.objects.bulk_create([
        AssociationReportRow(report=report, member_id=row["id"], snapshot=row) for row in included
    ])
    AssociationReportCoverage.objects.bulk_create([
        AssociationReportCoverage(anchor=report, legacy_report=legacy) for legacy in uncovered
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
    return {"saved": saved, "saved_rows": saved_rows, "saved_coverage": saved_coverage}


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
