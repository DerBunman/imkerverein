"""Review post-assessment requests without changing historical assessments."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from members import colonies, member_admin
from members.models import ColonyReportingYear, Member

from . import annual, catalog, corrections
from .models import AnnualChangeRequest, AnnualSelection


def pending(members):
    return AnnualChangeRequest.objects.filter(status="pending", assessment__member__in=members)


def insurance_changed(item):
    return item.proposed_items != (item.base_selection.items if item.base_selection else [])


def accept_colonies(actor, member, campaign, item):
    if insurance_changed(item):
        raise ValidationError("Versicherungsänderung: externe Wirksamkeit und Abrechnungsregeln sind noch zu klären.")
    revision, selection = annual.current_data(member, campaign)
    if ((revision.pk if revision else None), (selection.pk if selection else None)) != (
        item.base_revision_id, item.base_selection_id,
    ):
        raise ValidationError("Meldestand inzwischen geändert. Antrag ablehnen und neu stellen lassen.")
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
    ).select_related("assessment", "base_selection").first()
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
