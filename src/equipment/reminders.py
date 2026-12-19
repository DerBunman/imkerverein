"""Durable once-per-loan overdue reminders for the local worker (#87)."""
from time import monotonic

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef
from django.utils import timezone

from accounts import role_admin
from notifications import mail
from notifications.outbox import restore_quarantine_active

from . import notifications
from .models import EquipmentNotice, Loan, LoanEvent

MAX_LOANS = 50
MAX_SECONDS = 10


@transaction.atomic
def schedule_one(loan_id):
    """Create exactly one overdue obligation (mail or manual task) for a loan."""
    role_admin.lock_control()
    if not role_admin.local_enabled() or restore_quarantine_active(lock=True):
        return False
    loan = (
        Loan.objects.select_for_update()
        .select_related("asset", "asset__equipment_type", "member")
        .filter(pk=loan_id).first()
    )
    now = timezone.now()
    if loan is None or loan.status != "active" or loan.due_at >= now:
        return False
    if EquipmentNotice.objects.filter(loan=loan, kind="loan_overdue").exists():
        return False
    try:
        with transaction.atomic():
            notice = notifications.create_overdue_notice(loan)
    except (IntegrityError, ValidationError):
        return False
    event = LoanEvent(
        loan=loan, actor=None, action="overdue_reminder",
        details={
            "due_at": loan.due_at.isoformat(), "notice_id": str(notice.pk),
            "mail": notice.mail_event is not None, "automatic": True,
        },
    )
    event.full_clean()
    event.save()
    return True


def _due_candidates(now):
    overdue_notice = EquipmentNotice.objects.filter(
        loan_id=OuterRef("pk"), kind="loan_overdue",
    )
    return (
        Loan.objects.filter(status="active", due_at__lt=now)
        .filter(~Exists(overdue_notice))
        .order_by("due_at", "pk")
        .values_list("pk", flat=True)[:MAX_LOANS]
    )


def schedule_due():
    """Bounded worker pass; returns the number of newly created reminders."""
    if not role_admin.local_enabled() or not mail.transport_ready() or restore_quarantine_active():
        return 0
    queued = 0
    deadline = monotonic() + MAX_SECONDS
    for loan_id in _due_candidates(timezone.now()):
        if monotonic() >= deadline:
            break
        queued += int(schedule_one(loan_id))
    return queued
