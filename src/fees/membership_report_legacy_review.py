"""Bound validation of legacy report rows, chains and coverage (#96)."""
import hashlib
import json
from copy import copy

from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils.crypto import constant_time_compare

from members import reporting_clock

from .membership_report_constants import (
    MAX_HISTORY_ROWS,
    MAX_LEGACY_REVIEW_BYTES,
    MAX_MEMBERS,
    SNAPSHOT_DIGEST_VERSION,
)
from .membership_report_legacy_tokens import legacy_report_metadata
from .membership_report_snapshots import snapshot_digest, valid_snapshot_payload
from .models import AssociationReport, AssociationReportCoverage, AssociationReportRow
from .report_baseline import MAX_REPORTS, report_history


def _legacy_evidence_conflict(report):
    return any((
        report.snapshot_count is not None, report.snapshot_digest is not None,
        report.snapshot_digest_version is not None, report.snapshot_key_id is not None,
    ))


def _validate_legacy_evidence(report, *, allow_verified):
    if report.snapshot_evidence_status == "legacy":
        if _legacy_evidence_conflict(report):
            raise ValidationError("Der Altbericht hat widersprüchliche Integritätsfelder und bleibt gesperrt.")
        return
    if not (allow_verified and report.snapshot_evidence_status == "verified"
            and report.snapshot_count is not None and report.snapshot_digest is not None
            and report.snapshot_digest_version == SNAPSHOT_DIGEST_VERSION
            and report.snapshot_key_id is not None):
        raise ValidationError("Nur ein unveränderter bekannter Altbericht ohne Integritätsnachweis kann geprüft werden.")


def _validate_legacy_review_target(campaign, report, *, allow_verified):
    if report.campaign_id != campaign.pk or report.kind not in {
        AssociationReport.Kind.FULL, AssociationReport.Kind.PARTIAL,
    }:
        raise ValidationError("Unbekannte oder nicht zuordenbare Altmeldungen bleiben unverändert gesperrt.")
    if (report.reporting_date.year != campaign.pk
            or report.reporting_date > report.occurred_on
            or report.occurred_on > reporting_clock.today()
            or not report.recipient.strip() or not report.reference.strip()):
        raise ValidationError("Meldejahr oder zeitliche Reihenfolge des Altberichts ist ungültig.")
    _validate_legacy_evidence(report, allow_verified=allow_verified)


def _legacy_report_chain(campaign, report, *, lock):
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
    return by_id[report.pk], known, known_ids, by_id


def _validate_legacy_chain_dates(campaign, item):
    if (item.reporting_date.year != campaign.pk or item.reporting_date > item.occurred_on
            or item.occurred_on > reporting_clock.today()
            or not item.recipient.strip() or not item.reference.strip()):
        raise ValidationError("Der Empfänger-Meldeverlauf enthält ungültige Datumsangaben.")
    if item.kind == AssociationReport.Kind.PARTIAL and item.original_reviewed:
        raise ValidationError("Die Originalprüfungsmarkierung ist für eine Teilmeldung unzulässig.")


def _legacy_successors(campaign, known, by_id):
    successors = {}
    roots = []
    for item in known:
        _validate_legacy_chain_dates(campaign, item)
        if item.predecessor_id is None:
            roots.append(item)
            continue
        predecessor = by_id.get(item.predecessor_id)
        if predecessor is None or item.predecessor_id in successors:
            raise ValidationError("Die Vorgänger-Meldekette ist unvollständig oder verzweigt.")
        if predecessor.occurred_on >= item.occurred_on:
            raise ValidationError("Die Vorgänger-Meldekette hat keine eindeutige zeitliche Reihenfolge.")
        successors[predecessor.pk] = item
    return successors, roots


def _validate_legacy_chain(known_ids, successors, roots):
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


def _legacy_history_rows(known_ids, *, lock):
    row_query = AssociationReportRow.objects.filter(report_id__in=known_ids).order_by("report_id", "pk")
    if lock:
        row_query = row_query.select_for_update()
    all_rows = list(row_query[: MAX_HISTORY_ROWS + 1])
    if len(all_rows) > MAX_HISTORY_ROWS:
        raise ValidationError("Der Empfänger-Meldeverlauf überschreitet die sichere Prüfgrenze.")
    rows_by_report = {report_id: [] for report_id in known_ids}
    for row in all_rows:
        rows_by_report[row.report_id].append(row)
    return all_rows, rows_by_report


def _validated_legacy_rows(known, report, all_rows, rows_by_report):
    rows = rows_by_report[report.pk]
    if len(rows) > MAX_MEMBERS:
        raise ValidationError("Der Altbericht überschreitet die sichere Grenze von 250 Zeilen; eine Attestierung ist gesperrt.")
    if any(not valid_snapshot_payload(row.snapshot, row.member_id) for row in all_rows):
        raise ValidationError("Der Empfänger-Meldeverlauf enthält beschädigte gespeicherte Zeilen; eine Attestierung ist gesperrt.")
    if any(item.kind == AssociationReport.Kind.PARTIAL and not rows_by_report[item.pk] for item in known):
        raise ValidationError("Eine Teilmeldung ohne gespeicherte Fälle bleibt unverifiziert.")
    return rows


def _legacy_coverage_links(known_ids, *, lock):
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
    return coverage_by_report


