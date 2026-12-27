"""Annual contribution projection and explicit manual external evidence (#96).

Historical assessment snapshots (base assessment plus latest correction) remain
the sole source for calculated association obligations. Remittances, external
invoices and append-only adjustments are documented manual evidence; they never
create a second payment ledger, transfer money or send anything externally.

This module is the public facade and HTTP entry point. Projection, package,
evidence and CSV logic live in focused ``association_*`` submodules and are
re-exported here for existing callers and test seams.
"""
import csv
import io
import uuid
from datetime import date

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Sum
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods, require_safe

from cashbook import access as cashbook_access
from members.models import ColonyReportingYear
from payments import access

from . import association_evidence, association_package, association_projection, presentation
from .association_evidence import MAX_REASON_LENGTH as MAX_REASON_LENGTH
from .association_evidence import MAX_RECIPIENT_LENGTH as MAX_RECIPIENT_LENGTH
from .association_evidence import AdjustmentForm as AdjustmentForm
from .association_evidence import EvidenceForm as EvidenceForm
from .association_evidence import _adjustment_values as _adjustment_values
from .association_evidence import _parse_cents as _parse_cents
from .association_evidence import _replayed_adjustment as _replayed_adjustment
from .association_evidence import _validate_adjustment_sequence as _validate_adjustment_sequence
from .association_evidence import record_evidence_adjustment as record_evidence_adjustment
from .association_exports import _breakdown_csv as _breakdown_csv
from .association_exports import _csv_cell as _csv_cell
from .association_exports import _package_csv as _package_csv
from .association_exports import safe_cell as safe_cell
from .association_package import _line_delta as _line_delta
from .association_package import _line_maps as _line_maps
from .association_package import _line_units as _line_units
from .association_package import _package_add as _package_add
from .association_package import _package_current as _package_current
from .association_package import _package_line_dimension as _package_line_dimension
from .association_package import _package_result as _package_result
from .association_package import _package_since as _package_since
from .association_package import _PackageBuilder as _PackageBuilder
from .association_projection import MAX_ASSESSMENTS as MAX_ASSESSMENTS
from .association_projection import MAX_ASSOCIATION_RECIPIENTS as MAX_ASSOCIATION_RECIPIENTS
from .association_projection import MAX_CENTS as MAX_CENTS
from .association_projection import MAX_LINES as MAX_LINES
from .association_projection import MAX_REBATE_CENTS as MAX_REBATE_CENTS
from .association_projection import MAX_RECIPIENT_VARIANTS as MAX_RECIPIENT_VARIANTS
from .association_projection import _billed_projection as _billed_projection
from .association_projection import _evidence_groups as _evidence_groups
from .association_projection import (
    _liability_rows_from_projection as _liability_rows_from_projection,
)
from .association_projection import _line_amount_cents as _line_amount_cents
from .association_projection import _line_group as _line_group
from .association_projection import _line_rebate as _line_rebate
from .association_projection import _line_required as _line_required
from .association_projection import _local_created_date as _local_created_date
from .association_projection import _local_fee_items as _local_fee_items
from .association_projection import _payment_status as _payment_status
from .association_projection import _recipient_lookup as _recipient_lookup
from .association_projection import _RecipientState as _RecipientState
from .association_projection import _register_recipient as _register_recipient
from .association_projection import _resolve_recipient as _resolve_recipient
from .association_projection import normalize_recipient as normalize_recipient
from .association_projection import position_key as position_key
from .association_projection import snapshot_rows as snapshot_rows
from .models import AnnualAssessment as AnnualAssessment
from .models import AnnualCorrection as AnnualCorrection
from .models import AssociationAudit as AssociationAudit
from .models import AssociationEvidence as AssociationEvidence
from .models import AssociationEvidenceAdjustment as AssociationEvidenceAdjustment
from .models import AssociationExportRun as AssociationExportRun
from .models import FeeItem as FeeItem
from .models import FeeRecipient as FeeRecipient

MAX_EXPORT_ROWS = 2000
MAX_EXPORT_BYTES = 2 * 1024 * 1024


