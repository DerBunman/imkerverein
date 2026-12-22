"""PostgreSQL integration tests for notification preferences (#46)."""
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from http import HTTPStatus
from threading import Event
from unittest.mock import patch

import pytest
from django.core.exceptions import ValidationError
from django.db import close_old_connections, connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts import mfa
from accounts.models import MFADevice
from accounts.permissions import PermissionCode
from events import manual_delivery
from events import reminders as event_reminders
from events import services as event_services
from events.models import ManualNotice
from members import colony_reminders
from members.models import Member, MembershipType
from notifications import outbox, preferences
from notifications.models import NotificationPreference, NotificationPreferenceEvent, OutboxMessage

from .helpers import account
from .test_event_services import request_for, verify_email
from .test_own_profile import create_profile

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]

PREFERENCE_REVISION_TWO = 2
TWO_EVENTS = 2
PREFERENCES_QUERY_BUDGET = 60
PREFERENCE_HISTORY_LIMIT = 10

PREFERENCES_PATH = reverse("accounts:notifications")


def enable_preference(user, **values):
    preference, _ = NotificationPreference.objects.get_or_create(user=user)
    for field, value in values.items():
        setattr(preference, field, value)
    preference.revision += 1
    preference.save()
    return preference


def reminder_event(manager, client, *, starts_in=timedelta(hours=1)):
    request = request_for(manager, client)
    start = timezone.now() + starts_in
    event = event_services.create_event(
        request, title="Präferenztermin", starts_at=start, ends_at=start + timedelta(hours=1),
        audience="public", capacity=5, reminder_enabled=True, reminder_hours=24,
    )
    event_services.publish_event(request, event.pk)
    return event


def test_preferences_defaults_navigation_and_initial_render(local_cms):
    user, member, client = create_profile("notification-prefs")
    other, other_member, _ = create_profile("notification-prefs-other")
    # Default: no rows, optional categories active unless explicitly opted out.
    assert preferences.current(user) == {
        "revision": 0, "events": True, "news": True,
    }
    home = client.get(reverse("accounts:home"))
    assert home.status_code == HTTPStatus.OK
    html = home.content.decode()
    assert PREFERENCES_PATH.encode() in home.content
    assert html.count(f'href="{PREFERENCES_PATH}"') == 1
    assert "Benachrichtigungen" in html

    anonymous = Client()
    assert anonymous.get(PREFERENCES_PATH).status_code == HTTPStatus.FOUND
    assert anonymous.post(PREFERENCES_PATH, {"expected": 0, "events_enabled": "on"}).status_code == HTTPStatus.FOUND
    assert not NotificationPreference.objects.exists()

    page = client.get(PREFERENCES_PATH)
    assert page.status_code == HTTPStatus.OK
    assert "no-store" in page["Cache-Control"]
    content = page.content.decode()
    assert "Pflichtmitteilungen" in content and "Optionale Mitteilungen" in content
    for label in ("Termine", "News"):
        assert label in content
    # The obsolete #46 Rundschreiben opt-in category was removed in #48;
    # circulars remain listed as mandatory club notices.
    assert "circulars_enabled" not in content
    assert "Optionale Rundschreiben" not in content
    assert "Rundschreiben des Vereins" in content
    ids = re.findall(r'\bid="([^"]+)"', content)
    assert len(ids) == len(set(ids))
    assert "Ein öffentlicher Abmeldelink ohne Anmeldung existiert nicht" in content
    assert "standardmäßig eingeschaltet" in content
    form = page.context["form"]
    assert [form[name].value() for name in ("events_enabled", "news_enabled")] == [
        True, True,
    ]
    del member, other_member


