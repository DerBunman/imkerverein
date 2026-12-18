from datetime import timedelta
from uuid import uuid4

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.permissions import PermissionCode
from events import reminders, selectors, series, services
from events.models import (
    Event,
    EventAudit,
    EventReminder,
    EventSeries,
    GuestRegistration,
    ManualNotice,
    Registration,
)
from notifications import outbox
from notifications.models import OutboxMessage

from .helpers import account
from .test_event_services import request_for, verify_email
from .test_own_profile import create_profile

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]


def reminder_event(request, *, lead_hours=24, starts_in=timedelta(hours=1), capacity=2, audience="public"):
    start = timezone.now() + starts_in
    event = services.create_event(
        request, title="Erinnerungstermin", starts_at=start, ends_at=start + timedelta(hours=1),
        audience=audience, capacity=capacity, reminder_enabled=True, reminder_hours=lead_hours,
    )
    services.publish_event(request, event.pk)
    return event


def plain_event(request, *, starts_in=timedelta(days=5), capacity=10, audience="public"):
    start = timezone.now() + starts_in
    event = services.create_event(
        request, title="Termin ohne Erinnerung", starts_at=start, ends_at=start + timedelta(hours=1),
        audience=audience, capacity=capacity,
    )
    services.publish_event(request, event.pk)
    return event


