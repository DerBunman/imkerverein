"""Confirmed association membership reports; no transmission or financial effects.

This module is the public facade and HTTP entry point. Snapshot integrity,
projections, transactional recording, legacy review and attestation logic live
in focused ``membership_report_*`` submodules and are re-exported here for
existing callers and test seams.
"""
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods

from accounts.permissions import PermissionCode
from members import member_admin
from members.models import ColonyCountRevision as ColonyCountRevision
from members.models import ColonyReportingYear
from members.models import Member as Member
from members.models import Membership as Membership
from members.models import MembershipStatusPeriod as MembershipStatusPeriod
from payments import access

from .forms import date_field as date_field
from .membership_report_constants import LEGACY_ATTESTATION_SALT as LEGACY_ATTESTATION_SALT
from .membership_report_constants import (
    LEGACY_ATTESTATION_TOKEN_AGE as LEGACY_ATTESTATION_TOKEN_AGE,
)
from .membership_report_constants import LEGACY_REVIEW_SALT as LEGACY_REVIEW_SALT
from .membership_report_constants import MAX_HISTORY_ROWS as MAX_HISTORY_ROWS
from .membership_report_constants import MAX_LEGACY_REVIEW_BYTES as MAX_LEGACY_REVIEW_BYTES
from .membership_report_constants import MAX_MEMBERS as MAX_MEMBERS
from .membership_report_forms import LegacyAttestationForm as LegacyAttestationForm
from .membership_report_forms import ReportForm as ReportForm
from .membership_report_legacy_attestation import (
    prepare_legacy_attestation as prepare_legacy_attestation,
)
from .membership_report_legacy_attestation import (
    record_legacy_attestation as record_legacy_attestation,
)
from .membership_report_legacy_review import _known_report_digest_key as _known_report_digest_key
from .membership_report_legacy_review import _legacy_coverage_links as _legacy_coverage_links
from .membership_report_legacy_review import _legacy_evidence_conflict as _legacy_evidence_conflict
from .membership_report_legacy_review import _legacy_history_rows as _legacy_history_rows
from .membership_report_legacy_review import _legacy_incoming_matches as _legacy_incoming_matches
from .membership_report_legacy_review import _legacy_outgoing_is_valid as _legacy_outgoing_is_valid
from .membership_report_legacy_review import (
    _legacy_outgoing_matches_anchor as _legacy_outgoing_matches_anchor,
)
from .membership_report_legacy_review import _legacy_report_chain as _legacy_report_chain
from .membership_report_legacy_review import _legacy_review_digest as _legacy_review_digest
from .membership_report_legacy_review import _legacy_review_links as _legacy_review_links
from .membership_report_legacy_review import _legacy_review_manifest as _legacy_review_manifest
from .membership_report_legacy_review import _legacy_review_result as _legacy_review_result
from .membership_report_legacy_review import _legacy_successors as _legacy_successors
from .membership_report_legacy_review import (
    _validate_known_report_evidence as _validate_known_report_evidence,
)
from .membership_report_legacy_review import _validate_legacy_chain as _validate_legacy_chain
from .membership_report_legacy_review import (
    _validate_legacy_chain_dates as _validate_legacy_chain_dates,
)
from .membership_report_legacy_review import _validate_legacy_evidence as _validate_legacy_evidence
from .membership_report_legacy_review import _validate_legacy_incoming as _validate_legacy_incoming
from .membership_report_legacy_review import _validate_legacy_outgoing as _validate_legacy_outgoing
from .membership_report_legacy_review import (
    _validate_legacy_review_target as _validate_legacy_review_target,
)
from .membership_report_legacy_review import _validated_legacy_rows as _validated_legacy_rows
from .membership_report_legacy_review import (
    _verify_known_report_digest as _verify_known_report_digest,
)
from .membership_report_legacy_review import legacy_report_review_data as legacy_report_review_data
from .membership_report_legacy_tokens import (
    legacy_attestation_payload as legacy_attestation_payload,
)
from .membership_report_legacy_tokens import legacy_report_metadata as legacy_report_metadata
from .membership_report_legacy_tokens import (
    legacy_review_page_context as legacy_review_page_context,
)
from .membership_report_legacy_tokens import (
    legacy_review_token_payload as legacy_review_token_payload,
)
from .membership_report_legacy_tokens import (
    verify_legacy_review_token as verify_legacy_review_token,
)
from .membership_report_projection import confirmation_signature as confirmation_signature
from .membership_report_projection import report_comparison as report_comparison
from .membership_report_projection import report_rows as report_rows
from .membership_report_projection import selected_cases as selected_cases
from .membership_report_projection import validate_submission as validate_submission
from .membership_report_service import build_preview as build_preview
from .membership_report_service import preview_response_context as preview_response_context
from .membership_report_service import recipient_context as recipient_context
from .membership_report_service import record_report as record_report
from .membership_report_service import require_report_manager as require_report_manager
from .membership_report_service import saved_report_context as saved_report_context
from .membership_report_snapshots import previous_snapshot as previous_snapshot
from .membership_report_snapshots import snapshot_digest as snapshot_digest
from .membership_report_snapshots import valid_snapshot_payload as valid_snapshot_payload
from .models import AnnualSelection as AnnualSelection
from .models import AssociationReport as AssociationReport
from .models import AssociationReportCoverage as AssociationReportCoverage
from .models import AssociationReportRow as AssociationReportRow
from .models import FeeAudit as FeeAudit
from .models import FeeItem as FeeItem
from .report_baseline import MAX_REPORTS as MAX_REPORTS
from .report_baseline import compare_snapshot as compare_snapshot
from .report_baseline import effective_snapshot as effective_snapshot
from .report_baseline import report_history as report_history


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