def test_preferences_update_audit_stale_csrf_and_mfa(local_cms):
    user, member, client = create_profile("notification-prefs-update")
    other, other_member, _ = create_profile("notification-prefs-update-other")
    strict = Client(enforce_csrf_checks=True)
    strict.force_login(user)
    assert strict.post(PREFERENCES_PATH, {"expected": 0, "events_enabled": "on"}).status_code == HTTPStatus.FORBIDDEN
    assert not NotificationPreference.objects.exists()

    response = client.post(PREFERENCES_PATH, {
        "expected": 0, "news_enabled": "on", "user": other.pk,
    })
    assert response.status_code == HTTPStatus.FOUND
    preference = NotificationPreference.objects.get(user=user)
    assert (preference.events_enabled, preference.news_enabled) == (False, True)
    assert preference.revision == 1
    event = NotificationPreferenceEvent.objects.get(user=user)
    assert event.actor == user
    assert event.changed_fields == ["events"]
    assert event.before["events"] is True and event.after["events"] is False
    assert not NotificationPreference.objects.filter(user=other).exists()
    assert "Termine: An → Aus" in client.get(PREFERENCES_PATH).content.decode()

    stale = client.post(PREFERENCES_PATH, {
        "expected": 0, "events_enabled": "on", "news_enabled": "on",
    })
    assert stale.status_code == HTTPStatus.BAD_REQUEST
    preference.refresh_from_db()
    assert preference.events_enabled is False and preference.news_enabled is True
    assert NotificationPreferenceEvent.objects.filter(user=user).count() == 1

    response = client.post(PREFERENCES_PATH, {
        "expected": 1, "events_enabled": "on", "news_enabled": "",
    })
    assert response.status_code == HTTPStatus.FOUND
    preference.refresh_from_db()
    assert preference.revision == PREFERENCE_REVISION_TWO
    assert (preference.events_enabled, preference.news_enabled) == (True, False)
    events = list(NotificationPreferenceEvent.objects.filter(user=user).order_by("pk"))
    assert events[0].changed_fields == ["events"]
    assert events[1].changed_fields == ["events", "news"]
    # No duplicate event/revision when nothing changes.
    assert client.post(PREFERENCES_PATH, {
        "expected": 2, "events_enabled": "on",
    }).status_code == HTTPStatus.FOUND
    assert NotificationPreference.objects.get(user=user).revision == PREFERENCE_REVISION_TWO
    assert NotificationPreferenceEvent.objects.filter(user=user).count() == TWO_EVENTS

    # Voluntary MFA must be verified for own preference changes.
    MFADevice.objects.create(user=user, encrypted_seed=mfa.encrypt_seed(user, "JBSWY3DPEHPK3PXP"))
    session = client.session
    session.pop(mfa.MARKER, None)
    session.save()
    assert client.get(PREFERENCES_PATH).status_code == HTTPStatus.FOUND
    assert NotificationPreference.objects.get(user=user).revision == PREFERENCE_REVISION_TWO
    del member, other_member


