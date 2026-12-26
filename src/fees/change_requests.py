"""Review post-assessment requests without changing historical assessments."""

from datetime import timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import OuterRef, Q, Subquery
from django.db.models.functions import Coalesce
from django.utils import timezone

from accounts import mfa, role_admin
from members import colonies, member_admin, profile, reporting_clock
from members.models import ColonyReportingYear, Member

from . import annual, catalog, corrections, presentation
from .models import AnnualChangeRequest, AnnualCorrection, AnnualSelection, FeeAudit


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


def accept_colonies(actor, member, campaign, item, *, decision_reason=""):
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
    revision = colonies.persist_revision(
        actor, member, campaign, item.base_revision_id or 0, item.proposed_count, reason,
        administrator=True, late_report_exception=True,
        late_report_reason=decision_reason or reason,
    )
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
        item.approved_revision = accept_colonies(actor, member, campaign, item, decision_reason=reason)
    item.status = outcome
    item.decided_by = actor
    item.decided_at = timezone.now()
    item.decision_reason = reason
    item.save(update_fields=["status", "decided_by", "decided_at", "decision_reason", "approved_revision"])
    from notifications import inbox

    inbox.notify_member(
        member,
        "fee_change_approved" if outcome == "approved" else "fee_change_rejected",
        target_id=str(campaign.pk),
        event_key=f"fee-change:{item.pk}:{outcome}",
    )
    return item


@transaction.atomic
def withdraw(request, member, campaign, *, key):
    """Let the original submitter withdraw a still-pending request, never undo a decision."""
    role_admin.lock_control()
    actor = mfa.current_account(request, lock=True)
    if actor is None or not role_admin.eligible_account(actor):
        raise PermissionDenied
    member = Member.objects.select_for_update().get(pk=member.pk)
    campaign = ColonyReportingYear.objects.select_for_update().get(pk=campaign.pk)
    item = AnnualChangeRequest.objects.select_for_update().filter(
        pk=key, assessment__member=member, assessment__campaign=campaign,
    ).first()
    if item is None or item.actor_id != actor.pk:
        raise PermissionDenied

    own_member = profile.authorized_member(request, actor)
    own_allowed = bool(
        own_member and own_member.pk == member.pk and profile.can_edit_member(request, actor, own_member)
    )
    admin_actor = member_admin.actor_for(request, lock=True)
    admin_allowed = bool(
        admin_actor and admin_actor.pk == actor.pk and member_admin.allowed(request, member, member_admin.MANAGE)
    )
    if not (own_allowed or admin_allowed):
        raise PermissionDenied
    if item.status == "withdrawn" and item.withdrawn_by_id == actor.pk:
        return item
    if item.status != "pending":
        raise ValidationError("Der Antrag wurde bereits entschieden und kann nicht zurückgenommen werden.")

    item.status = "withdrawn"
    item.withdrawn_by = actor
    item.withdrawn_at = timezone.now()
    item.save(update_fields=["status", "withdrawn_by", "withdrawn_at"])
    FeeAudit.objects.create(
        target_kind="annual-change-request", target_id=item.pk, action="withdraw",
        before={"status": "pending"}, after={"status": "withdrawn"},
        reason="Vom Antragsteller vor der Entscheidung zurückgenommen.", actor=actor,
    )
    return item
