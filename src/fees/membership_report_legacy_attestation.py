"""Transactional preparation and recording of manual legacy attestations (#96)."""
import hashlib

from django.conf import settings
from django.core import signing
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404
from django.utils.crypto import constant_time_compare

from members.models import ColonyReportingYear

from .membership_report_constants import (
    LEGACY_ATTESTATION_SALT,
    LEGACY_ATTESTATION_TOKEN_AGE,
    SNAPSHOT_DIGEST_VERSION,
)
from .membership_report_legacy_review import legacy_report_review_data
from .membership_report_legacy_tokens import (
    legacy_attestation_payload,
    verify_legacy_review_token,
)
from .membership_report_service import require_report_manager
from .membership_report_snapshots import snapshot_digest
from .models import AssociationReport, FeeAudit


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
                and report.snapshot_digest_version == SNAPSHOT_DIGEST_VERSION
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