def test_reminder_due_and_not_due_and_only_confirmed(local_cms):
    manager, client = account("reminder-due", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = reminder_event(request, lead_hours=24, starts_in=timedelta(hours=1), capacity=1)
    confirmed, confirmed_member, confirmed_client = create_profile("reminder-due-confirmed")
    waiting, waiting_member, waiting_client = create_profile("reminder-due-waiting")
    verify_email(confirmed)
    verify_email(waiting)
    confirmed_reg = services.register_self(request_for(confirmed, confirmed_client), event.pk)
    assert confirmed_reg.state == "confirmed"
    waiting_reg = services.register_self(request_for(waiting, waiting_client), event.pk)
    assert waiting_reg.state == "waiting"
    assert reminders.schedule_due() == 1
    job = OutboxMessage.objects.get(kind="event_reminder")
    payload = outbox.decode(job)
    assert payload["registration_id"] == confirmed_reg.pk
    assert outbox.delivery_allowed(job, payload)
    # Only the confirmed member, never the waitlist, gets a reminder obligation.
    assert EventReminder.objects.count() == 1
    assert EventReminder.objects.get().registration.member == confirmed_member
    assert ManualNotice.objects.filter(registration=confirmed_reg, kind="reminder").exists()
    assert not ManualNotice.objects.filter(registration=waiting_reg, kind="reminder").exists()
    # A second pass is a no-op (dedup).
    assert reminders.schedule_due() == 0
    assert EventReminder.objects.count() == 1


def test_reminder_not_scheduled_before_lead_or_after_start(local_cms):
    manager, client = account("reminder-window", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    # Lead 24h but event is 25h away: not yet due.
    event = reminder_event(request, lead_hours=24, starts_in=timedelta(hours=25))
    user, member, member_client = create_profile("reminder-window-member")
    verify_email(user)
    services.register_self(request_for(user, member_client), event.pk)
    assert reminders.schedule_due() == 0
    assert not EventReminder.objects.exists()
    # Event already started: no reminder either.
    Event.objects.filter(pk=event.pk).update(
        starts_at=timezone.now() - timedelta(hours=1),
        ends_at=timezone.now() + timedelta(hours=1),
    )
    assert reminders.schedule_due() == 0
    assert not EventReminder.objects.exists()


def test_reminder_started_or_cancelled_event_is_not_deliverable(local_cms):
    manager, client = account("reminder-guard", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = reminder_event(request, lead_hours=24, starts_in=timedelta(hours=1))
    user, member, member_client = create_profile("reminder-guard-member")
    verify_email(user)
    services.register_self(request_for(user, member_client), event.pk)
    assert reminders.schedule_due() == 1
    job = OutboxMessage.objects.get(kind="event_reminder")
    payload = outbox.decode(job)
    assert outbox.delivery_allowed(job, payload)
    # A started event cancels the pending reminder at send time.
    Event.objects.filter(pk=event.pk).update(
        starts_at=timezone.now() - timedelta(minutes=1),
        ends_at=timezone.now() + timedelta(hours=1),
    )
    assert not outbox.delivery_allowed(job, payload)
    assert outbox.process(outbox.claim()) == "cancelled"
    job.refresh_from_db()
    assert job.error_code == "event_unavailable"
    # A cancelled event is equally undeliverable.
    event.refresh_from_db()
    assert reminders.schedule_due() == 0


def test_reminder_requires_current_notification_grant(local_cms):
    from accounts.models import DirectPermissionGrant

    manager, client = account("reminder-grant", PermissionCode.EVENTS_MANAGE, PermissionCode.EVENTS_READ_MEMBER)
    request = request_for(manager, client)
    event = reminder_event(request, audience="member")
    user, member, member_client = create_profile("reminder-grant-member")
    verify_email(user)
    grant = DirectPermissionGrant.objects.create(
        user=user, permission=PermissionCode.EVENTS_READ_MEMBER,
        scope_resource="events", scope_id=str(event.pk),
    )
    services.register_self(request_for(user, member_client), event.pk)
    assert reminders.schedule_due() == 1
    job = OutboxMessage.objects.get(kind="event_reminder")
    payload = outbox.decode(job)
    assert outbox.delivery_allowed(job, payload)
    # A revoked grant invalidates the queued reminder before delivery.
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    assert not outbox.delivery_allowed(job, payload)


def test_reminder_manual_fallback_without_safe_recipient(local_cms):
    manager, client = account("reminder-manual", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = reminder_event(request, lead_hours=24, starts_in=timedelta(hours=1))
    user, member, member_client = create_profile("reminder-manual-member")
    # No verified email: the reminder becomes a visible manual task.
    services.register_self(request_for(user, member_client), event.pk)
    assert reminders.schedule_due() == 1
    assert not OutboxMessage.objects.filter(kind="event_reminder").exists()
    notice = ManualNotice.objects.get(registration__member=member, kind="reminder")
    assert notice.state == "pending" and notice.mail_event is None
    assert member.display_name.encode() in client.get(reverse("events:manual_notices")).content


def test_reminder_revision_change_invalidates_and_reschedules(local_cms):
    manager, client = account("reminder-revision", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = reminder_event(request, lead_hours=24, starts_in=timedelta(hours=1))
    user, member, member_client = create_profile("reminder-revision-member")
    verify_email(user)
    services.register_self(request_for(user, member_client), event.pk)
    assert reminders.schedule_due() == 1
    job = OutboxMessage.objects.get(kind="event_reminder")
    payload = outbox.decode(job)
    assert outbox.delivery_allowed(job, payload)
    # A time/series change bumps the revision and invalidates the stale reminder.
    event.revision += 1
    event.save(update_fields=["revision"])
    assert not outbox.delivery_allowed(job, payload)
    # The new revision schedules a fresh reminder; nothing is duplicated.
    assert reminders.schedule_due() == 1
    assert EventReminder.objects.count() == 2
    assert OutboxMessage.objects.filter(kind="event_reminder").count() == 2


def test_series_change_supersedes_pending_reminder_notice(local_cms):
    actor, client = account("reminder-series", PermissionCode.EVENTS_MANAGE)
    request = request_for(actor, client)
    start = timezone.now() + timedelta(hours=6)
    event = services.create_event(
        request, title="Vorher", starts_at=start, ends_at=start + timedelta(hours=1),
        audience="public", capacity=2, reminder_enabled=True, reminder_hours=24,
    )
    services.publish_event(request, event.pk)
    event.series = EventSeries.objects.create(created_by=actor)
    event.series_position = 1
    event.save(update_fields=["series", "series_position"])
    user, member, member_client = create_profile("reminder-series-member")
    registration = Registration.objects.create(event=event, member=member, state="confirmed")
    ManualNotice.objects.create(event=event, registration=registration, kind="reminder")
    series.change_title(request, event.pk, scope="single", title="Nachher")
    assert ManualNotice.objects.get(event=event, kind="reminder").state == "superseded"


def test_manual_confirmation_and_removal_notify_member(local_cms):
    manager, client = account("confirm-removed", PermissionCode.EVENTS_MANAGE, PermissionCode.MEMBERS_READ)
    request = request_for(manager, client)
    event = plain_event(request, capacity=10)
    user, member, member_client = create_profile("confirm-removed-member")
    verify_email(user)
    registration = services.confirm_member(request, event.pk, member.pk)
    assert registration.state == "confirmed"
    confirm_job = OutboxMessage.objects.get(kind="event_confirm")
    assert outbox.delivery_allowed(confirm_job, outbox.decode(confirm_job))
    services.cancel_member(request, event.pk, member.pk)
    removed_job = OutboxMessage.objects.get(kind="event_removed")
    assert outbox.delivery_allowed(removed_job, outbox.decode(removed_job))
    assert Registration.objects.get(event=event, member=member).state == "cancelled"


def test_manual_confirmation_without_safe_recipient_is_manual_task(local_cms):
    manager, client = account("confirm-manual", PermissionCode.EVENTS_MANAGE, PermissionCode.MEMBERS_READ)
    request = request_for(manager, client)
    event = plain_event(request, capacity=10)
    user, member, member_client = create_profile("confirm-manual-member")
    services.confirm_member(request, event.pk, member.pk)
    assert not OutboxMessage.objects.filter(kind="event_confirm").exists()
    assert ManualNotice.objects.filter(registration__member=member, kind="confirmation", state="pending").exists()
    assert EventAudit.objects.filter(event=event, action="manual_confirmation").exists()


def test_guest_without_email_creates_manual_task(local_cms):
    manager, client = account("guest-manual", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = plain_event(request, capacity=10)
    guest = services.confirm_guest(request, event.pk, uuid4(), "Gast Ohne Mail")
    assert guest.email is None
    assert not OutboxMessage.objects.filter(kind="event_guest").exists()
    assert ManualNotice.objects.filter(guest=guest, kind="guest", state="pending").exists()


def test_guest_with_synthetic_email_gets_electronic_notice(local_cms):
    manager, client = account("guest-mail", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = plain_event(request, capacity=10)
    guest = services.confirm_guest(request, event.pk, uuid4(), "Gast Mit Mail", email="gast@example.invalid")
    assert guest.email == "gast@example.invalid"
    job = OutboxMessage.objects.get(kind="event_guest")
    assert outbox.decode(job)["recipients"] == ["gast@example.invalid"]
    assert outbox.delivery_allowed(job, outbox.decode(job))
    assert ManualNotice.objects.filter(guest=guest, kind="guest", mail_event=job.pk).exists()


def test_guest_non_synthetic_email_falls_back_to_manual(local_cms):
    manager, client = account("guest-external", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = plain_event(request, capacity=10)
    guest = services.confirm_guest(request, event.pk, uuid4(), "Gast Extern", email="gast@example.org")
    assert guest.email == "gast@example.org"
    assert not OutboxMessage.objects.filter(kind="event_guest").exists()
    assert ManualNotice.objects.filter(guest=guest, kind="guest", state="pending").exists()


def test_guest_removal_notifies_with_email_or_manual(local_cms):
    manager, client = account("guest-removal", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = plain_event(request, capacity=10)
    guest = services.confirm_guest(request, event.pk, uuid4(), "Gast Entfernen", email="gast2@example.invalid")
    services.cancel_guest(request, event.pk, guest.pk)
    guest.refresh_from_db()
    assert guest.state == "cancelled"
    job = OutboxMessage.objects.get(kind="event_guest_removed")
    assert outbox.delivery_allowed(job, outbox.decode(job))
    assert ManualNotice.objects.filter(guest=guest, kind="guest_removal", mail_event=job.pk).exists()


def test_guest_email_is_not_publicly_exposed(local_cms):
    manager, client = account("guest-privacy", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = plain_event(request, capacity=10)
    guest = services.confirm_guest(request, event.pk, uuid4(), "Vertraulicher Gast", email="geheim@example.invalid")
    browser = Client()
    public = browser.get(reverse("public_event_detail", args=[event.pk]))
    assert guest.email.encode() not in public.content
    assert guest.name.encode() not in public.content
    projection = selectors.participant_projection(request, event.pk)
    assert "geheim@example.invalid" not in projection["confirmed_guests"]


def test_set_reminder_scope_mfa_and_csrf(local_cms):
    manager, client = account("reminder-ui", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = plain_event(request, capacity=10)
    path = reverse("events:detail", args=[event.pk])
    # CSRF enforcement blocks the reminder write.
    strict = Client(enforce_csrf_checks=True)
    strict.force_login(manager)
    assert strict.post(path, {"action": "reminder", "reminder_enabled": "on",
                              "reminder_hours": "24"}).status_code == 403
    # MFA-verified manager may configure the reminder.
    response = client.post(path, {"action": "reminder", "reminder_enabled": "on", "reminder_hours": "24"})
    assert response.status_code == 302
    event.refresh_from_db()
    assert event.reminder_enabled and event.reminder_hours == 24
    # An unverified session is denied.
    unverified = request_for(manager, client)
    unverified.session.pop("club_mfa_verified")
    with pytest.raises(PermissionDenied):
        services.set_reminder(unverified, event.pk, enabled=True, hours=48)
    # Invalid lead time is rejected.
    with pytest.raises(ValidationError):
        services.set_reminder(request, event.pk, enabled=True, hours=200)


def test_reminder_invalid_configuration_rejected(local_cms):
    manager, client = account("reminder-invalid", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    start = timezone.now() + timedelta(days=5)
    with pytest.raises(ValidationError):
        services.create_event(
            request, title="Ungültig", starts_at=start, ends_at=start + timedelta(hours=1),
            audience="public", capacity=2, reminder_enabled=True, reminder_hours=None,
        )
    with pytest.raises(ValidationError):
        services.create_event(
            request, title="Ungültig", starts_at=start, ends_at=start + timedelta(hours=1),
            audience="public", capacity=2, reminder_enabled=True, reminder_hours=0,
        )


def test_manual_notices_query_growth_with_new_kinds(local_cms):
    manager, client = account("reminder-queries", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = plain_event(request, capacity=50)
    services.confirm_guest(request, event.pk, uuid4(), "Gast Abfrage")
    with CaptureQueriesContext(connection) as small:
        assert client.get(reverse("events:manual_notices")).status_code == 200
    ManualNotice.objects.bulk_create([
        ManualNotice(event=event, guest=GuestRegistration.objects.create(
            event=event, name=f"Gast {i:02d}", state="confirmed",
        ), kind="guest") for i in range(25)
    ])
    with CaptureQueriesContext(connection) as large:
        assert client.get(reverse("events:manual_notices")).status_code == 200
    assert len(large) <= len(small) + 12
    assert len(large) <= 90


def test_reminder_hours_change_reschedules_without_stale_dedup(local_cms):
    manager, client = account("reminder-hours", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = reminder_event(request, lead_hours=48, starts_in=timedelta(hours=1))
    user, member, member_client = create_profile("reminder-hours-member")
    verify_email(user)
    services.register_self(request_for(user, member_client), event.pk)
    assert reminders.schedule_due() == 1
    old_job = OutboxMessage.objects.get(kind="event_reminder")
    assert outbox.decode(old_job)["reminder_hours"] == 48
    assert EventReminder.objects.get().reminder_version == 0
    # Changing the lead time bumps the reminder signature and schedules a fresh reminder.
    services.set_reminder(request, event.pk, enabled=True, hours=24)
    event.refresh_from_db()
    assert event.reminder_version == 1
    assert not outbox.delivery_allowed(old_job, outbox.decode(old_job))
    assert reminders.schedule_due() == 1
    assert EventReminder.objects.count() == 2
    assert EventReminder.objects.get(reminder_version=1).due_at == event.starts_at - timedelta(hours=24)
    jobs = list(OutboxMessage.objects.filter(kind="event_reminder"))
    assert len(jobs) == 2
    fresh = next(job for job in jobs if outbox.decode(job)["reminder_version"] == 1)
    assert outbox.decode(fresh)["reminder_hours"] == 24
    assert outbox.delivery_allowed(fresh, outbox.decode(fresh))
    # The stale job never delivers: processing it cancels the obligation.
    OutboxMessage.objects.filter(pk=fresh.pk).delete()
    assert outbox.process(outbox.claim()) == "cancelled"
    old_job.refresh_from_db()
    assert old_job.error_code == "event_unavailable"


def test_reminder_hours_toggle_no_duplicate_or_loss(local_cms):
    manager, client = account("reminder-toggle", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = reminder_event(request, lead_hours=48, starts_in=timedelta(hours=1))
    user, member, member_client = create_profile("reminder-toggle-member")
    verify_email(user)
    services.register_self(request_for(user, member_client), event.pk)
    assert reminders.schedule_due() == 1  # version 0 (48h)
    services.set_reminder(request, event.pk, enabled=True, hours=24)  # version 1
    assert reminders.schedule_due() == 1  # version 1 (24h)
    services.set_reminder(request, event.pk, enabled=True, hours=48)  # version 2
    assert reminders.schedule_due() == 1  # version 2 (48h)
    # Exactly one reminder obligation per version; none duplicated, none lost.
    assert EventReminder.objects.count() == 3
    assert sorted(EventReminder.objects.values_list("reminder_version", flat=True)) == [0, 1, 2]
    assert OutboxMessage.objects.filter(kind="event_reminder").count() == 3
    # Only the current version (2) remains deliverable; older ones are stale.
    for job in OutboxMessage.objects.filter(kind="event_reminder"):
        payload = outbox.decode(job)
        assert outbox.delivery_allowed(job, payload) == (payload["reminder_version"] == 2)
    assert reminders.schedule_due() == 0
    assert EventReminder.objects.count() == 3


def test_reminder_dedup_survives_repeat_worker_pass(local_cms):
    manager, client = account("reminder-dedup", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = reminder_event(request, lead_hours=24, starts_in=timedelta(hours=1))
    user, member, member_client = create_profile("reminder-dedup-member")
    verify_email(user)
    services.register_self(request_for(user, member_client), event.pk)
    assert reminders.schedule_due() == 1
    assert reminders.schedule_due() == 0
    assert reminders.schedule_due() == 0
    assert EventReminder.objects.count() == 1
    assert OutboxMessage.objects.filter(kind="event_reminder").count() == 1