def test_mandatory_mail_ignores_preferences_and_optional_helpers(local_cms):
    manager, client = account(
        "prefs-event-manager", PermissionCode.EVENTS_MANAGE, PermissionCode.MEMBERS_READ,
    )
    event = reminder_event(manager, client)
    user, member, member_client = create_profile("prefs-mandatory")
    verify_email(user)
    registration = event_services.register_self(request_for(user, member_client), event.pk)
    # Registering itself does not send a notice; a manual confirmation does.
    event_services.cancel_member(request_for(manager, client), event.pk, member.pk)
    event_services.confirm_member(request_for(manager, client), event.pk, member.pk)
    job = OutboxMessage.objects.get(kind="event_confirm")
    payload = outbox.decode(job)
    assert payload["recipients"] == [member.contact_email.strip().lower()]
    assert outbox.delivery_allowed(job, payload)
    # Default-active optional categories; transactional confirmations remain mandatory.
    assert preferences.current(user) == {"revision": 0, "events": True, "news": True}
    assert preferences.optional_kind_allowed("event_confirm", member) is True
    assert preferences.optional_kind_allowed("colony_reminder", member) is True
    assert preferences.optional_kind_allowed("loan_overdue", member) is True
    assert preferences.optional_kind_allowed("fee_reminder", member) is True
    assert preferences.optional_kind_allowed("event_reminder", member) is True
    assert preferences.optional_delivery_allowed(member, "events") is True
    assert preferences.optional_delivery_allowed(member, "news") is True
    # Removed #46 category: circulars are mandatory notices (#48), never optional.
    assert preferences.optional_delivery_allowed(member, "circulars") is False

    # An explicit opt-out is stored and blocks optional delivery until re-enabled.
    preferences.save(
        request_for(user, member_client), expected=0,
        events_enabled=False, news_enabled=False,
    )
    assert preferences.current(user)["events"] is False
    assert preferences.optional_kind_allowed("event_reminder", member) is False
    assert not preferences.optional_delivery_allowed(member, "events")
    assert not preferences.optional_delivery_allowed(member, "news")
    enable_preference(user, events_enabled=True, news_enabled=True)
    assert preferences.optional_delivery_allowed(member, "events") is True
    assert preferences.optional_delivery_allowed(member, "news") is True
    assert preferences.optional_kind_allowed("event_reminder", member) is True

    # Unverified, shared, or inactive addresses never receive optional mail.
    unverified, unverified_member, _ = create_profile("prefs-unverified")
    enable_preference(unverified, events_enabled=True, news_enabled=True)
    assert preferences.optional_delivery_allowed(unverified_member, "news") is False
    assert colony_reminders.recipient_allowed(unverified_member) is False

    shared_user, shared_member, _ = create_profile("prefs-shared")
    verify_email(shared_user)
    duplicate = Member.objects.create(
        member_number="IV-prefs-shared-2", given_names="Demo", family_name="Doppelt",
        contact_email=shared_member.contact_email,
    )
    enable_preference(shared_user, news_enabled=True)
    assert preferences.optional_delivery_allowed(shared_member, "news") is False
    assert preferences.optional_delivery_allowed(duplicate, "news") is False

    inactive_user, inactive_member, _ = create_profile("prefs-inactive")
    verify_email(inactive_user)
    enable_preference(inactive_user, news_enabled=True)
    inactive_member.user = inactive_user
    from members.models import MembershipStatusPeriod

    MembershipStatusPeriod.objects.filter(member=inactive_member, status="active").update(status="ended")
    assert preferences.optional_delivery_allowed(inactive_member, "news") is False
    del registration, member_client, member


