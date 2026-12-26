"""Durable, configurable loan reminders for the local worker (#87/#88).

Every active loan gets one due-soon reminder per due-date cycle and one
overdue reminder per configured interval. Deterministic reminder slots plus the
shared ``RoleControl`` lock and database uniqueness make repeated or parallel
worker runs idempotent without duplicate obligations. Each reminder yields a
durable outbox mail when the safe channel is available, otherwise exactly one
manual steward task.
"""
from datetime import timedelta
from time import monotonic

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from accounts import role_admin
from notifications.outbox import restore_quarantine_active

from . import notifications, reminder_config
from .models import EquipmentNotice, Loan, LoanEvent

MAX_LOANS = 50
MAX_SECONDS = 10


@transaction.atomic
def schedule_one(loan_id):
    """Create at most one next reminder obligation for a loan, idempotently."""
    role_admin.lock_control()
    if not role_admin.operations_enabled() or restore_quarantine_active(lock=True):
        return False
    loan = (
        Loan.objects.select_for_update(of=("self",))
        .select_related("asset", "asset__equipment_type", "member", "member__user")
        .filter(pk=loan_id).first()
    )
    now = timezone.now()
    if loan is None or loan.status != "active":
        return False
    config = reminder_config.current()
    lead = timedelta(hours=config.due_soon_hours)
    if loan.due_at > now:
        if now < loan.due_at - lead:
            return False
        kind = "loan_due_soon"
        scheduled_for = loan.due_at - lead
        action = "due_soon_reminder"
        exists = EquipmentNotice.objects.filter(
            loan=loan, member=loan.member, kind=kind, reminder_due_at=loan.due_at,
        ).exclude(state="superseded").exists()
    else:
        repeat = timedelta(days=config.overdue_repeat_days)
        elapsed = int((now - loan.due_at).total_seconds())
        slot = elapsed // int(repeat.total_seconds())
        scheduled_for = loan.due_at + repeat * slot
        kind = "loan_overdue"
        action = "overdue_reminder"
        exists = EquipmentNotice.objects.filter(
            loan=loan, member=loan.member, kind=kind, reminder_due_at=loan.due_at,
            reminder_scheduled_for=scheduled_for,
        ).exclude(state="superseded").exists()
    if exists:
        return False
    try:
        with transaction.atomic():
            notice = notifications.create_loan_reminder(
                loan, kind, scheduled_for=scheduled_for,
            )
    except (IntegrityError, ValidationError):
        return False
    if kind == "loan_overdue":
        EquipmentNotice.objects.select_for_update().filter(
            loan=loan, kind="loan_due_soon", state="pending",
        ).update(state="superseded")
    event = LoanEvent(
        loan=loan, actor=None, action=action,
        details={
            "due_at": loan.due_at.isoformat(), "scheduled_for": scheduled_for.isoformat(),
            "notice_id": str(notice.pk), "mail": notice.mail_event is not None,
            "automatic": True, "member_id": str(loan.member_id),
            "member_name": loan.member.display_name,
        },
    )
    event.full_clean()
    event.save()
    return True


def _due_candidates(now, config):
    lead = timedelta(hours=config.due_soon_hours)
    repeat = timedelta(days=config.overdue_repeat_days)
    due_soon_exists = EquipmentNotice.objects.filter(
        loan_id=OuterRef("pk"), member_id=OuterRef("member_id"), kind="loan_due_soon",
        reminder_due_at=OuterRef("due_at"),
    ).exclude(state="superseded")
    overdue_recent = EquipmentNotice.objects.filter(
        loan_id=OuterRef("pk"), member_id=OuterRef("member_id"), kind="loan_overdue",
        reminder_due_at=OuterRef("due_at"), reminder_scheduled_for__gt=now - repeat,
    ).exclude(state="superseded")
    return (
        Loan.objects.filter(status="active")
        .filter(
            (Q(due_at__gt=now, due_at__lte=now + lead) & ~Exists(due_soon_exists))
            | (Q(due_at__lte=now) & ~Exists(overdue_recent))
        )
        .order_by("due_at", "pk")
        .values_list("pk", flat=True)[:MAX_LOANS]
    )


def schedule_due():
    """Bounded worker pass; returns the number of newly created reminders.

    Runs even when SMTP transport approval is absent so that offline/unsafe
    recipients still receive exactly one manual steward task per reminder.
    """
    if not role_admin.operations_enabled() or restore_quarantine_active():
        return 0
    config = reminder_config.current()
    queued = 0
    deadline = monotonic() + MAX_SECONDS
    for loan_id in _due_candidates(timezone.now(), config):
        if monotonic() >= deadline:
            break
        queued += int(schedule_one(loan_id))
    return queued
