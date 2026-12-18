"""Synthetic-only promotion messages using the shared durable outbox."""
from contextlib import contextmanager
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.db.models import OuterRef, Subquery
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from accounts import role_admin
from members import colony_reminders
from notifications import mail, outbox
from notifications.models import OutboxMessage

from . import access
from .models import EventNoticeBatch, EventNoticeBatchItem, ManualNotice, Registration


@contextmanager
def delivery_guard():
    with transaction.atomic():
        role_admin.lock_control()
        yield


@sensitive_variables()
def delivery_allowed(payload):
    kind = payload["kind"]
    if kind not in {"event_promotion", "event_cancel", "event_change"}:
        return False
    expected_state = "confirmed" if kind == "event_promotion" else payload["state"]
    if expected_state not in {"confirmed", "waiting"}:
        return False
    registration = Registration.objects.select_related("event", "member__user").filter(
        pk=payload["registration_id"], generation=payload["generation"], state=expected_state,
        event__published=True, event__cancelled=kind == "event_cancel",
    ).first()
    if not registration or not role_admin.local_enabled():
        return False
    if kind == "event_change" and registration.event.revision != payload["event_revision"]:
        return False
    if kind == "event_promotion" and registration.event.starts_at <= timezone.now():
        return False
    member = registration.member
    return bool(
        colony_reminders.recipient_allowed(member)
        and access.notification_audience_allowed(member.user, registration.event)
        and payload["recipients"] == [member.contact_email.strip().lower()]
        and payload["context"] == {"path": reverse("accounts:login")}
    )


@sensitive_variables()
def enqueue_notice(registration, audit, kind):
    if kind not in {"event_promotion", "event_cancel", "event_change"}:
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
    if not delivery_allowed(payload):
        raise ValidationError("Terminbenachrichtigung benötigt einen verifizierten Test-E-Mail-Zugang.")
    mail.message_for(kind, payload["recipients"], payload["context"])
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [outbox.ENQUEUE_LOCK])
    if OutboxMessage.objects.exclude(encrypted_payload="").count() >= outbox.MAX_QUEUE:
        raise ValidationError("Nachrücken nicht möglich: Mailwarteschlange ausgelastet.")
    now = timezone.now()
    key = outbox.digest(f"{audit.pk}:{registration.pk}", kind + ".event")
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


def deliver_recipient(registration, audit, kind):
    """Enqueue the mail job or fall back to a manual notice; return (notice, outcome).

    Raises ValidationError only when the durable queue is full, so batch callers
    can leave the snapshot item open instead of reporting it as delivered.
    """
    member = registration.member
    notice_kind = {"event_promotion": "promotion", "event_cancel": "cancellation", "event_change": "change"}[kind]
    if (not colony_reminders.recipient_allowed(member)
            or not access.notification_audience_allowed(member.user, registration.event)):
        return ManualNotice.objects.create(
            event=registration.event, registration=registration,
            kind=notice_kind,
        ), "manual"
    job = enqueue_notice(registration, audit, kind)
    return ManualNotice.objects.create(
        event=registration.event, registration=registration,
        kind=notice_kind,
        mail_event=job.pk,
    ), "mail"


def notify_member(registration, audit, kind):
    notice, _ = deliver_recipient(registration, audit, kind)
    return notice


def retain_terminal_history(job_ids):
    """Keep terminal mail outcome when the shared outbox purges its metadata."""
    states = OutboxMessage.objects.filter(pk=OuterRef("mail_event")).values("state")[:1]
    ManualNotice.objects.filter(mail_event__in=job_ids).update(mail_state=Subquery(states))