def association_liability_rows(
    year, *, snapshot_as_of=None, evidence_as_of=None,
    max_recipients=MAX_ASSOCIATION_RECIPIENTS,
):
    """Group Soll/Ist by stable recipient identity, normalized fallback name."""
    return association_projection.association_liability_rows(
        year, snapshot_as_of=snapshot_as_of, evidence_as_of=evidence_as_of,
        max_recipients=max_recipients, snapshot_loader=snapshot_rows,
    )


def summarize(year):
    return association_projection.summarize(year, snapshot_loader=snapshot_rows)


def association_accountability(year, *, as_of=None):
    """Complete Soll/Ist, dimensional breakdown, deviation check and package."""
    return association_projection.association_accountability(
        year, as_of=as_of, snapshot_loader=snapshot_rows,
        max_recipients=MAX_ASSOCIATION_RECIPIENTS,
    )


def package_rows(year, *, since=None):
    """Aggregated, non-personal Nachmeldepaket from booked assessments/corrections."""
    return association_package.package_rows(
        year, since=since, snapshot_loader=snapshot_rows,
        max_recipients=MAX_ASSOCIATION_RECIPIENTS,
    )


def position_details(year, key):
    """Use exactly the same latest booked snapshot as the totals, not live reports."""
    return association_projection.position_details(
        year, key, snapshot_loader=snapshot_rows,
    )


def record_evidence(request, year, data):
    return association_evidence.record_evidence(
        request, year, data, summarize_func=summarize,
    )


@never_cache
@require_safe
def position(request, year, key):
    access.require(request)
    if len(key) != 64 or any(char not in "0123456789abcdef" for char in key):
        raise Http404
    campaign = get_object_or_404(ColonyReportingYear, pk=year)
    try:
        detail = position_details(campaign, key)
    except ValidationError as error:
        return HttpResponse(" ".join(error.messages), status=400, content_type="text/plain")
    page = Paginator(detail["entries"], 25).get_page(request.GET.get("page"))
    context = {"year": campaign, "detail": detail, "page": page, "position_key": key}
    if request.headers.get("X-Association-Drilldown") == "1":
        response = render(request, "fees/association_position_content.html", context)
        response["X-Association-Drilldown"] = "1"
        return response
    return render(request, "fees/association_position.html", context)


