"""Bounded membership projections, previews and submission validation."""
import json

from django.core.exceptions import ValidationError
from django.db.models import OuterRef, Q, Subquery
from django.utils.crypto import constant_time_compare, salted_hmac

from members import reporting_clock
from members.models import (
    ColonyCountRevision,
    Member,
    Membership,
    MembershipStatusPeriod,
)

from .membership_report_constants import MAX_MEMBERS
from .membership_report_snapshots import previous_snapshot
from .models import AnnualSelection, AssociationReport, FeeItem
from .report_baseline import compare_snapshot, report_history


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