def test_optional_event_reminder_default_active_opt_out_revocation_and_manual_fallback(
    local_cms, mailoutbox,
):
    manager, client = account("prefs-reminder-manager", PermissionCode.EVENTS_MANAGE)
    event = reminder_event(manager, client)
    user, member, member_client = create_profile("prefs-reminder-member")
    verify_email(user)
    event_services.register_self(request_for(user, member_client), event.pk)
    assert event_reminders.schedule_due() == 1
    job = OutboxMessage.objects.get(kind="event_reminder")
    payload = outbox.decode(job)
    assert outbox.delivery_allowed(job, payload)
    manual = ManualNotice.objects.get(event=event, kind="reminder")
    assert manual.state == "pending" and manual.mail_event == job.pk
    # Revoking via the service terminates the waiting job and manual notice
    # immediately; no later worker run or re-opt-in may revive or replace it.
    preferences.save(
        request_for(user, member_client), expected=0,
        events_enabled=False, news_enabled=False,
    )
    job.refresh_from_db()
    manual.refresh_from_db()
    assert job.state == "cancelled" and job.error_code == "event_unavailable"
    assert job.encrypted_payload == ""
    assert manual.state == "superseded"
    assert not outbox.delivery_allowed(job, payload)
    assert not ManualNotice.objects.filter(
        event=event, kind="reminder", state="pending",
    ).exists()
    manager_request = request_for(manager, client)
    assert not manual_delivery.visible(manager_request).filter(pk=manual.pk).exists()
    assert outbox.run_batch() == {}
    # Re-opt-in does not revive the cancelled job or create a duplicate one.
    preference = NotificationPreference.objects.get(user=user)
    preferences.save(
        request_for(user, member_client), expected=preference.revision,
        events_enabled=True, news_enabled=False,
    )
    assert event_reminders.schedule_due() == 0
    job.refresh_from_db()
    assert job.state == "cancelled"
    assert not mailoutbox
    # Manual completion of a reminder is denied while the category is off,
    # even if a stale pending row exists.
    current_preference = NotificationPreference.objects.get(user=user)
    preferences.save(
        request_for(user, member_client), expected=current_preference.revision,
        events_enabled=False, news_enabled=False,
    )
    stale = ManualNotice.objects.create(
        event=event, registration=manual.registration, kind="reminder",
    )
    with pytest.raises(ValidationError, match="nicht mehr aktiv"):
        event_services.record_manual_notice(
            manager_request, stale.pk, method="phone", note="Synthetisch",
            occurred_on=timezone.localdate(),
        )
    stale.refresh_from_db()
    assert stale.state == "pending"
    # Opt-in on an unverified address keeps one manual task instead of mail.
    other_event = reminder_event(manager, client, starts_in=timedelta(hours=2))
    manual_user, _, manual_client = create_profile("prefs-reminder-manual")
    enable_preference(manual_user, events_enabled=True)
    event_services.register_self(request_for(manual_user, manual_client), other_event.pk)
    assert event_reminders.schedule_due() == 1
    assert not OutboxMessage.objects.filter(
        kind="event_reminder", state__in=("pending", "sending", "sent"),
    ).exists()
    notice = ManualNotice.objects.get(event=other_event, kind="reminder")
    assert notice.mail_event is None and notice.state == "pending"
    del member


def test_revocation_cancels_claimed_not_yet_sent_job_after_reopt_in(local_cms, mailoutbox):
    manager, client = account("prefs-claimed-manager", PermissionCode.EVENTS_MANAGE)
    event = reminder_event(manager, client)
    user, member, member_client = create_profile("prefs-claimed-member")
    verify_email(user)
    event_services.register_self(request_for(user, member_client), event.pk)
    enable_preference(user, events_enabled=True)
    assert event_reminders.schedule_due() == 1
    claimed = outbox.claim()
    assert claimed.state == "sending" and claimed.encrypted_payload
    preference = NotificationPreference.objects.get(user=user)
    preferences.save(
        request_for(user, member_client), expected=preference.revision,
        events_enabled=False, news_enabled=False,
    )
    claimed.refresh_from_db()
    assert claimed.state == "sending" and claimed.encrypted_payload
    assert claimed.error_code == outbox.PREFERENCE_REVOKED
    preference.refresh_from_db()
    preferences.save(
        request_for(user, member_client), expected=preference.revision,
        events_enabled=True, news_enabled=False,
    )
    assert outbox.process(claimed) == "cancelled"
    claimed.refresh_from_db()
    assert claimed.state == "cancelled" and claimed.encrypted_payload == ""
    assert claimed.error_code == outbox.PREFERENCE_REVOKED
    assert not mailoutbox
    assert outbox.run_batch() == {}
    assert not OutboxMessage.objects.filter(
        kind="event_reminder", state__in=("pending", "sending", "sent"),
    ).exists()
    del member


