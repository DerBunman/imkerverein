"""Import-surface and seam regressions for the split fees report facades."""
from types import SimpleNamespace

import pytest
from django.core import signing
from django.core.exceptions import ValidationError

from fees import (
    association_evidence,
    association_exports,
    association_package,
    association_projection,
    association_views,
    membership_report_constants,
    membership_report_forms,
    membership_report_legacy_attestation,
    membership_report_legacy_review,
    membership_report_legacy_tokens,
    membership_report_projection,
    membership_report_service,
    membership_report_snapshots,
    membership_reports,
)

EXPECTED_BILLED_CENTS = 100
EXPECTED_COLONY_COUNT = 2
EXPECTED_MAX_MEMBERS = 250

ASSOCIATION_PUBLIC_NAMES = (
    "snapshot_rows",
    "summarize",
    "association_liability_rows",
    "association_accountability",
    "package_rows",
    "position_details",
    "position",
    "index",
    "evidence_adjust",
    "accountability",
    "accountability_export",
    "export",
    "record_evidence",
    "record_evidence_adjustment",
    "EvidenceForm",
    "AdjustmentForm",
    "safe_cell",
    "_csv_cell",
    "_breakdown_csv",
    "_package_csv",
    "_recipient_lookup",
    "_billed_projection",
    "MAX_ASSOCIATION_RECIPIENTS",
    "MAX_EXPORT_ROWS",
    "MAX_EXPORT_BYTES",
)

MEMBERSHIP_PUBLIC_NAMES = (
    "ReportForm",
    "LegacyAttestationForm",
    "report_rows",
    "previous_snapshot",
    "valid_snapshot_payload",
    "snapshot_digest",
    "report_comparison",
    "selected_cases",
    "validate_submission",
    "confirmation_signature",
    "record_report",
    "build_preview",
    "saved_report_context",
    "require_report_manager",
    "recipient_context",
    "preview_response_context",
    "legacy_report_review_data",
    "legacy_report_metadata",
    "legacy_review_page_context",
    "legacy_review_token_payload",
    "verify_legacy_review_token",
    "legacy_attestation_payload",
    "prepare_legacy_attestation",
    "record_legacy_attestation",
    "attest_legacy_report",
    "index",
    "signing",
    "MAX_MEMBERS",
    "MAX_HISTORY_ROWS",
    "MAX_REPORTS",
    "LEGACY_ATTESTATION_TOKEN_AGE",
    "LEGACY_ATTESTATION_SALT",
    "LEGACY_REVIEW_SALT",
    "MAX_LEGACY_REVIEW_BYTES",
)


def test_association_facade_reexports_public_api_and_seams():
    for name in ASSOCIATION_PUBLIC_NAMES:
        assert hasattr(association_views, name), name
    assert association_views.snapshot_rows is association_projection.snapshot_rows
    assert association_views._recipient_lookup is association_projection._recipient_lookup
    assert association_views._billed_projection is association_projection._billed_projection
    assert association_views.EvidenceForm is association_evidence.EvidenceForm
    assert association_views.safe_cell is association_exports.safe_cell
    assert association_views._PackageBuilder is association_package._PackageBuilder
    for name in (
        "association_liability_rows", "summarize", "association_accountability",
        "package_rows", "position_details", "record_evidence",
    ):
        function = getattr(association_views, name)
        assert function.__module__ == "fees.association_views"
        assert function.__globals__ is vars(association_views)


def test_association_snapshot_patch_reaches_projection(monkeypatch):
    rows = [{
        "effective_lines": [{
            "recipient": "R", "item": 1, "label": "L",
            "amount_cents": EXPECTED_BILLED_CENTS, "basis": "annual",
            "required": True, "district_rebate_cents": 0,
        }],
        "effective_count": EXPECTED_COLONY_COUNT,
    }]
    monkeypatch.setattr(association_views, "snapshot_rows", lambda year, **kwargs: rows)
    summary = association_views.summarize(2027)
    assert summary["members"] == 1
    assert summary["groups"][0]["cents"] == EXPECTED_BILLED_CENTS

    monkeypatch.setattr(association_projection, "_recipient_lookup", dict)
    monkeypatch.setattr(association_projection, "_local_fee_items", set)
    monkeypatch.setattr(association_projection, "_evidence_groups", lambda *args, **kwargs: ({}, {}))
    liabilities = association_views.association_liability_rows(2027)
    assert len(liabilities) == 1
    assert liabilities[0]["billed_cents"] == EXPECTED_BILLED_CENTS
    assert liabilities[0]["open_cents"] == EXPECTED_BILLED_CENTS


def test_membership_reports_facade_reexports_public_api_and_seams():
    for name in MEMBERSHIP_PUBLIC_NAMES:
        assert hasattr(membership_reports, name), name
    assert membership_reports.signing is signing
    assert membership_reports.report_rows is membership_report_projection.report_rows
    assert membership_reports.snapshot_digest is membership_report_snapshots.snapshot_digest
    assert membership_reports.record_report is membership_report_service.record_report
    assert membership_reports.ReportForm is membership_report_forms.ReportForm
    assert membership_reports.legacy_report_review_data is (
        membership_report_legacy_review.legacy_report_review_data
    )
    assert membership_reports.verify_legacy_review_token is (
        membership_report_legacy_tokens.verify_legacy_review_token
    )
    assert membership_reports.prepare_legacy_attestation is (
        membership_report_legacy_attestation.prepare_legacy_attestation
    )
    assert membership_reports.MAX_MEMBERS == membership_report_constants.MAX_MEMBERS
    assert membership_reports.MAX_MEMBERS == EXPECTED_MAX_MEMBERS


def test_membership_signing_time_patch_reaches_token_verification(monkeypatch):
    request = SimpleNamespace(user=SimpleNamespace(pk=9))
    campaign = SimpleNamespace(pk=2027)
    report = SimpleNamespace(pk=5)
    actor = SimpleNamespace(pk=7)
    review = {
        "manifest_digest": "a" * 64, "digest": "b" * 64,
        "row_count": 0, "key_id": "test-key",
    }
    payload = membership_reports.legacy_review_token_payload(
        request, campaign, report, review, actor,
    )
    token = membership_reports.signing.dumps(
        payload, salt=membership_reports.LEGACY_REVIEW_SALT,
    )
    assert membership_reports.verify_legacy_review_token(
        token, request, campaign, report, review, actor,
    ) == payload
    real_time = membership_reports.signing.time.time
    monkeypatch.setattr(
        membership_reports.signing.time, "time",
        lambda: real_time() + membership_reports.LEGACY_ATTESTATION_TOKEN_AGE + 1,
    )
    with pytest.raises(ValidationError, match="ungültig oder abgelaufen"):
        membership_reports.verify_legacy_review_token(
            token, request, campaign, report, review, actor,
        )
