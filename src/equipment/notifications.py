"""Synthetic-only equipment member notifications via the shared durable outbox.

A decision (reservation confirm/reject, extension approve/reject) notifies the
member: a durable outbox mail when a safe channel and queue capacity exist,
otherwise exactly one manual steward task. Member self-cancellations always
create a steward task (``recipient_kind="steward"``).
"""
from contextlib import contextmanager
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Exists, F, OuterRef, Q, Subquery
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from accounts import role_admin
from members import colony_reminders
from notifications import mail, outbox
from notifications.models import OutboxMessage
from notifications.outbox import QueueFull

from .models import EquipmentNotice

RESERVATION_MAIL_KINDS = frozenset({
    "reservation_confirmed", "reservation_rejected", "reservation_cancelled",
    "extension_approved", "extension_rejected",
})
LOAN_MAIL_KINDS = frozenset({
    "loan_issued", "loan_returned", "loan_extension_approved",
    "loan_extension_rejected", "loan_due_soon", "loan_overdue",
})
MAIL_KINDS = RESERVATION_MAIL_KINDS | LOAN_MAIL_KINDS
RESERVATION_NOTICE_KIND = {
    "reservation_confirmed": "decision",
    "reservation_rejected": "decision",
    "reservation_cancelled": "cancellation",
    "extension_approved": "extension_decision",
    "extension_rejected": "extension_decision",
}
LOAN_NOTICE_KIND = {
    "loan_issued": "loan_issued",
    "loan_returned": "loan_returned",
    "loan_extension_approved": "loan_extension_decision",
    "loan_extension_rejected": "loan_extension_decision",
    "loan_due_soon": "loan_due_soon",
    "loan_overdue": "loan_overdue",
}
NOTICE_KIND = {**RESERVATION_NOTICE_KIND, **LOAN_NOTICE_KIND}
REMINDER_KINDS = frozenset({"loan_due_soon", "loan_overdue"})


def recipient_allowed(member):
    return colony_reminders.recipient_allowed(member)


@contextmanager
def delivery_guard():
    with transaction.atomic():
        role_admin.lock_control()
        yield


def current_notices():
    """Keep distinct decisions within the same confirmation, until cancellation."""
    return EquipmentNotice.objects.filter(
        reservation__isnull=False,
        state="pending", mail_state__in=("", "cancelled", "expired", "dead", "uncertain"),
        decision__reservation_id=F("reservation_id"),
        decision_revision__lte=F("reservation__revision"),
    ).filter(
        Q(kind="decision", recipient_kind="member", decision__action="reservation_confirmed",
          reservation__status="confirmed")
        | Q(kind="decision", recipient_kind="member", decision__action="reservation_rejected",
            reservation__status="rejected")
        | Q(kind="cancellation", decision__action="reservation_cancelled", reservation__status="cancelled")
        | (Q(kind="extension_decision", recipient_kind="member", reservation__status="confirmed",
             extension__reservation_id=F("reservation_id"))
           & (Q(decision__action="extension_approved", extension__status="approved")
              | Q(decision__action="extension_rejected", extension__status="rejected")))
    )


def current_loan_notices():
    now = timezone.now()
    return EquipmentNotice.objects.filter(
        loan__isnull=False, state="pending",
        member_id=F("loan__member_id"),
        mail_state__in=("", "cancelled", "expired", "dead", "uncertain"),
    ).filter(
        Q(kind="loan_due_soon", decision__isnull=True, loan__status="active",
          reminder_due_at=F("loan__due_at"), loan__due_at__gt=now)
        | Q(kind="loan_overdue", decision__isnull=True, loan__status="active",
            reminder_due_at=F("loan__due_at"), loan__due_at__lte=now)
        | Q(kind="loan_issued", recipient_kind="member", decision__isnull=False,
            decision__action="loan_issued", decision__reservation_id__isnull=True,
            decision_revision__lte=F("loan__revision"))
        | Q(kind="loan_returned", recipient_kind="member", decision__isnull=False,
            decision__action="loan_returned", loan__status="returned",
            decision_revision__lte=F("loan__revision"))
        | (Q(kind="loan_extension_decision", recipient_kind="member", decision__isnull=False,
             loan_extension__loan_id=F("loan_id"),
             decision_revision__lte=F("loan__revision"))
           & (Q(decision__action="loan_extension_approved", loan_extension__status="approved")
              | Q(decision__action="loan_extension_rejected", loan_extension__status="rejected")))
    )


def mail_kind_for_notice(notice):
    if notice.decision_id:
        return notice.decision.action
    if notice.kind in REMINDER_KINDS:
        return notice.kind
    return ""


