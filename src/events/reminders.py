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
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from accounts import role_admin
from members import colony_reminders
from notifications import mail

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
    member = registration.member
    if (not colony_reminders.recipient_allowed(member)
            or not access.notification_audience_allowed(member.user, event)):
        ManualNotice.objects.create(
            event=event, registration=registration, kind="reminder", occasion_at=due_at,
        )
        return True
    try:
        job = notifications.enqueue_notice(registration, record, "event_reminder")
    except ValidationError:
        # Queue full or transport not ready: leave no obligation and retry later.
        record.delete()
        return False
    record.mail_event = job.pk
    record.save(update_fields=["mail_event"])
    ManualNotice.objects.create(
        event=event, registration=registration, kind="reminder",
        mail_event=job.pk, occasion_at=due_at,
    )
    return True


def schedule_due():
    """Bounded local-worker pass; returns the number of newly scheduled reminders."""
    if not role_admin.local_enabled() or not mail.transport_ready():
        return 0
    now = timezone.now()
    events = Event.objects.filter(
        reminder_enabled=True, published=True, cancelled=False,
        starts_at__gt=now, starts_at__lte=now + timedelta(hours=MAX_LEAD_HOURS),
    ).order_by("starts_at", "pk")[:MAX_EVENTS]
    queued = 0
    deadline = monotonic() + MAX_SECONDS
    for event in events:
        if monotonic() >= deadline or queued >= MAX_REMINDERS_PER_RUN:
            break
        registrations = event.registrations.filter(state="confirmed").order_by("pk")
        for registration_id in registrations.values_list("pk", flat=True):
            if queued >= MAX_REMINDERS_PER_RUN or monotonic() >= deadline:
                return queued
            try:
                queued += int(schedule_one(event.pk, registration_id))
            except ValidationError:
                continue
    return queued