@never_cache
@csrf_protect
@require_http_methods(["GET", "HEAD", "POST"])
def index(request):
    granted = access.require(request, manage=request.method == "POST")
    years = list(ColonyReportingYear.objects.order_by("-year")[:100])
    chosen = request.GET.get("jahr")
    year = next((item for item in years if str(item.pk) == chosen), None) if chosen else (years[0] if years else None)
    if chosen and year is None:
        return render(request, "fees/association.html", {"years": years, "error": "Ungültiges Meldejahr."}, status=400)
    try:
        summary = summarize(year) if year else None
    except ValidationError as error:
        return render(request, "fees/association.html", {"years": years, "year": year,
                      "error": " ".join(error.messages)}, status=400)
    form = EvidenceForm(request.POST if request.method == "POST" else None)
    if request.method == "POST":
        if year is None:
            return HttpResponse("Meldejahr fehlt.", status=400)
        if form.is_valid():
            try:
                record_evidence(request, year, form.cleaned_data)
            except ValidationError as error:
                form.add_error(None, error)
            else:
                return redirect(request.path + f"?jahr={year.pk}")
    adjustments = AssociationEvidenceAdjustment.objects.filter(evidence__campaign=year)
    evidence = (AssociationEvidence.objects.filter(campaign=year).select_related("actor")
                .prefetch_related("adjustments").order_by("-pk")) if year else AssociationEvidence.objects.none()
    page = Paginator(evidence, 25).get_page(request.GET.get("page"))
    adjustment_totals = {
        row["evidence_id"]: row["total"] or 0
        for row in adjustments.values("evidence_id").annotate(total=Sum("amount_delta_cents"))
    }
    for entry in page:
        entry.adjustment_total = adjustment_totals.get(entry.pk, 0)
        entry.net_cents = (entry.amount_cents + entry.adjustment_total
                           if entry.amount_cents is not None else None)
        entry.amount_label = presentation.money(entry.amount_cents) if entry.amount_cents is not None else "—"
        entry.net_label = presentation.money(entry.net_cents) if entry.net_cents is not None else "—"
        entry.adjustments_list = list(entry.adjustments.all())
    return render(request, "fees/association.html", {
        "years": years, "year": year, "summary": summary, "evidence": page,
        "form": form, "can_manage": access.MANAGE in granted,
        "can_export": cashbook_access.can_export(request),
        "year_query": f"jahr={year.pk}" if year else "",
    }, status=400 if request.method == "POST" else 200)


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def evidence_adjust(request, year, evidence_id):
    granted = access.require(request, manage=request.method == "POST")
    if request.method == "POST" and access.MANAGE not in granted:
        raise PermissionDenied
    campaign = get_object_or_404(ColonyReportingYear, pk=year)
    evidence = get_object_or_404(
        AssociationEvidence.objects.select_related("actor", "campaign"),
        pk=evidence_id, campaign=campaign,
    )
    adjustment_aggregate = evidence.adjustments.aggregate(
        total=Sum("amount_delta_cents"), count=Count("pk"),
    )
    adjustment_total = adjustment_aggregate["total"] or 0
    adjustment_count = adjustment_aggregate["count"] or 0
    initial = {
        "submission_id": str(uuid.uuid4()),
        "expected_adjustment_count": adjustment_count,
        "expected_net_cents": (
            evidence.amount_cents + adjustment_total
            if evidence.amount_cents is not None else None
        ),
    }
    form = AdjustmentForm(request.POST if request.method == "POST" else None, initial=initial)
    if request.method == "POST" and form.is_valid():
        try:
            record_evidence_adjustment(request, campaign, evidence, form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            return redirect(reverse("payments:association") + f"?jahr={campaign.pk}")
    evidence.amount_label = (presentation.money(evidence.amount_cents)
                             if evidence.amount_cents is not None else "—")
    evidence.net_label = (
        presentation.money(evidence.amount_cents + adjustment_total)
        if evidence.amount_cents is not None else "—"
    )
    adjustment_page = Paginator(
        evidence.adjustments.select_related("actor").order_by("-occurred_on", "-pk"), 25,
    ).get_page(request.GET.get("page"))
    for item in adjustment_page:
        item.amount_label = presentation.money(item.amount_delta_cents)
    return render(request, "fees/association_evidence_adjust.html", {
        "campaign": campaign, "evidence": evidence, "form": form,
        "adjustments": adjustment_page, "adjustment_count": adjustment_count,
        "can_manage": access.MANAGE in granted,
    }, status=400 if request.method == "POST" else 200)


def _parse_since(raw, campaign):
    if raw in ("", None):
        return campaign.reference_date, ""
    try:
        value = date.fromisoformat(str(raw))
    except ValueError:
        return campaign.reference_date, "Bitte ein gültiges Datum angeben."
    if value > timezone.localdate():
        return campaign.reference_date, "Das Datum darf nicht in der Zukunft liegen."
    return value, ""


def _accountability_context(request, campaign, since, *, error="", form=None):
    try:
        data = association_accountability(campaign.pk)
        package = package_rows(campaign.pk, since=since)
    except ValidationError as exc:
        return {
            "campaign": campaign, "error": error or " ".join(exc.messages),
            "data": None, "package": None, "since": since,
            "can_manage": access.MANAGE in access.global_permissions(request),
            "can_export": cashbook_access.can_export(request),
            "exports": [],
        }
    exports = list(
        AssociationExportRun.objects.filter(campaign=campaign).select_related("actor")
        .order_by("-created_at", "-pk")[:25]
    )
    return {
        "campaign": campaign, "error": error, "data": data, "package": package,
        "since": since, "can_manage": access.MANAGE in access.global_permissions(request),
        "can_export": cashbook_access.can_export(request), "exports": exports,
    }


@never_cache
@require_safe
def accountability(request, year):
    access.require(request)
    campaign = get_object_or_404(ColonyReportingYear, pk=year)
    since, error = _parse_since(request.GET.get("seit"), campaign)
    return render(
        request, "fees/association_accountability.html",
        _accountability_context(request, campaign, since, error=error),
        status=400 if error else 200,
    )


@never_cache
@csrf_protect
@require_http_methods(["POST"])
@transaction.atomic
def accountability_export(request, year):
    actor = cashbook_access.require_export_actor(request)
    campaign = get_object_or_404(ColonyReportingYear, pk=year)
    kind = request.POST.get("kind", "")
    if kind not in {AssociationExportRun.Kind.BREAKDOWN, AssociationExportRun.Kind.PACKAGE}:
        return HttpResponse("Ungültige Exportart.", status=400, content_type="text/plain")
    since, error = _parse_since(request.POST.get("seit"), campaign)
    if error:
        return HttpResponse(error, status=400, content_type="text/plain")
    try:
        if kind == AssociationExportRun.Kind.BREAKDOWN:
            data = association_accountability(campaign.pk)
            sections = [
                {"name": "Soll/Ist-Auswertung", "rows": len(data["breakdown"])},
                {"name": "Empfaengerabgleich", "rows": len(data["rows"])},
            ]
            row_count = len(data["breakdown"]) + len(data["rows"])
            as_of_date = timezone.localdate()
        else:
            package = package_rows(campaign.pk, since=since)
            sections = [{"name": "Nachmeldepaket", "rows": len(package["rows"])}]
            row_count = len(package["rows"])
            as_of_date = since
        if row_count > MAX_EXPORT_ROWS:
            return HttpResponse("Exportgrenze überschritten; bitte eingrenzen.", status=400,
                                content_type="text/plain")
        content = (
            _breakdown_csv(campaign, data) if kind == AssociationExportRun.Kind.BREAKDOWN
            else _package_csv(campaign, package, since)
        )
    except ValidationError as exc:
        return HttpResponse(" ".join(exc.messages), status=400, content_type="text/plain")
    if len(content) > MAX_EXPORT_BYTES:
        return HttpResponse("Exportdatei überschreitet die zulässige Größe.", status=400,
                            content_type="text/plain")
    AssociationExportRun.objects.create(
        campaign=campaign, kind=kind, file_format="csv", as_of_date=as_of_date,
        row_count=row_count, sections=sections,
        filtered=kind == AssociationExportRun.Kind.PACKAGE, actor=actor,
    )
    response = HttpResponse(content, content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = (
        f'attachment; filename="verband-{kind}-{campaign.pk}.csv"'
    )
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "no-store"
    return response


@never_cache
@csrf_protect
@require_http_methods(["POST"])
def export(request, year):
    """Audited summary CSV export; POST with CSRF and payments.export."""
    access.require(request)
    actor = cashbook_access.require_export_actor(request)
    campaign = get_object_or_404(ColonyReportingYear, pk=year)
    try:
        summary = summarize(campaign)
    except ValidationError as error:
        return HttpResponse(" ".join(error.messages), status=400, content_type="text/plain")
    rows = [
        [year, safe_cell(group["recipient"]), safe_cell(item["label"]),
         item["members"], item["colonies"], item["total"].removesuffix(" €")]
        for group in summary["groups"] for item in group["items"]
    ]
    if len(rows) > MAX_EXPORT_ROWS:
        return HttpResponse("Exportgrenze überschritten; bitte eingrenzen.", status=400,
                            content_type="text/plain")
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, delimiter=";")
    writer.writerow([
        "Jahr", "Wirtschaftlicher Empfänger", "Position", "Mitgliedspositionen",
        "Völker je Position", "Betrag EUR",
    ])
    writer.writerows(rows)
    content = ("\ufeff" + buffer.getvalue()).encode("utf-8")
    if len(content) > MAX_EXPORT_BYTES:
        return HttpResponse("Exportdatei überschreitet die zulässige Größe.", status=400,
                            content_type="text/plain")
    AssociationExportRun.objects.create(
        campaign=campaign, kind=AssociationExportRun.Kind.SUMMARY, file_format="csv",
        as_of_date=timezone.localdate(), row_count=len(rows),
        sections=[{"name": "Beitragsauswertung", "rows": len(rows)}],
        filtered=False, actor=actor,
    )
    response = HttpResponse(content, content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="Beitragsauswertung-{year}.csv"'
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "no-store"
    return response