def manual_notices():
    terminal = ("dead", "expired", "uncertain", "cancelled")
    now = timezone.now()
    manual_job = OutboxMessage.objects.filter(
        Q(state__in=terminal) | Q(state="pending", expires_at__lte=now),
        kind=OuterRef("decision__action"), pk=OuterRef("mail_event"),
    )
    loan_job = OutboxMessage.objects.filter(
        Q(state__in=terminal) | Q(state="pending", expires_at__lte=now),
        kind__in=LOAN_MAIL_KINDS, pk=OuterRef("mail_event"),
    )
    reservation_manual = current_notices().filter(
        Q(mail_event__isnull=True) | Q(mail_state__in=terminal) | Exists(manual_job),
    ).values("pk")
    loan_manual = current_loan_notices().filter(
        Q(mail_event__isnull=True) | Q(mail_state__in=terminal) | Exists(loan_job),
    ).values("pk")
    return EquipmentNotice.objects.filter(
        Q(pk__in=reservation_manual) | Q(pk__in=loan_manual),
    )


def _context_for(reservation):
    return {"path": reverse("equipment:reservation_detail", kwargs={"reservation_id": reservation.pk})}


def _loan_context_for(loan):
    return {"path": reverse("equipment:my_loans")}


@sensitive_variables()
def _reservation_delivery_allowed(payload):
    if not role_admin.operations_enabled():
        return False
    notice = current_notices().select_related(
        "reservation__member__user", "decision",
    ).filter(
        mail_event=payload["event"], reservation_id=payload["reservation_id"],
        recipient_kind="member", decision_id=payload["decision_id"], decision__action=payload["kind"],
        decision_revision=payload["revision"], extension_id=payload.get("extension_id"),
        mail_state="",
    ).first()
    if not notice or notice.decision.details.get("revision") != notice.decision_revision:
        return False
    reservation = notice.reservation
    member = reservation.member
    if not recipient_allowed(member):
        return False
    if payload["recipients"] != [member.contact_email.strip().lower()]:
        return False
    return payload["context"] == _context_for(reservation) and payload["reply_to"] == []


def _reminder_payload_matches(payload, kind, notice):
    if kind not in REMINDER_KINDS:
        return True
    payload_due = payload.get("reminder_due_at")
    payload_scheduled = payload.get("reminder_scheduled_for")
    if payload_due is None and payload_scheduled is None:
        # Only notices explicitly marked by the #87 migration may use the
        # legacy payload shape; new #88 slots always carry both time fields.
        return kind == "loan_overdue" and notice.legacy_reminder
    return (
        payload_due == notice.reminder_due_at.isoformat()
        and payload_scheduled == notice.reminder_scheduled_for.isoformat()
    )


def _loan_notice_for_payload(payload):
    kind = payload["kind"]
    if kind not in LOAN_MAIL_KINDS or payload.get("notice_id") is None:
        return None
    filters = {
        "pk": payload["notice_id"], "mail_event": payload["event"],
        "loan_id": payload["loan_id"], "recipient_kind": "member", "mail_state": "",
        "decision_revision": payload["revision"],
    }
    extension_id = payload.get("loan_extension_id")
    if kind in REMINDER_KINDS:
        if payload.get("decision_id") or extension_id:
            return None
        filters.update(kind=kind, decision__isnull=True)
    else:
        filters.update(kind=LOAN_NOTICE_KIND[kind], decision_id=payload["decision_id"],
                       decision__action=kind)
        needs_extension = kind in {"loan_extension_approved", "loan_extension_rejected"}
        if needs_extension and not extension_id:
            return None
        if extension_id and not needs_extension:
            return None
        if extension_id:
            filters["loan_extension_id"] = extension_id
    notice = current_loan_notices().select_related(
        "loan__member__user", "loan__reservation", "decision", "loan_extension",
    ).filter(**filters).first()
    if notice is None or not _reminder_payload_matches(payload, kind, notice):
        return None
    return notice


@sensitive_variables()
def _loan_delivery_allowed(payload):
    if not role_admin.operations_enabled():
        return False
    notice = _loan_notice_for_payload(payload)
    if notice is None:
        return False
    member = notice.loan.member
    if (
        (notice.decision_id and (
            notice.decision.action != payload["kind"]
            or notice.decision.details.get("revision") != notice.decision_revision
        ))
        or not recipient_allowed(member)
        or payload["recipients"] != [member.contact_email.strip().lower()]
    ):
        return False
    now = timezone.now()
    if payload["kind"] == "loan_due_soon" and notice.loan.due_at <= now:
        return False
    if payload["kind"] == "loan_overdue" and notice.loan.due_at > now:
        return False
    return payload["context"] == _loan_context_for(notice.loan) and payload["reply_to"] == []


