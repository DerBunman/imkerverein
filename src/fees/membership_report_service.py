"""Transactional membership report recording, previews and read contexts."""
from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils.crypto import constant_time_compare

from accounts import role_admin
from accounts.permissions import PermissionCode
from members import member_admin, reporting_clock
from members.models import ColonyReportingYear
from payments import access

from .membership_report_constants import MAX_HISTORY_ROWS
from .membership_report_forms import ReportForm
from .membership_report_projection import (
    confirmation_signature,
    report_comparison,
    validate_submission,
)
from .membership_report_snapshots import snapshot_digest
from .models import (
    AssociationReport,
    AssociationReportCoverage,
    AssociationReportRow,
    FeeAudit,
)
from .report_baseline import MAX_REPORTS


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