def test_revocation_cancels_dead_connect_job_and_blocks_retry_after_reopt_in(local_cms, mailoutbox):
    manager, client = account("prefs-dead-manager", PermissionCode.EVENTS_MANAGE)
    event = reminder_event(manager, client)
    user, member, member_client = create_profile("prefs-dead-member")
    verify_email(user)
    event_services.register_self(request_for(user, member_client), event.pk)
    enable_preference(user, events_enabled=True)
    assert event_reminders.schedule_due() == 1
    job = OutboxMessage.objects.get(kind="event_reminder")
    OutboxMessage.objects.filter(pk=job.pk).update(
        state="dead", error_code="connect", attempts=4,
        lease_until=None, lease_token=None,
    )
    job.refresh_from_db()
    assert job.encrypted_payload
    preference = NotificationPreference.objects.get(user=user)
    preferences.save(
        request_for(user, member_client), expected=preference.revision,
        events_enabled=False, news_enabled=False,
    )
    job.refresh_from_db()
    assert job.state == "cancelled" and job.encrypted_payload == ""
    preference.refresh_from_db()
    preferences.save(
        request_for(user, member_client), expected=preference.revision,
        events_enabled=True, news_enabled=False,
    )
    with pytest.raises(ValidationError):
        outbox.retry_dead(job.pk)
    assert outbox.run_batch() == {}
    job.refresh_from_db()
    assert job.state == "cancelled"
    assert not mailoutbox
    del member


def test_revocation_preserves_uncertain_delivery_as_ambiguous(local_cms, mailoutbox):
    manager, client = account("prefs-uncertain-manager", PermissionCode.EVENTS_MANAGE)
    event = reminder_event(manager, client)
    user, member, member_client = create_profile("prefs-uncertain-member")
    verify_email(user)
    event_services.register_self(request_for(user, member_client), event.pk)
    enable_preference(user, events_enabled=True)
    assert event_reminders.schedule_due() == 1
    job = OutboxMessage.objects.get(kind="event_reminder")
    OutboxMessage.objects.filter(pk=job.pk).update(
        state="uncertain", error_code="send_unknown", encrypted_payload="",
        lease_until=None, lease_token=None,
    )
    preference = NotificationPreference.objects.get(user=user)
    preferences.save(
        request_for(user, member_client), expected=preference.revision,
        events_enabled=False, news_enabled=False,
    )
    job.refresh_from_db()
    assert job.state == "uncertain" and job.error_code == "send_unknown"
    preference.refresh_from_db()
    preferences.save(
        request_for(user, member_client), expected=preference.revision,
        events_enabled=True, news_enabled=False,
    )
    with pytest.raises(ValidationError):
        outbox.retry_dead(job.pk)
    assert outbox.run_batch() == {}
    job.refresh_from_db()
    assert job.state == "uncertain"
    assert not mailoutbox
    del member


def test_revocation_marks_expired_sending_lease_uncertain_without_sending(local_cms, mailoutbox):
    manager, client = account("prefs-expired-manager", PermissionCode.EVENTS_MANAGE)
    event = reminder_event(manager, client)
    user, member, member_client = create_profile("prefs-expired-member")
    verify_email(user)
    event_services.register_self(request_for(user, member_client), event.pk)
    enable_preference(user, events_enabled=True)
    assert event_reminders.schedule_due() == 1
    claimed = outbox.claim()
    assert claimed.state == "sending" and claimed.encrypted_payload
    OutboxMessage.objects.filter(pk=claimed.pk).update(
        lease_until=timezone.now() - timedelta(seconds=5),
    )
    manual = ManualNotice.objects.get(event=event, kind="reminder")
    preference = NotificationPreference.objects.get(user=user)
    preferences.save(
        request_for(user, member_client), expected=preference.revision,
        events_enabled=False, news_enabled=False,
    )
    claimed.refresh_from_db()
    assert claimed.state == "uncertain"
    assert claimed.error_code == "lease_expired"
    assert claimed.lease_token is None and claimed.lease_until is None
    assert claimed.encrypted_payload == ""
    manual.refresh_from_db()
    assert manual.state == "superseded"
    preference.refresh_from_db()
    preferences.save(
        request_for(user, member_client), expected=preference.revision,
        events_enabled=True, news_enabled=False,
    )
    assert outbox.process(claimed) == "uncertain"
    with pytest.raises(ValidationError):
        outbox.retry_dead(claimed.pk)
    assert outbox.run_batch() == {}
    claimed.refresh_from_db()
    assert claimed.state == "uncertain" and claimed.error_code == "lease_expired"
    assert not mailoutbox
    del member