@sensitive_variables()
def delivery_allowed(payload):
    kind = payload["kind"]
    if kind in LOAN_MAIL_KINDS:
        return _loan_delivery_allowed(payload)
    if kind not in RESERVATION_MAIL_KINDS:
        return False
    return _reservation_delivery_allowed(payload)


@sensitive_variables()
def enqueue_notice(notice):
    reservation, audit, kind = notice.reservation, notice.decision, notice.decision.action
    if kind not in RESERVATION_MAIL_KINDS:
        raise ValidationError("Ungültige Gerätebenachrichtigung.")
    member = reservation.member
    event_id = notice.mail_event
    payload = {
        "event": str(event_id), "kind": kind, "reservation_id": str(reservation.pk),
        "decision_id": str(audit.pk), "revision": notice.decision_revision,
        "recipients": [member.contact_email.strip().lower()],
        "context": _context_for(reservation), "reply_to": [],
    }
    if notice.extension_id:
        payload["extension_id"] = str(notice.extension_id)
    if not delivery_allowed(payload):
        raise ValidationError("Gerätebenachrichtigung benötigt einen verifizierten Test-E-Mail-Zugang.")
    mail.message_for(kind, payload["recipients"], payload["context"])
    outbox.lock_enqueue()
    if OutboxMessage.objects.exclude(encrypted_payload="").count() >= outbox.MAX_QUEUE:
        raise QueueFull("Gerätebenachrichtigung nicht möglich: Mailwarteschlange ausgelastet.")
    now = timezone.now()
    key = outbox.digest(f"{audit.pk}:{reservation.pk}", kind + ".equipment")
    return OutboxMessage.objects.create(
        id=event_id, dedup_key=key, payload_digest=outbox.digest(key, kind + ".contents"),
        kind=kind, encrypted_payload=outbox.encode(payload),
        available_at=now, expires_at=now + outbox.LIFETIME,
    )


@sensitive_variables()
def enqueue_loan_notice(notice):
    loan = notice.loan
    audit = notice.decision
    kind = mail_kind_for_notice(notice)
    if kind not in LOAN_MAIL_KINDS or not notice.mail_event:
        raise ValidationError("Ungültige Leihbenachrichtigung.")
    member = loan.member
    event_id = notice.mail_event
    payload = {
        "event": str(event_id), "kind": kind, "loan_id": str(loan.pk),
        "notice_id": str(notice.pk), "revision": notice.decision_revision,
        "recipients": [member.contact_email.strip().lower()],
        "context": _loan_context_for(loan), "reply_to": [],
    }
    if audit:
        payload["decision_id"] = str(audit.pk)
    if notice.loan_extension_id:
        payload["loan_extension_id"] = str(notice.loan_extension_id)
    if kind in REMINDER_KINDS:
        payload["reminder_due_at"] = notice.reminder_due_at.isoformat()
        payload["reminder_scheduled_for"] = notice.reminder_scheduled_for.isoformat()
    if not delivery_allowed(payload):
        raise ValidationError("Leihbenachrichtigung benötigt einen verifizierten Test-E-Mail-Zugang.")
    mail.message_for(kind, payload["recipients"], payload["context"])
    outbox.lock_enqueue()
    if OutboxMessage.objects.exclude(encrypted_payload="").count() >= outbox.MAX_QUEUE:
        raise QueueFull("Leihbenachrichtigung nicht möglich: Mailwarteschlange ausgelastet.")
    now = timezone.now()
    key = outbox.digest(f"{audit.pk if audit else notice.pk}:{loan.pk}", kind + ".equipment")
    return OutboxMessage.objects.create(
        id=event_id, dedup_key=key, payload_digest=outbox.digest(key, kind + ".contents"),
        kind=kind, encrypted_payload=outbox.encode(payload),
        available_at=now, expires_at=now + outbox.LIFETIME,
    )


RESERVATION_INBOX_KINDS = {
    "reservation_confirmed": "equipment_reservation_confirmed",
    "reservation_rejected": "equipment_reservation_rejected",
    "reservation_cancelled": "equipment_reservation_cancelled",
    "extension_approved": "equipment_extension_approved",
    "extension_rejected": "equipment_extension_rejected",
}
LOAN_INBOX_KINDS = {
    "loan_issued": "equipment_loan_issued",
    "loan_returned": "equipment_loan_returned",
    "loan_extension_approved": "equipment_loan_extension_approved",
    "loan_extension_rejected": "equipment_loan_extension_rejected",
}
REMINDER_INBOX_KINDS = {
    "loan_due_soon": "equipment_loan_due_soon",
    "loan_overdue": "equipment_loan_overdue",
}


