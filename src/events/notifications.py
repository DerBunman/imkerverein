"""Synthetic-only event messages using the shared durable outbox."""
from contextlib import contextmanager
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import OuterRef, Subquery
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from accounts import role_admin
from members import colony_reminders
from notifications import mail, outbox
from notifications import preferences as notification_preferences
from notifications.models import OutboxMessage
from notifications.outbox import QueueFull

from . import access
from .models import (
    EventNoticeBatch,
    EventNoticeBatchItem,
    GuestRegistration,
    ManualNotice,
    Registration,
)

MEMBER_KINDS = {
    "event_promotion", "event_cancel", "event_change",
    "event_confirm", "event_removed", "event_reminder",
}
GUEST_KINDS = {"event_guest", "event_guest_removed"}
EVENT_KINDS = MEMBER_KINDS | GUEST_KINDS

NOTICE_KIND = {
    "event_promotion": "promotion", "event_cancel": "cancellation", "event_change": "change",
    "event_confirm": "confirmation", "event_removed": "removal", "event_reminder": "reminder",
    "event_guest": "guest", "event_guest_removed": "guest_removal",
}


@contextmanager
def delivery_guard():
    with transaction.atomic():
        role_admin.lock_control()
        yield


@sensitive_variables()
def delivery_allowed(payload):
    kind = payload["kind"]
    if kind in GUEST_KINDS:
        return _guest_delivery_allowed(payload)
    if kind not in MEMBER_KINDS:
        return False
    state = payload["state"]
    if kind in {"event_cancel", "event_change"}:
        if state not in {"confirmed", "waiting"}:
            return False
    elif kind in {"event_promotion", "event_confirm", "event_reminder"}:
        if state != "confirmed":
            return False
    else:  # event_removed
        if state != "cancelled":
            return False
    registration = Registration.objects.select_related("event", "member__user").filter(
        pk=payload["registration_id"], generation=payload["generation"], state=state,
        event__published=True, event__cancelled=kind == "event_cancel",
    ).first()
    if not registration or not role_admin.operations_enabled():
        return False
    event = registration.event
    if kind == "event_change" and event.revision != payload["event_revision"]:
        return False
    if kind in {"event_promotion", "event_confirm"} and event.starts_at <= timezone.now():
        return False
    if kind == "event_reminder" and (
        event.revision != payload["event_revision"]
        or event.reminder_version != payload["reminder_version"]
        or not event.reminder_enabled or event.reminder_hours != payload["reminder_hours"]
        or event.starts_at <= timezone.now()
    ):
        return False
    member = registration.member
    return _member_delivery_allowed(kind, member, event) and bool(
        payload["recipients"] == [member.contact_email.strip().lower()]
        and payload["context"] == {"path": reverse("accounts:login")}
    )


def _member_delivery_allowed(kind, member, event):
    return bool(
        colony_reminders.recipient_allowed(member)
        and notification_preferences.optional_kind_allowed(kind, member)
        and access.notification_audience_allowed(member.user, event)
    )


def notice_allowed(kind, member, event):
    """Current recipient, optional-category and audience gate for event notices."""
    return _member_delivery_allowed(kind, member, event)


@sensitive_variables()
def _guest_delivery_allowed(payload):
    kind = payload["kind"]
    guest = GuestRegistration.objects.select_related("event").filter(pk=payload["guest_id"]).first()
    if not guest or not role_admin.operations_enabled():
        return False
    state = "confirmed" if kind == "event_guest" else "cancelled"
    if guest.state != state or not guest.event.published or guest.event.cancelled:
        return False
    if kind == "event_guest" and guest.event.starts_at <= timezone.now():
        return False
    email = (guest.email or "").strip().lower()
    return bool(
        mail.address_allowed(email)
        and payload["recipients"] == [email]
        and payload["context"] == {}
    )


@sensitive_variables()
def enqueue_notice(registration, audit, kind):
    if kind not in MEMBER_KINDS:
        raise ValidationError("Ungültige Terminbenachrichtigung.")
    member = registration.member
    event_id = uuid4()
    payload = {
        "event": str(event_id), "kind": kind, "state": registration.state,
        "registration_id": registration.pk, "generation": registration.generation,
        "event_revision": registration.event.revision,
        "recipients": [member.contact_email.strip().lower()],
        "context": {"path": reverse("accounts:login")}, "reply_to": [],
    }
    if kind == "event_reminder":
        payload["reminder_hours"] = registration.event.reminder_hours
        payload["reminder_version"] = registration.event.reminder_version
    if not delivery_allowed(payload):
        raise ValidationError("Terminbenachrichtigung benötigt einen verifizierten Test-E-Mail-Zugang.")
    mail.message_for(kind, payload["recipients"], payload["context"])
    outbox.lock_enqueue()
    if OutboxMessage.objects.exclude(encrypted_payload="").count() >= outbox.MAX_QUEUE:
        raise QueueFull("Terminbenachrichtigung nicht möglich: Mailwarteschlange ausgelastet.")
    now = timezone.now()
    key = outbox.digest(f"{audit.pk}:{registration.pk}", kind + ".event")
    return OutboxMessage.objects.create(
        id=event_id, dedup_key=key, payload_digest=outbox.digest(key, kind + ".contents"),
        kind=kind, encrypted_payload=outbox.encode(payload),
        available_at=now, expires_at=now + outbox.LIFETIME,
    )