@pytest.mark.django_db(transaction=True)
def test_revocation_survives_connect_failure_after_reopt_in(local_cms, mailoutbox):
    MembershipType.objects.get_or_create(key="ORDINARY", defaults={"name": "Ordentlich"})
    manager, client = account("prefs-open-manager", PermissionCode.EVENTS_MANAGE)
    event = reminder_event(manager, client)
    user, member, member_client = create_profile("prefs-open-member")
    verify_email(user)
    event_services.register_self(request_for(user, member_client), event.pk)
    enable_preference(user, events_enabled=True)
    assert event_reminders.schedule_due() == 1
    claimed = outbox.claim()
    assert claimed.state == "sending" and claimed.encrypted_payload
    manual = ManualNotice.objects.get(event=event, kind="reminder")
    opened = Event()
    proceed = Event()

    class FailingBackend:
        def open(self):
            opened.set()
            assert proceed.wait(10)
            raise OSError("synthetic connect failure")

        def send_messages(self, messages):
            raise AssertionError("revoked job must not reach SMTP submission")

        def close(self):
            pass

    def worker():
        close_old_connections()
        try:
            return outbox.process(claimed)
        finally:
            close_old_connections()

    with (
        patch("notifications.outbox.get_connection", return_value=FailingBackend()),
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        future = pool.submit(worker)
        try:
            assert opened.wait(10)
            preference = NotificationPreference.objects.get(user=user)
            preferences.save(
                request_for(user, member_client), expected=preference.revision,
                events_enabled=False, news_enabled=False,
            )
            current = OutboxMessage.objects.get(pk=claimed.pk)
            assert current.state == "sending" and current.encrypted_payload
            assert current.error_code == outbox.PREFERENCE_REVOKED
        finally:
            proceed.set()
        assert future.result(timeout=10) == "cancelled"
    claimed.refresh_from_db()
    assert claimed.state == "cancelled"
    assert claimed.error_code == outbox.PREFERENCE_REVOKED
    assert claimed.encrypted_payload == ""
    manual.refresh_from_db()
    assert manual.state == "superseded"
    preference.refresh_from_db()
    preferences.save(
        request_for(user, member_client), expected=preference.revision,
        events_enabled=True, news_enabled=False,
    )
    assert outbox.run_batch() == {}
    claimed.refresh_from_db()
    assert claimed.state == "cancelled" and claimed.error_code == outbox.PREFERENCE_REVOKED
    assert claimed.encrypted_payload == ""
    assert not mailoutbox
    del member


def test_worker_recheck_supersedes_manual_reminder_after_direct_opt_out(local_cms):
    manager, client = account("prefs-worker-manager", PermissionCode.EVENTS_MANAGE)
    event = reminder_event(manager, client)
    user, member, member_client = create_profile("prefs-worker-member")
    verify_email(user)
    event_services.register_self(request_for(user, member_client), event.pk)
    enable_preference(user, events_enabled=True)
    assert event_reminders.schedule_due() == 1
    job = OutboxMessage.objects.get(kind="event_reminder")
    manual = ManualNotice.objects.get(event=event, kind="reminder")
    preference = NotificationPreference.objects.get(user=user)
    preference.events_enabled = False
    preference.revision += 1
    preference.save()
    payload = outbox.decode(job)
    assert not outbox.delivery_allowed(job, payload)
    assert outbox.process(outbox.claim()) == "cancelled"
    job.refresh_from_db()
    manual.refresh_from_db()
    assert job.state == "cancelled" and job.error_code == "event_unavailable"
    assert manual.state == "superseded"
    preference.events_enabled = True
    preference.revision += 1
    preference.save()
    manager_request = request_for(manager, client)
    assert not manual_delivery.visible(manager_request).filter(pk=manual.pk).exists()
    assert event_reminders.schedule_due() == 0
    assert outbox.run_batch() == {}
    del member


def test_manual_event_reminder_hidden_and_not_completable_after_membership_end(local_cms):
    manager, client = account("prefs-ended-manager", PermissionCode.EVENTS_MANAGE)
    event = reminder_event(manager, client)
    user, member, member_client = create_profile("prefs-ended-member")
    enable_preference(user, events_enabled=True)
    event_services.register_self(request_for(user, member_client), event.pk)
    assert event_reminders.schedule_due() == 1
    notice = ManualNotice.objects.get(event=event, kind="reminder")
    assert notice.state == "pending" and notice.mail_event is None
    from members.models import MembershipStatusPeriod

    MembershipStatusPeriod.objects.filter(member=member, status="active").update(status="ended")
    manager_request = request_for(manager, client)
    assert not manual_delivery.visible(manager_request).filter(pk=notice.pk).exists()
    assert manual_delivery.pending_count(manager_request) == 0
    with pytest.raises(ValidationError, match="nicht mehr aktiv"):
        event_services.record_manual_notice(
            manager_request, notice.pk, method="phone", note="Synthetisch",
            occurred_on=timezone.localdate(),
        )
    notice.refresh_from_db()
    assert notice.state == "pending"


def test_preference_service_rejects_invalid_bool_and_stale_revision(local_cms):
    user, _, client = create_profile("prefs-service")
    request = request_for(user, client)
    with pytest.raises(ValidationError):
        preferences.save(
            request, expected=0, events_enabled=True, news_enabled=1,
        )
    with pytest.raises(ValidationError):
        preferences.save(
            request, expected=99, events_enabled=True, news_enabled=False,
        )
    assert not NotificationPreferenceEvent.objects.exists()


def test_history_filters_removed_circulars_events_without_deleting_audit(local_cms):
    user, member, client = create_profile("notification-prefs-history-legacy")
    real = NotificationPreferenceEvent.objects.create(
        user=user, actor=user, before={"events": False}, after={"events": True},
        changed_fields=["events"],
    )
    legacy = NotificationPreferenceEvent.objects.create(
        user=user, actor=user, before={"circulars": True}, after={"circulars": False},
        changed_fields=["circulars"],
    )
    entries = preferences.history(user, limit=1)
    assert len(entries) == 1
    assert entries[0]["changes"] == [{"label": "Termine", "before": "Aus", "after": "An"}]
    assert NotificationPreferenceEvent.objects.filter(pk=legacy.pk).exists()
    assert NotificationPreferenceEvent.objects.filter(pk=real.pk).exists()
    page = client.get(PREFERENCES_PATH)
    assert page.status_code == HTTPStatus.OK
    assert len(page.context["history"]) == 1
    del member


def test_preferences_page_query_budget_and_history_growth(local_cms):
    user, member, client = create_profile("prefs-query")
    enable_preference(user, events_enabled=True)
    with CaptureQueriesContext(connection) as small:
        response = client.get(PREFERENCES_PATH)
    assert response.status_code == HTTPStatus.OK
    assert len(small) <= PREFERENCES_QUERY_BUDGET, len(small)
    for index in range(15):
        NotificationPreferenceEvent.objects.create(
            user=user, actor=user, before={"events": False},
            after={"events": True, "revision": index + 1}, changed_fields=["events"],
        )
    with CaptureQueriesContext(connection) as large:
        response = client.get(PREFERENCES_PATH)
    assert response.status_code == HTTPStatus.OK
    assert len(large) == len(small), (len(small), len(large))
    assert len(large) <= PREFERENCES_QUERY_BUDGET
    assert len(response.context["history"]) == PREFERENCE_HISTORY_LIMIT
    del member
