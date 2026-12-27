"""Signed review tokens, metadata and page context for legacy attestations."""
import hashlib
import json

from django.core import signing
from django.core.exceptions import ValidationError

from .membership_report_constants import (
    LEGACY_ATTESTATION_TOKEN_AGE,
    LEGACY_REVIEW_SALT,
)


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
