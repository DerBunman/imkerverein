"""Authenticated snapshot history and comparisons for association reports."""
import hashlib
import hmac
import json

from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils.crypto import constant_time_compare

from .membership_report_constants import MAX_HISTORY_ROWS, MAX_MEMBERS, SNAPSHOT_DIGEST_VERSION
from .models import AssociationReport, AssociationReportCoverage, AssociationReportRow
from .report_baseline import MAX_REPORTS, effective_snapshot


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
                or report.snapshot_digest is None
                or report.snapshot_digest_version != SNAPSHOT_DIGEST_VERSION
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