def _known_report_digest_key(item, rows):
    if (item.snapshot_evidence_status != "verified" or item.snapshot_count is None
            or item.snapshot_count != len(rows) or item.snapshot_digest is None
            or item.snapshot_digest_version != SNAPSHOT_DIGEST_VERSION
            or item.snapshot_key_id is None):
        raise ValidationError("Ein anderer Stand der Vorgänger-/Nachfolgerkette ist nicht vollständig belegt.")
    return next(
        (key for key_id, key in settings.MEMBERSHIP_REPORT_HMAC_KEYS
         if key_id == item.snapshot_key_id),
        None,
    )


def _verify_known_report_digest(item, rows, coverage):
    item_key = _known_report_digest_key(item, rows)
    if item_key is None or not constant_time_compare(
        snapshot_digest(item, rows, key=item_key, coverage=coverage),
        item.snapshot_digest,
    ):
        raise ValidationError("Ein anderer Stand der Vorgänger-/Nachfolgerkette ist beschädigt oder nicht prüfbar.")


def _validate_known_report_evidence(known, rows_by_report, coverage_by_report):
    for item in known:
        if item.snapshot_evidence_status == "legacy":
            if _legacy_evidence_conflict(item):
                raise ValidationError("Ein Altbericht in der Meldekette hat widersprüchliche Integritätsfelder.")
            continue
        _verify_known_report_digest(item, rows_by_report[item.pk], coverage_by_report[item.pk])


def _legacy_review_links(report, *, lock):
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
    return outgoing, incoming


def _legacy_outgoing_matches_anchor(link, report, campaign):
    legacy = link.legacy_report
    return (
        link.anchor_id == report.pk
        and legacy.campaign_id == campaign.pk
        and legacy.recipient == report.recipient
        and legacy.kind == AssociationReport.Kind.UNKNOWN
        and legacy.reporting_date.year == campaign.pk
    )


def _legacy_outgoing_is_valid(legacy, report):
    return (
        legacy.reporting_date <= legacy.occurred_on
        and legacy.occurred_on <= reporting_clock.today()
        and bool(legacy.recipient.strip())
        and bool(legacy.reference.strip())
        and legacy.occurred_on < report.occurred_on
        and report.kind == AssociationReport.Kind.FULL
        and report.original_reviewed
    )


def _validate_legacy_outgoing(report, campaign, outgoing):
    for link in outgoing:
        if not _legacy_outgoing_matches_anchor(link, report, campaign) or not _legacy_outgoing_is_valid(
            link.legacy_report, report,
        ):
            raise ValidationError("Die gespeicherte Altbericht-Abdeckung ist widersprüchlich; eine Attestierung ist gesperrt.")


def _legacy_incoming_matches(link, report, campaign):
    anchor = link.anchor
    return (
        link.legacy_report_id == report.pk
        and anchor.campaign_id == campaign.pk
        and anchor.recipient == report.recipient
        and anchor.kind == AssociationReport.Kind.FULL
        and anchor.original_reviewed
        and report.kind == AssociationReport.Kind.UNKNOWN
        and report.occurred_on < anchor.occurred_on
    )


def _validate_legacy_incoming(report, campaign, incoming):
    for link in incoming:
        if not _legacy_incoming_matches(link, report, campaign):
            raise ValidationError("Eine gespeicherte Abdeckungsbeziehung ist widersprüchlich; eine Attestierung ist gesperrt.")


def _legacy_review_digest(report, rows, outgoing):
    report_for_digest = copy(report)
    report_for_digest.snapshot_count = len(rows)
    report_for_digest.snapshot_digest_version = 2
    report_for_digest.snapshot_key_id = settings.MEMBERSHIP_REPORT_HMAC_KEYS[0][0]
    key_id, active_key = settings.MEMBERSHIP_REPORT_HMAC_KEYS[0]
    digest = snapshot_digest(
        report_for_digest, rows, key=active_key,
        coverage=[link.legacy_report for link in outgoing],
    )
    return key_id, digest


def _legacy_review_manifest(report, known, rows, outgoing, incoming):
    return {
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


def _legacy_review_result(report, known, rows, outgoing, incoming):
    if not settings.MEMBERSHIP_REPORT_HMAC_KEYS:
        raise ValidationError("Der unabhängige Integritätsschlüssel ist nicht verfügbar; eine Attestierung ist gesperrt.")
    key_id, digest = _legacy_review_digest(report, rows, outgoing)
    manifest = _legacy_review_manifest(report, known, rows, outgoing, incoming)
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


def legacy_report_review_data(campaign, report, *, lock=False, allow_verified=False):
    """Bound and validate the exact old report rows and both coverage directions."""
    _validate_legacy_review_target(campaign, report, allow_verified=allow_verified)
    report, known, known_ids, by_id = _legacy_report_chain(campaign, report, lock=lock)
    successors, roots = _legacy_successors(campaign, known, by_id)
    _validate_legacy_chain(known_ids, successors, roots)
    all_rows, rows_by_report = _legacy_history_rows(known_ids, lock=lock)
    rows = _validated_legacy_rows(known, report, all_rows, rows_by_report)
    coverage_by_report = _legacy_coverage_links(known_ids, lock=lock)
    _validate_known_report_evidence(known, rows_by_report, coverage_by_report)
    outgoing, incoming = _legacy_review_links(report, lock=lock)
    _validate_legacy_outgoing(report, campaign, outgoing)
    _validate_legacy_incoming(report, campaign, incoming)
    return _legacy_review_result(report, known, rows, outgoing, incoming)
