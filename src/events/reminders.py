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
from notifications import mail
from notifications import preferences as notification_preferences
from notifications.models import NotificationPreference, OutboxMessage
from notifications.outbox import PREFERENCE_REVOKED, QueueFull, restore_quarantine_active

from . import notifications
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
    if not role_admin.operations_enabled() or restore_quarantine_active(lock=True):
        return False
    event = Event.objects.select_for_update().filter(pk=event_id).first()
    registration = Registration.objects.select_related("member__user", "event").filter(
        pk=registration_id, event_id=event_id, state="confirmed",
    ).first()
    if event is None or registration is None or not due(event, timezone.now()):
        return False
    if not notification_preferences.optional_category_enabled(registration.member, "events"):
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
    if job is not None:
        from notifications import inbox

        inbox.notify_member(
            registration.member, "event_reminder", target_id=str(event.pk),
            event_key=(
                f"event-reminder:{event.pk}:{registration.pk}:{registration.generation}:"
                f"{event.revision}:{event.reminder_version}"
            ),
        )
    return True


def _enqueue_reminder(registration, record):
    if not notifications.notice_allowed("event_reminder", registration.member, registration.event):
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
    opted_out = NotificationPreference.objects.filter(
        user_id=OuterRef("member__user_id"), events_enabled=False,
    )
    return Registration.objects.filter(
        ~Exists(recorded), ~Exists(opted_out), state="confirmed", event__reminder_enabled=True,
        event__published=True, event__cancelled=False, event__starts_at__gt=now,
        member__user__is_active=True,
        event__starts_at__lte=now + timedelta(hours=MAX_LEAD_HOURS),
    ).filter(event__starts_at__lte=now + lead).order_by(
        "event__starts_at", "event_id", "pk",
    ).values_list("event_id", "pk")[:MAX_EVENTS]


def schedule_due():
    """Bounded local-worker pass; returns the number of newly scheduled reminders."""
    if not role_admin.operations_enabled() or not mail.transport_ready() or restore_quarantine_active():
        return 0
    queued = 0
    deadline = monotonic() + MAX_SECONDS
    for event_id, registration_id in _due_candidates(timezone.now()):
        if monotonic() >= deadline or queued >= MAX_REMINDERS_PER_RUN:
            break
        queued += int(schedule_one(event_id, registration_id))
    return queued


def cancel_optional_reminders_for_user(user):
    """Terminate pending optional event reminders after an opt-out.

    Caller holds ``RoleControl`` and the surrounding transaction. Pending mail
    jobs become terminal cancelled (never revived by later re-enabling), pending
    manual reminder tasks become superseded so they neither appear as manual
    fallback nor remain completable.
    """
    reminder_jobs = set(
        ManualNotice.objects.filter(
            registration__member__user_id=user.pk, kind="reminder", state="pending",
            mail_event__isnull=False,
        ).values_list("mail_event", flat=True),
    ) | set(
        EventReminder.objects.filter(
            registration__member__user_id=user.pk, mail_event__isnull=False,
        ).values_list("mail_event", flat=True),
    )
    if reminder_jobs:
        now = timezone.now()
        locked = OutboxMessage.objects.select_for_update().filter(pk__in=reminder_jobs)
        for job in locked:
            if job.state == "pending" or (
                job.state == "dead" and job.error_code == "connect"
            ):
                job.state = "cancelled"
                job.error_code = "event_unavailable"
                job.encrypted_payload = ""
                job.save(update_fields=["state", "error_code", "encrypted_payload", "updated_at"])
            elif job.state == "sending":
                if job.lease_until is not None and job.lease_until <= now:
                    # Lease expired: an SMTP handover may have happened; never
                    # report this ambiguous outcome as safely cancelled.
                    job.state = "uncertain"
                    job.error_code = "lease_expired"
                    job.lease_until = None
                    job.lease_token = None
                    job.encrypted_payload = ""
                    job.save(update_fields=[
                        "state", "error_code", "lease_until", "lease_token",
                        "encrypted_payload", "updated_at",
                    ])
                else:
                    # Claimed but not yet submitted; the worker/guard and the
                    # delivery check will terminate it cancelled before sending.
                    job.error_code = PREFERENCE_REVOKED
                    job.save(update_fields=["error_code", "updated_at"])
    ManualNotice.objects.filter(
        registration__member__user_id=user.pk, kind="reminder", state="pending",
    ).update(state="superseded")
    from notifications import inbox

    inbox.remove_optional_reminders_for_user(user)


def supersede_manual_for_job(job_id):
    """A cancelled/refused reminder mail leaves no manual substitute task."""
    ManualNotice.objects.filter(
        kind="reminder", state="pending", mail_event=job_id,
    ).update(state="superseded")
