"""Pickup-ready notification via the shared durable outbox (#65).

A verified active member address and available local transport enqueue a
durable outbox mail bound to one OrderNotice/order. Missing verification,
transport/restore fence or a full queue fall back to exactly one manual
order-manager task instead of silently dropping or duplicating a message.
"""
from contextlib import contextmanager
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import OuterRef, Subquery
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from accounts import role_admin
from members import colony_reminders
from notifications import mail, outbox
from notifications.models import OutboxMessage
from notifications.outbox import QueueFull

from .models import OrderNotice

MAIL_KIND = "order_pickup_ready"
MAIL_KINDS = frozenset({MAIL_KIND})


def recipient_allowed(member):
    return colony_reminders.recipient_allowed(member)


def context_for(order):
    return {
        "path": reverse("orders:order_detail", kwargs={"order_id": order.pk}),
        "order_number": order.order_number,
    }


@contextmanager
def delivery_guard():
    with transaction.atomic():
        role_admin.lock_control()
        yield


@sensitive_variables()
def delivery_allowed(payload):
    if not role_admin.operations_enabled():
        return False
    try:
        if (
            payload.get("kind") != MAIL_KIND or payload.get("reply_to") != []
            or not isinstance(payload.get("event"), str)
            or not isinstance(payload.get("notice_id"), str)
            or not isinstance(payload.get("order_id"), str)
            or not isinstance(payload.get("member_id"), str)
            or not isinstance(payload.get("context"), dict)
        ):
            return False
        notice = (
            OrderNotice.objects.select_related("order__member__user", "order__campaign")
            .filter(
                pk=payload["notice_id"], order_id=payload["order_id"],
                order__member_id=payload["member_id"], kind="pickup_ready",
                recipient_kind="member", state="pending",
                mail_event=payload["event"], mail_state="",
            )
            .first()
        )
        if notice is None:
            return False
        order = notice.order
        member = order.member
        if (
            order.status != "confirmed" or order.pickup_status != "ready"
            or order.campaign.status == "cancelled"
            or not recipient_allowed(member)
        ):
            return False
        address = member.contact_email.strip().lower()
        return (
            payload.get("recipients") == [address]
            and payload.get("context") == context_for(order)
        )
    except (ValidationError, ValueError, TypeError, KeyError):
        return False


def _payload_for(notice, order):
    return {
        "event": str(notice.mail_event), "kind": MAIL_KIND,
        "notice_id": str(notice.pk), "order_id": str(order.pk),
        "member_id": str(order.member_id),
        "recipients": [order.member.contact_email.strip().lower()],
        "context": context_for(order), "reply_to": [],
    }


@sensitive_variables()
def enqueue_notice(notice):
    order = notice.order
    payload = _payload_for(notice, order)
    if not delivery_allowed(payload):
        raise ValidationError("Abholbenachrichtigung benötigt einen verifizierten Test-E-Mail-Zugang.")
    mail.message_for(MAIL_KIND, payload["recipients"], payload["context"])
    outbox.lock_enqueue()
    if OutboxMessage.objects.exclude(encrypted_payload="").count() >= outbox.MAX_QUEUE:
        raise QueueFull("Abholbenachrichtigung nicht möglich: Mailwarteschlange ausgelastet.")
    now = timezone.now()
    key = outbox.digest(f"{order.pk}:pickup_ready", "order.pickup.event")
    payload_digest = outbox.digest(f"{key}:{notice.pk}", "order.pickup.contents")
    previous = OutboxMessage.objects.filter(dedup_key=key).first()
    if previous is not None:
        if (
            previous.kind == MAIL_KIND and previous.payload_digest == payload_digest
            and str(previous.pk) == str(notice.mail_event)
        ):
            return previous
        raise ValidationError("Mailauftrag bereits vergeben.")
    return OutboxMessage.objects.create(
        id=notice.mail_event, dedup_key=key, payload_digest=payload_digest,
        kind=MAIL_KIND, encrypted_payload=outbox.encode(payload),
        available_at=now, expires_at=now + outbox.LIFETIME,
    )


def notify_pickup_ready(order, actor, audit):
    """Create the single ready notification obligation; never raises for mail limits."""
    from notifications import inbox

    inbox.notify_member(
        order.member, "order_pickup_ready", target_id=str(order.pk),
        event_key=f"order-pickup-ready:{order.pk}",
    )
    existing = OrderNotice.objects.select_for_update().filter(
        order=order, kind="pickup_ready",
    ).first()
    if existing is not None:
        return existing
    can_mail = recipient_allowed(order.member) and mail.transport_ready()
    event = uuid4() if can_mail else None
    notice = OrderNotice.objects.create(
        order=order, kind="pickup_ready",
        recipient_kind="member" if event else "manager",
        mail_event=event,
    )
    if event is None:
        return notice
    try:
        with transaction.atomic():
            job = enqueue_notice(notice)
            if job.pk != notice.mail_event:
                notice.mail_event = job.pk
                notice.save(update_fields=["mail_event"])
    except (QueueFull, ValidationError, IntegrityError):
        notice.mail_event = None
        notice.recipient_kind = "manager"
        notice.save(update_fields=["mail_event", "recipient_kind"])
    return notice


def retain_terminal_history(job_ids):
    """Keep terminal mail state after the shared outbox purges its metadata."""
    states = OutboxMessage.objects.filter(pk=OuterRef("mail_event")).values("state")[:1]
    errors = OutboxMessage.objects.filter(pk=OuterRef("mail_event")).values("error_code")[:1]
    OrderNotice.objects.filter(mail_event__in=job_ids).update(
        mail_state=Subquery(states), mail_error=Subquery(errors),
    )