@sensitive_variables()
def enqueue_guest_notice(guest, audit, kind):
    if kind not in GUEST_KINDS:
        raise ValidationError("Ungültige Gastbenachrichtigung.")
    email = (guest.email or "").strip().lower()
    event_id = uuid4()
    payload = {
        "event": str(event_id), "kind": kind, "guest_id": str(guest.pk),
        "recipients": [email], "context": {}, "reply_to": [],
    }
    if not _guest_delivery_allowed(payload):
        raise ValidationError("Gastbenachrichtigung benötigt eine verifizierte Test-E-Mail-Adresse.")
    mail.message_for(kind, payload["recipients"], payload["context"])
    outbox.lock_enqueue()
    if OutboxMessage.objects.exclude(encrypted_payload="").count() >= outbox.MAX_QUEUE:
        raise QueueFull("Gastbenachrichtigung nicht möglich: Mailwarteschlange ausgelastet.")
    now = timezone.now()
    key = outbox.digest(f"{audit.pk}:{guest.pk}", kind + ".event")
    return OutboxMessage.objects.create(
        id=event_id, dedup_key=key, payload_digest=outbox.digest(key, kind + ".contents"),
        kind=kind, encrypted_payload=outbox.encode(payload),
        available_at=now, expires_at=now + outbox.LIFETIME,
    )


BATCH_CHUNK = 500


def snapshot_batch(actor, *, occasion, anchor_event, members, guests):
    """Persist one durable recipient snapshot inside the caller's transaction.

    ``members`` and ``guests`` are iterables of ``(registration|guest, audit)``
    pairs carrying the occasion audit used for the deterministic dedup key. The
    caller passes bounded iterators (queryset ``.iterator()`` or generators) so
    neither memory nor the INSERT grows beyond a fixed chunk.
    """
    batch = EventNoticeBatch.objects.create(
        occasion=occasion, created_by=actor, anchor=anchor_event,
    )
    position = 0
    chunk = []
    for registration, audit in members:
        chunk.append(EventNoticeBatchItem(
            batch=batch, event=registration.event, registration=registration,
            generation=registration.generation, revision=registration.event.revision,
            audit=audit, position=position,
        ))
        position += 1
        if len(chunk) >= BATCH_CHUNK:
            EventNoticeBatchItem.objects.bulk_create(chunk)
            chunk = []
    for guest, audit in guests:
        chunk.append(EventNoticeBatchItem(
            batch=batch, event=guest.event, guest=guest, revision=guest.event.revision,
            audit=audit, position=position,
        ))
        position += 1
        if len(chunk) >= BATCH_CHUNK:
            EventNoticeBatchItem.objects.bulk_create(chunk)
            chunk = []
    if chunk:
        EventNoticeBatchItem.objects.bulk_create(chunk)
    return batch


EVENT_INBOX_KINDS = {
    "event_promotion": "event_promoted",
    "event_confirm": "event_confirmed",
    "event_removed": "event_removed",
    "event_cancel": "event_cancelled",
    "event_change": "event_changed",
}


def _notify_in_app(registration, audit, kind):
    in_app_kind = EVENT_INBOX_KINDS.get(kind)
    if in_app_kind is None:
        return
    from notifications import inbox

    inbox.notify_member(
        registration.member, in_app_kind, target_id=str(registration.event_id),
        event_key=f"event-notice:{registration.pk}:{audit.pk}:{in_app_kind}",
    )


def deliver_recipient(registration, audit, kind):
    """Enqueue the mail job or fall back to a manual notice; return (notice, outcome).

    Raises ``QueueFull`` only when the durable queue is at capacity, so batch
    callers can leave the snapshot item open instead of reporting it delivered.
    A configuration/recipient failure falls back to a manual task, never a
    misleading retry. In-app notices use the same current recipient/audience
    gate and are written only after the gate succeeds and delivery remains
    possible (including a transient queue-full retry path).
    """
    member = registration.member
    notice_kind = NOTICE_KIND[kind]
    if not notice_allowed(kind, member, registration.event):
        return ManualNotice.objects.create(
            event=registration.event, registration=registration,
            kind=notice_kind,
        ), "manual"
    try:
        job = enqueue_notice(registration, audit, kind)
    except QueueFull:
        _notify_in_app(registration, audit, kind)
        raise
    except ValidationError:
        return ManualNotice.objects.create(
            event=registration.event, registration=registration,
            kind=notice_kind,
        ), "manual"
    _notify_in_app(registration, audit, kind)
    return ManualNotice.objects.create(
        event=registration.event, registration=registration,
        kind=notice_kind,
        mail_event=job.pk,
    ), "mail"


def notify_member(registration, audit, kind):
    """Single-recipient actions always retain an actionable delivery obligation."""
    try:
        notice, _ = deliver_recipient(registration, audit, kind)
        return notice
    except QueueFull:
        return ManualNotice.objects.create(
            event=registration.event, registration=registration, kind=NOTICE_KIND[kind],
        )


def notify_guest(guest, audit, kind):
    """Enqueue the guest mail job or fall back to a manual notice.

    A full queue is treated like a missing safe channel: a manual task instead of
    rolling back the guest domain change.
    """
    notice_kind = NOTICE_KIND[kind]
    email = (guest.email or "").strip().lower()
    if not mail.address_allowed(email):
        return ManualNotice.objects.create(
            event=guest.event, guest=guest, kind=notice_kind,
        ), "manual"
    try:
        job = enqueue_guest_notice(guest, audit, kind)
    except ValidationError:
        return ManualNotice.objects.create(
            event=guest.event, guest=guest, kind=notice_kind,
        ), "manual"
    return ManualNotice.objects.create(
        event=guest.event, guest=guest, kind=notice_kind, mail_event=job.pk,
    ), "mail"


def retain_terminal_history(job_ids):
    """Keep terminal mail outcome when the shared outbox purges its metadata."""
    states = OutboxMessage.objects.filter(pk=OuterRef("mail_event")).values("state")[:1]
    ManualNotice.objects.filter(mail_event__in=job_ids).update(mail_state=Subquery(states))
