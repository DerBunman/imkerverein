"""Durable, bounded event reminders for confirmed participants; no live SMTP.

Reminders are scheduled lazily once their due time has arrived, mirroring the
colony and fee reminder adapters. A time or series change bumps the event
revision and a re-registration bumps the registration generation, so a stale
reminder is either never scheduled or cancelled by the delivery re-check.
"""
from datetime import timedelta
from time import monotonic

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import DurationField, Exists, ExpressionWrapper, F, OuterRef
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from accounts import role_admin
from members import colony_reminders
from notifications import mail
from notifications.outbox import QueueFull, restore_quarantine_active

from . import access, notifications
from .models import Event, EventReminder, ManualNotice, Registration

MAX_REMINDERS_PER_RUN = 50
MAX_EVENTS = 100
MAX_LEAD_HOURS = 168
MAX_SECONDS = 10


def reminder_time(event):
    return event.starts_at - timedelta(hours=event.reminder_hours)


def due(event, now):
    return (
        event.reminder_enabled and event.published and not event.cancelled
        and event.starts_at > now and reminder_time(event) <= now
    )


@sensitive_variables()
@transaction.atomic
def schedule_one(event_id, registration_id):
    """Schedule one reminder obligation under the shared domain lock, idempotently."""
    role_admin.lock_control()
    if not role_admin.local_enabled() or restore_quarantine_active(lock=True):
        return False
    event = Event.objects.select_for_update().filter(pk=event_id).first()
    registration = Registration.objects.select_related("member__user", "event").filter(
        pk=registration_id, event_id=event_id, state="confirmed",
    ).first()
    if event is None or registration is None or not due(event, timezone.now()):
        return False
    if EventReminder.objects.filter(
        registration=registration, generation=registration.generation,
        revision=event.revision, reminder_version=event.reminder_version,
    ).exists():
        return False
    due_at = reminder_time(event)
    record = EventReminder.objects.create(
        event=event, registration=registration, generation=registration.generation,
        revision=event.revision, reminder_version=event.reminder_version, due_at=due_at,
    )
    try:
        job = _enqueue_reminder(registration, record)
    except QueueFull:
        # Capacity is transient. Keep this generation eligible for a later pass.
        record.delete()
        return False
    if job is not None:
        record.mail_event = job.pk
        record.save(update_fields=["mail_event"])
    ManualNotice.objects.create(
        event=event, registration=registration, kind="reminder",
        mail_event=record.mail_event, occasion_at=due_at,
    )
    return True


def _enqueue_reminder(registration, record):
    member = registration.member
    if (not colony_reminders.recipient_allowed(member)
            or not access.notification_audience_allowed(member.user, registration.event)):
        return None
    try:
        return notifications.enqueue_notice(registration, record, "event_reminder")
    except QueueFull:
        raise
    except ValidationError:
        # Invalid origin or unavailable recipient: keep one manual obligation.
        return None


def _due_candidates(now):
    lead = ExpressionWrapper(F("event__reminder_hours") * timedelta(hours=1),
                             output_field=DurationField())
    recorded = EventReminder.objects.filter(
        registration_id=OuterRef("pk"), generation=OuterRef("generation"),
        revision=OuterRef("event__revision"), reminder_version=OuterRef("event__reminder_version"),
    )
    return Registration.objects.filter(
        ~Exists(recorded), state="confirmed", event__reminder_enabled=True,
        event__published=True, event__cancelled=False, event__starts_at__gt=now,
        event__starts_at__lte=now + timedelta(hours=MAX_LEAD_HOURS),
    ).filter(event__starts_at__lte=now + lead).order_by(
        "event__starts_at", "event_id", "pk",
    ).values_list("event_id", "pk")[:MAX_EVENTS]


def schedule_due():
    """Bounded local-worker pass; returns the number of newly scheduled reminders."""
    if not role_admin.local_enabled() or not mail.transport_ready() or restore_quarantine_active():
        return 0
    queued = 0
    deadline = monotonic() + MAX_SECONDS
    for event_id, registration_id in _due_candidates(timezone.now()):
        if monotonic() >= deadline or queued >= MAX_REMINDERS_PER_RUN:
            break
        queued += int(schedule_one(event_id, registration_id))
    return queued
