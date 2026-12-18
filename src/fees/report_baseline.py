"""Fail-closed evaluation of explicitly linked association report snapshots.

Evidence is a recorded human attestation, not independently verified by the portal.
"""

from django.core.exceptions import ValidationError
from django.db.models import Q

from .models import AssociationReport, AssociationReportCoverage

MAX_REPORTS = 250


def report_history(campaign, recipient):
    """Partition a bounded exact-recipient history, validating its coverage links."""
    reports = list(AssociationReport.objects.filter(campaign=campaign, recipient=recipient)
                   .order_by("pk")[:MAX_REPORTS + 1])
    if len(reports) > MAX_REPORTS:
        raise ValidationError("Zu viele Meldungen für einen sicheren Vergleich.")
    by_id = {report.pk: report for report in reports}
    unknown = {report.pk: report for report in reports if report.kind == AssociationReport.Kind.UNKNOWN}
    known = [report for report in reports if report.pk not in unknown]
    covered = set()
    if by_id:
        links = AssociationReportCoverage.objects.filter(
            Q(anchor_id__in=by_id) | Q(legacy_report_id__in=by_id)
        ).order_by("pk").values_list("anchor_id", "legacy_report_id")[:MAX_REPORTS + 1]
        for anchor_id, legacy_id in links:
            anchor = by_id.get(anchor_id)
            legacy = unknown.get(legacy_id)
            if (anchor is None or legacy is None or legacy_id in covered
                    or anchor.kind != AssociationReport.Kind.FULL or not anchor.original_reviewed
                    or legacy.occurred_on >= anchor.occurred_on):
                raise ValidationError("Die belegte Abdeckung eines Altberichts ist widersprüchlich.")
            covered.add(legacy_id)
    if any(report.predecessor_id is None and not report.original_reviewed for report in known):
        raise ValidationError("Für die erste Vollmeldung fehlt die Bestätigung der Originalprüfung.")
    uncovered = sorted(
        (report for pk, report in unknown.items() if pk not in covered),
        key=lambda report: (report.occurred_on, report.reference),
    )
    return known, uncovered


def effective_snapshot(reports, rows_by_report, *, campaign_id, recipient):
    """Resolve one complete, unbranched chain without relying on creation order.

    Reports and rows are bounded by the caller. A full report replaces the
    snapshot; a partial report changes only its explicitly included members.
    """
    reports = list(reports)
    if not reports:
        raise ValidationError("Keine belegte Vergleichsbasis vorhanden.")
    by_id = {report.pk: report for report in reports}
    if len(by_id) != len(reports) or None in by_id:
        raise ValidationError("Die Meldekette ist mehrdeutig.")
    successors = {}
    roots = []
    for report in reports:
        if report.campaign_id != campaign_id or report.recipient != recipient:
            raise ValidationError("Die Meldekette enthält einen anderen Empfänger oder ein anderes Jahr.")
        if report.kind not in (AssociationReport.Kind.FULL, AssociationReport.Kind.PARTIAL):
            raise ValidationError("Die Art einer Meldung ist unbekannt; der Vergleich bleibt offen.")
        if report.predecessor_id is None:
            roots.append(report)
        else:
            if report.predecessor_id not in by_id or report.predecessor_id in successors:
                raise ValidationError("Die Meldekette ist unvollständig oder verzweigt.")
            successors[report.predecessor_id] = report
    if len(roots) != 1 or roots[0].kind != AssociationReport.Kind.FULL:
        raise ValidationError("Eine eindeutige Vollmeldung als Ausgangspunkt fehlt.")
    snapshot = {}
    seen = set()
    current = roots[0]
    while current is not None:
        if current.pk in seen:
            raise ValidationError("Die Meldekette ist zyklisch.")
        seen.add(current.pk)
        if current.pk not in rows_by_report:
            raise ValidationError("Die Meldedaten fehlen; der Vergleich bleibt offen.")
        if current.kind == AssociationReport.Kind.FULL:
            snapshot = {}
        member_ids = set()
        for row in rows_by_report[current.pk]:
            if row.member_id in member_ids or not isinstance(row.snapshot, dict):
                raise ValidationError("Die Meldedaten sind mehrdeutig oder beschädigt.")
            if row.snapshot.get("id") != str(row.member_id):
                raise ValidationError("Die Mitgliedsidentität im Meldestand ist widersprüchlich.")
            member_ids.add(row.member_id)
            snapshot[row.member_id] = row.snapshot
        next_report = successors.get(current.pk)
        if next_report is not None and next_report.occurred_on <= current.occurred_on:
            raise ValidationError("Die zeitliche Reihenfolge ist nicht eindeutig belegt; der Vergleich bleibt offen.")
        current = next_report
    if len(seen) != len(reports):
        raise ValidationError("Die Meldekette ist nicht zusammenhängend.")
    return snapshot


def compare_snapshot(snapshot, current_rows):
    """Classify current members without interpreting absence as deregistration."""
    current = {}
    for row in current_rows:
        member_id = row.get("id")
        if not isinstance(member_id, str) or not member_id or member_id in current:
            raise ValidationError("Die aktuelle Mitgliedsidentität ist mehrdeutig.")
        current[member_id] = row
    previous = {str(member_id): row for member_id, row in snapshot.items()}
    return {
        "added": [row for member_id, row in current.items() if member_id not in previous],
        "changed": [row for member_id, row in current.items()
                    if member_id in previous and row != previous[member_id]],
        "changed_before": [previous[member_id] for member_id, row in current.items()
                           if member_id in previous and row != previous[member_id]],
        "unchanged": [row for member_id, row in current.items()
                      if member_id in previous and row == previous[member_id]],
        "not_in_projection": [row for member_id, row in previous.items() if member_id not in current],
    }
