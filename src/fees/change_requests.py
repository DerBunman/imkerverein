"""Review post-assessment requests without changing historical assessments."""

from datetime import timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import OuterRef, Q, Subquery
from django.db.models.functions import Coalesce
from django.utils import timezone

from members import colonies, member_admin, reporting_clock
from members.models import ColonyReportingYear, Member

from . import annual, catalog, corrections, presentation
from .models import AnnualChangeRequest, AnnualCorrection, AnnualSelection


def pending(members):
    return AnnualChangeRequest.objects.filter(status="pending", assessment__member__in=members)


def with_billing_state(rows):
    correction = AnnualCorrection.objects.filter(
        assessment_id=OuterRef("assessment_id"), colony_revision_id=OuterRef("approved_revision_id"),
    )
    return rows.annotate(
        billed_at=Subquery(correction.values("created_at")[:1]),
        billed_cents=Subquery(correction.values("amount_cents")[:1]),
    )


def feedback(member):
    cutoff = timezone.now() - timedelta(days=30)
    return list(with_billing_state(AnnualChangeRequest.objects.filter(
        assessment__member=member, status__in=["approved", "rejected"],
    )).filter(Q(decided_at__gte=cutoff) | Q(billed_at__gte=cutoff)
              | Q(status="approved", billed_at__isnull=True)).annotate(
        feedback_at=Coalesce("billed_at", "decided_at"),
    ).select_related("assessment").order_by("-feedback_at", "-pk")[:5])


def status_label(item):
    if item.status == "approved":
        return "Nachmeldung abgerechnet" if item.billed_at else "Freigegeben – Abrechnung ausstehend"
    return item.get_status_display()


def insurance_changed(item):
    return item.proposed_items != (item.base_selection.items if item.base_selection else [])


def approval_blocker(item):
    if insurance_changed(item):
        return "Versicherungsänderung: externe Wirksamkeit und Abrechnungsregeln sind noch zu klären."
    deadline = item.assessment.schedule.late_report_deadline
    if deadline is None:
        return "Verbandliche Nachmeldefrist ist ungeklärt."
    if reporting_clock.today() > deadline:
        return "Verbandliche Nachmeldefrist abgelaufen. Sonderfall fachlich klären."
    return ""


def describe(item, current_cents, option_labels):
    before = item.base_selection.items if item.base_selection else []
    item.insurance_changed = insurance_changed(item)
    item.approval_blocker = approval_blocker(item)
    item.before_options = [option_labels.get(key, f"Tarifposition #{key}") for key in before]
    item.after_options = [option_labels.get(key, f"Tarifposition #{key}") for key in item.proposed_items]
    item.previous_amount_label = presentation.money(current_cents)
    item.amount_label = presentation.money(item.proposed_cents)
    item.delta_label = presentation.money(item.proposed_cents - current_cents)


def accept_colonies(actor, member, campaign, item):
    blocker = approval_blocker(item)
    if blocker:
        raise ValidationError(blocker)
    revision, selection = annual.current_data(member, campaign)
    if ((revision.pk if revision else None), (selection.pk if selection else None)) != (
        item.base_revision_id, item.base_selection_id,
    ):
        raise ValidationError("Meldestand inzwischen geändert. Antrag ablehnen und neu stellen lassen.")
    latest = corrections.latest_for(item.assessment)
    if (item.base_revision_id, item.base_selection_id) != (
        latest.colony_revision_id if latest else item.assessment.colony_revision_id,
        latest.selection_id if latest else item.assessment.selection_id,
    ):
        raise ValidationError("Abrechnungsstand inzwischen geändert. Antrag fachlich neu prüfen.")
    if not colonies.may_report(member, campaign, administrator=True):
        raise ValidationError("Meldung für dieses Mitglied nicht mehr zulässig.")
    data = annual.terms(member, campaign)
    schedule, _, version, _, _ = data
    if schedule.pk != item.assessment.schedule_id or version.pk != item.assessment.type_version_id:
        raise ValidationError("Tarif oder Mitgliedschaftsregel inzwischen geändert.")
    if item.proposed_count is None:
        raise ValidationError("Keine Völkerzahl zur Freigabe vorhanden.")
    if sum(value for _, value in annual.calculate(data, item.proposed_count, item.proposed_items)) != item.proposed_cents:
        raise ValidationError("Beitragsvorschau inzwischen geändert.")
    reason = item.reason
    revision = colonies.persist_revision(actor, member, campaign, item.base_revision_id or 0,
                                         item.proposed_count, reason, administrator=True)
    AnnualSelection.objects.create(
        member=member, campaign=campaign, schedule=schedule, type_version=version,
        colony_revision=revision, number=selection.number + 1 if selection else 1,
        items=item.proposed_items, actor=actor, reason=reason,
    )
    return revision


@transaction.atomic
def decide(request, member, campaign, *, key, outcome, reason):
    actor = catalog.locked_actor(request, permission=corrections.ADJUST)
    member = Member.objects.select_for_update().get(pk=member.pk)
    if not (member_admin.allowed(request, member, member_admin.READ)
            or member_admin.allowed(request, member, member_admin.MANAGE)):
        raise PermissionDenied
    campaign = ColonyReportingYear.objects.select_for_update().get(pk=campaign.pk)
    item = AnnualChangeRequest.objects.filter(
        pk=key, assessment__member=member, assessment__campaign=campaign,
    ).select_related("assessment__schedule", "base_selection").first()
    if item is None:
        raise PermissionDenied
    reason = catalog.required_reason(reason)
    if outcome not in {"approved", "rejected"}:
        raise ValidationError("Ungültige Entscheidung.")
    if item.status != "pending":
        if item.status == outcome and item.decision_reason == reason and item.decided_by_id == actor.pk:
            return item
        raise ValidationError("Antrag bereits entschieden.")
    if outcome == "approved":
        item.approved_revision = accept_colonies(actor, member, campaign, item)
    item.status = outcome
    item.decided_by = actor
    item.decided_at = timezone.now()
    item.decision_reason = reason
    item.save(update_fields=["status", "decided_by", "decided_at", "decision_reason", "approved_revision"])
    return item
