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
from django.db.models import F, OuterRef, Q, Subquery
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from accounts import role_admin
from members import colony_reminders
from notifications import mail, outbox
from notifications.models import OutboxMessage
from notifications.outbox import QueueFull

from .models import EquipmentNotice

MAIL_KINDS = frozenset({
    "reservation_confirmed", "reservation_rejected", "reservation_cancelled",
    "extension_approved", "extension_rejected",
})
NOTICE_KIND = {
    "reservation_confirmed": "decision",
    "reservation_rejected": "decision",
    "reservation_cancelled": "cancellation",
    "extension_approved": "extension_decision",
    "extension_rejected": "extension_decision",
}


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


def manual_notices():
    terminal = ("dead", "expired", "uncertain", "cancelled")
    manual_job = OutboxMessage.objects.filter(
        Q(state__in=terminal) | Q(state="pending", expires_at__lte=timezone.now()),
        kind=OuterRef("decision__action"), pk=OuterRef("mail_event"),
    )
    from django.db.models import Exists

    return current_notices().filter(
        Q(mail_event__isnull=True) | Q(mail_state__in=terminal) | Exists(manual_job),
    )


def _context_for(reservation):
    return {"path": reverse("equipment:reservation_detail", kwargs={"reservation_id": reservation.pk})}


@sensitive_variables()
def delivery_allowed(payload):
    kind = payload["kind"]
    if kind not in MAIL_KINDS:
        return False
    if not role_admin.local_enabled():
        return False
    notice = current_notices().select_related(
        "reservation__member__user", "decision",
    ).filter(
        mail_event=payload["event"], reservation_id=payload["reservation_id"],
        recipient_kind="member", decision_id=payload["decision_id"], decision__action=kind,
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


@sensitive_variables()
def enqueue_notice(notice):
    reservation, audit, kind = notice.reservation, notice.decision, notice.decision.action
    if kind not in MAIL_KINDS:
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


def notify_member(reservation, audit, kind, *, extension=None):
    """Create the delivery obligation; mail when possible, else a manual task.

    Returns an ``EquipmentNotice`` that tracks the terminal mail outcome or the
    manual steward task. Raises nothing; a full queue or unsafe channel becomes
    a manual task instead of rolling back the domain change.
    """
    notice = EquipmentNotice.objects.create(
        decision=audit, extension=extension, decision_revision=reservation.revision,
        reservation=reservation, kind=NOTICE_KIND[kind], recipient_kind="member",
        mail_event=uuid4() if recipient_allowed(reservation.member) else None,
    )
    if not notice.mail_event:
        return notice
    try:
        enqueue_notice(notice)
    except (QueueFull, ValidationError):
        notice.mail_event = None
        notice.save(update_fields=["mail_event"])
    return notice


def steward_cancellation_notice(reservation, audit):
    """Steward task after a member cancels a confirmed reservation."""
    return EquipmentNotice.objects.create(
        reservation=reservation, decision=audit, decision_revision=reservation.revision,
        kind="cancellation", recipient_kind="steward",
    )


def retain_terminal_history(job_ids):
    """Keep the terminal mail outcome when the shared outbox purges its metadata."""
    states = OutboxMessage.objects.filter(pk=OuterRef("mail_event")).values("state")[:1]
    EquipmentNotice.objects.filter(mail_event__in=job_ids).update(mail_state=Subquery(states))
