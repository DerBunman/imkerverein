"""Explicitly reviewed colony corrections; no automatic payout or tariff replacement."""

from dataclasses import dataclass

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from accounts.permissions import PermissionCode
from members import colonies, member_admin, reporting_clock, selectors
from members.models import ColonyReportingYear, Member
from payments import balances, credit, ledger

from . import annual, catalog
from .models import AnnualAssessment, AnnualCorrection, AssessmentNotice

ADJUST = PermissionCode.FEES_ASSESSMENTS_ADJUST


@dataclass(frozen=True)
class Change:
    previous: int
    total: int
    delta: int
    lines: list


def recalculate(assessment, revision, previous):
    lines = []
    for line in assessment.lines:
        amount = 0
        if line["basis"] in {"annual", "both"}:
            amount += line["annual_cents"]
        if line["basis"] in {"per_colony", "both"}:
            amount += line["per_colony_cents"] * revision.count
        lines.append({**line, "colony_count": revision.count, "amount_cents": amount})
    total = sum(line["amount_cents"] for line in lines)
    if not 0 <= total <= ledger.MAX_CENTS:
        raise ValidationError("Korrigierter Beitrag außerhalb des zulässigen Bereichs.")
    return Change(previous, total, total - previous, lines)


def pending(assessment, revision, latest):
    return bool(revision and revision.pk != (
        latest.colony_revision_id if latest else assessment.colony_revision_id
    ))


def latest_for(assessment):
    return assessment.corrections.order_by("-pk").first()


def prepare(assessment, revision, selection, latest):
    if not pending(assessment, revision, latest):
        raise ValidationError("Keine neue Völkermeldung zur Abrechnung vorhanden.")
    if assessment.schedule.late_report_deadline is None:
        raise ValidationError("Nachmeldefrist ist ungeklärt.")
    if reporting_clock.today() > assessment.schedule.late_report_deadline:
        raise ValidationError("Verbandliche Nachmeldefrist abgelaufen. Sonderfall fachlich klären.")
    if annual.schedule_for(assessment.campaign) != assessment.schedule:
        raise ValidationError("Tarifversion geändert. Sonderfall fachlich klären.")
    if not colonies.membership_at_reference(assessment.member, assessment.campaign, administrator=True):
        raise ValidationError("Mitgliedschaft am Stichtag hat sich geändert.")
    snapshot = selectors.membership_snapshot(assessment.member, assessment.campaign.reference_date)
    membership, status = snapshot["membership"], snapshot["status"]
    if not membership or not status or status.status not in {"active", "suspended"}:
        raise ValidationError("Mitgliedschaft am Stichtag hat sich geändert.")
    version = selectors.approved_type_version(membership.membership_type, assessment.campaign.reference_date)
    if not version or version.pk != assessment.type_version_id:
        raise ValidationError("Mitgliedschaftstyp oder Regelversion geändert. Sonderfall fachlich klären.")
    kind = membership.membership_type
    required = version.colony_reporting_required
    if required is None:
        required = kind.colony_reporting_default
    if required is None or (revision.count and not required and (
        kind.statutory_class == "passive" or version.local_fee_exempt
    )):
        raise ValidationError("Völkerzahl oder Meldepflicht widerspricht der ursprünglichen Typregel.")
    original_items = assessment.selection.items if assessment.selection else []
    if selection and (selection.items != original_items or selection.schedule_id != assessment.schedule_id
                      or selection.type_version_id != assessment.type_version_id
                      or selection.colony_revision_id != revision.pk):
        raise ValidationError("Versicherungswahl oder Tarifzuordnung geändert. Sonderfall fachlich klären.")
    if original_items and selection is None:
        raise ValidationError("Versicherungswahl für die Nachmeldung fehlt.")
    previous = latest.amount_cents if latest else assessment.amount_cents
    change = recalculate(assessment, revision, previous)
    receivable = latest.receivable if latest else assessment.receivable
    if change.delta < 0 and receivable and balances.assigned(receivable) > change.total:
        raise ValidationError("Bereits zugeordnete Zahlung übersteigt den korrigierten Beitrag. Zahlungszuordnung zuerst fachlich klären; keine automatische Erstattung.")
    return change


def projection(assessment, revision, selection):
    latest = latest_for(assessment)
    result = {"pending": pending(assessment, revision, latest), "latest": latest, "error": "", "change": None}
    if result["pending"]:
        try:
            result["change"] = prepare(assessment, revision, selection, latest)
        except ValidationError as error:
            result["error"] = " ".join(error.messages)
    return result


@transaction.atomic
def apply(request, member, campaign, *, expected_revision, expected_previous, reason):
    actor = catalog.locked_actor(request, permission=ADJUST)
    member = Member.objects.select_for_update().get(pk=member.pk)
    if not (member_admin.allowed(request, member, member_admin.READ)
            or member_admin.allowed(request, member, member_admin.MANAGE)):
        raise PermissionDenied
    campaign = ColonyReportingYear.objects.select_for_update().get(pk=campaign.pk)
    assessment = AnnualAssessment.objects.filter(member=member, campaign=campaign).first()
    if assessment is None:
        raise ValidationError("Keine Basisabrechnung vorhanden.")
    existing = assessment.corrections.filter(colony_revision_id=expected_revision).first()
    if existing:
        return existing
    revision, selection = annual.current_data(member, campaign)
    latest = latest_for(assessment)
    if revision is None or revision.pk != expected_revision or (latest.pk if latest else 0) != expected_previous:
        raise ValidationError("Meldung oder Abrechnung inzwischen geändert. Bitte neu laden.")
    reason = ledger.bounded(reason.strip(), 300)
    change = prepare(assessment, revision, selection, latest)
    receivable = latest.receivable if latest else assessment.receivable
    adjustment = None
    if change.delta and receivable:
        adjustment = ledger.adjust_receivable(
            receivable=receivable, source="annual-correction", reference=f"{assessment.pk}:{revision.pk}",
            delta_cents=change.delta, reason=reason, actor=actor,
        )
    elif change.delta > 0:
        receivable = ledger.issue_receivable(
            member=member, source="annual-correction", reference=f"{assessment.pk}:{revision.pk}",
            amount_cents=change.delta, description=f"Nachmeldung Jahresbeitrag {campaign.pk}",
            due_on=assessment.due_on, actor=actor,
        )
    elif change.delta < 0:
        raise ValidationError("Keine zu korrigierende Forderung vorhanden.")
    correction = AnnualCorrection.objects.create(
        assessment=assessment, colony_revision=revision, selection=selection, receivable=receivable,
        adjustment=adjustment, lines=change.lines, previous_cents=change.previous, amount_cents=change.total,
        delta_cents=change.delta, reason=reason, actor=actor,
    )
    if change.delta > 0:
        credit.settle(actor, member)
    AssessmentNotice.objects.create(assessment=assessment, revision=correction.pk)
    return correction