def notify_member(reservation, audit, kind, *, extension=None):
    """Create the delivery obligation; mail when possible, else a manual task.

    Returns an ``EquipmentNotice`` that tracks the terminal mail outcome or the
    manual steward task. Raises nothing; a full queue or unsafe channel becomes
    a manual task instead of rolling back the domain change.
    """
    notice = EquipmentNotice.objects.create(
        decision=audit, extension=extension, decision_revision=reservation.revision,
        reservation=reservation, member=reservation.member,
        kind=NOTICE_KIND[kind], recipient_kind="member",
        mail_event=uuid4() if recipient_allowed(reservation.member) else None,
    )
    in_app_kind = RESERVATION_INBOX_KINDS.get(kind)
    if in_app_kind is not None:
        from notifications import inbox

        inbox.notify_member(
            reservation.member, in_app_kind, target_id=str(reservation.pk),
            event_key=f"equipment-reservation:{reservation.pk}:{audit.pk}:{in_app_kind}",
        )
    if not notice.mail_event:
        return notice
    try:
        enqueue_notice(notice)
    except (QueueFull, ValidationError):
        notice.mail_event = None
        notice.save(update_fields=["mail_event"])
    return notice


def notify_loan_member(loan, audit, kind, *, extension=None):
    """Notify the borrower about issue, return or extension decisions."""
    if kind not in LOAN_NOTICE_KIND or kind in REMINDER_KINDS:
        raise ValidationError("Ungültige Leihbenachrichtigung.")
    notice = EquipmentNotice.objects.create(
        decision=audit, loan=loan, loan_extension=extension, member=loan.member,
        decision_revision=loan.revision, reservation=None, extension=None,
        kind=LOAN_NOTICE_KIND[kind], recipient_kind="member",
        mail_event=uuid4() if recipient_allowed(loan.member) else None,
    )
    in_app_kind = LOAN_INBOX_KINDS.get(kind)
    if in_app_kind is not None:
        from notifications import inbox

        inbox.notify_member(
            loan.member, in_app_kind, target_id=str(loan.pk),
            event_key=f"equipment-loan:{loan.pk}:{audit.pk}:{in_app_kind}",
        )
    if not notice.mail_event:
        return notice
    try:
        enqueue_loan_notice(notice)
    except (QueueFull, ValidationError):
        notice.mail_event = None
        notice.save(update_fields=["mail_event"])
    return notice


def create_loan_reminder(loan, kind, *, scheduled_for):
    """Create one due-soon/overdue reminder obligation with mail fallback."""
    if kind not in REMINDER_KINDS or scheduled_for is None:
        raise ValidationError("Ungültige Leihbenachrichtigung.")
    can_mail = bool(recipient_allowed(loan.member) and mail.transport_ready())
    notice = EquipmentNotice(
        decision=None, loan=loan, loan_extension=None, reservation=None, extension=None,
        member=loan.member, decision_revision=loan.revision, reminder_due_at=loan.due_at,
        reminder_scheduled_for=scheduled_for, kind=kind, recipient_kind="member",
        mail_event=uuid4() if can_mail else None,
    )
    notice.full_clean()
    notice.save()
    from notifications import inbox

    inbox.notify_member(
        loan.member, REMINDER_INBOX_KINDS[kind], target_id=str(loan.pk),
        event_key=(
            f"equipment-loan-reminder:{loan.pk}:{loan.member_id}:{kind}:"
            f"{loan.due_at.isoformat()}:{scheduled_for.isoformat()}"
        ),
    )
    if notice.mail_event:
        try:
            enqueue_loan_notice(notice)
        except (QueueFull, ValidationError):
            notice.mail_event = None
            notice.save(update_fields=["mail_event"])
    return notice


def create_due_soon_notice(loan, scheduled_for):
    return create_loan_reminder(loan, "loan_due_soon", scheduled_for=scheduled_for)


def create_overdue_notice(loan, scheduled_for=None):
    return create_loan_reminder(
        loan, "loan_overdue", scheduled_for=scheduled_for or loan.due_at,
    )


def steward_cancellation_notice(reservation, audit):
    """Steward task after a member cancels a confirmed reservation."""
    return EquipmentNotice.objects.create(
        reservation=reservation, decision=audit, decision_revision=reservation.revision,
        member=reservation.member, kind="cancellation", recipient_kind="steward",
    )


def retain_terminal_history(job_ids):
    """Keep the terminal mail outcome when the shared outbox purges its metadata."""
    states = OutboxMessage.objects.filter(pk=OuterRef("mail_event")).values("state")[:1]
    EquipmentNotice.objects.filter(mail_event__in=job_ids).update(mail_state=Subquery(states))
