import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from uuid import uuid4

import pyotp
import pytest
from django.core import mail as test_mail
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import close_old_connections, connection
from django.test import Client, RequestFactory
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts import mfa
from accounts.logging import RedactResetPath
from accounts.models import DirectPermissionGrant, Invitation, MFADevice
from accounts.permissions import PermissionCode
from events import manual_delivery, selectors, services
from events.models import Event, EventAudit, GuestRegistration, ManualNotice, Registration
from members.models import MembershipType
from notifications import outbox
from notifications.models import OutboxMessage

from .helpers import account
from .test_own_profile import create_profile

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]


def request_for(user, client):
    request = RequestFactory().post("/")
    request.user = user
    request.session = client.session
    return request


def event_for(request, capacity=1, audience="public"):
    start = timezone.now() + timedelta(days=10)
    event = services.create_event(
        request, title="Synthetischer Termin", starts_at=start, ends_at=start + timedelta(hours=1),
        audience=audience, capacity=capacity,
    )
    services.publish_event(request, event.pk)
    return event


def verify_email(user):
    now = timezone.now()
    Invitation.objects.create(
        email=user.email, token_digest=uuid4().hex + uuid4().hex,
        created_at=now - timedelta(minutes=1), expires_at=now + timedelta(days=1),
        accepted_at=now, accepted_user=user,
    )


def test_capacity_waitlist_and_manual_override(local_cms):
    manager, client = account("event-manager", PermissionCode.EVENTS_MANAGE, PermissionCode.MEMBERS_READ)
    request = request_for(manager, client)
    event = event_for(request)
    first, first_member, first_client = create_profile("event-first")
    second, second_member, second_client = create_profile("event-second")
    third, third_member, third_client = create_profile("event-third")
    assert services.register_self(request_for(first, first_client), event.pk).state == "confirmed"
    assert services.register_self(request_for(second, second_client), event.pk).state == "waiting"
    with pytest.raises(ValidationError):
        services.confirm_member(request, event.pk, second_member.pk)
    assert services.confirm_member(request, event.pk, second_member.pk, allow_overbooking=True).state == "confirmed"
    audit = EventAudit.objects.get(event=event, member=second_member, action="manual_confirmation")
    assert audit.actor == manager
    assert audit.details == {
        "state": {"before": "waiting", "after": "confirmed"}, "overbooking": True,
        "waitlist_override": True, "confirmed_before": 1, "capacity": 1,
    }
    assert services.register_self(request_for(third, third_client), event.pk).state == "waiting"
    assert services.register_self(request_for(first, first_client), event.pk).member == first_member
    assert Registration.objects.filter(event=event).count() == 3
    services.set_capacity(request, event.pk, 3)
    assert Registration.objects.get(event=event, member=third_member).state == "confirmed"
    assert ManualNotice.objects.filter(registration__member=third_member, state="pending").exists()


def test_scope_revocation_mfa_and_private_fail_closed(local_cms):
    manager, client = account("event-scope", PermissionCode.EVENTS_MANAGE, PermissionCode.EVENTS_READ_MEMBER, PermissionCode.MEMBERS_READ)
    request = request_for(manager, client)
    event = event_for(request, capacity=2, audience="member")
    other_event = event_for(request, capacity=2)
    user, member, member_client = create_profile("event-private")
    with pytest.raises(PermissionDenied):
        services.register_self(request_for(user, member_client), event.pk)
    grant = DirectPermissionGrant.objects.get(user=manager, permission=PermissionCode.EVENTS_MANAGE)
    grant.scope_resource, grant.scope_id = "events", str(event.pk)
    grant.save(update_fields=["scope_resource", "scope_id"])
    services.set_capacity(request, event.pk, 1)
    with pytest.raises(PermissionDenied):
        services.set_capacity(request, other_event.pk, 1)
    services.confirm_member(request, event.pk, member.pk)
    unverified = request_for(manager, client)
    unverified.session.pop("club_mfa_verified")
    with pytest.raises(PermissionDenied):
        services.set_capacity(unverified, event.pk, 2)
    with pytest.raises(PermissionDenied):
        event_for(request)
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    with pytest.raises(PermissionDenied):
        services.confirm_member(request, event.pk, member.pk, allow_overbooking=True)
    assert Registration.objects.filter(event=event, member=member).exists()
    assert EventAudit.objects.filter(event=event, action="capacity_changed").get().details == {
        "capacity": {"before": 2, "after": 1},
    }


def test_staged_audience_permissions_and_revocation(local_cms):
    manager, client = account(
        "event-audiences", PermissionCode.EVENTS_MANAGE,
        PermissionCode.EVENTS_READ_MEMBER, PermissionCode.EVENTS_READ_BOARD,
    )
    request = request_for(manager, client)
    member_event = event_for(request, audience="member")
    board_event = event_for(request, audience="board")
    user, member, member_client = create_profile("event-audience-member")
    own = request_for(user, member_client)
    with pytest.raises(PermissionDenied):
        services.register_self(own, member_event.pk)
    grant = DirectPermissionGrant.objects.create(
        user=user, permission=PermissionCode.EVENTS_READ_MEMBER,
        scope_resource="events", scope_id=str(member_event.pk),
    )
    assert services.register_self(own, member_event.pk).state == "confirmed"
    assert selectors.participant_projection(own, member_event.pk)["confirmed_members"] == [member.display_name]
    with pytest.raises(PermissionDenied):
        selectors.participant_projection(own, board_event.pk)
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    with pytest.raises(PermissionDenied):
        selectors.participant_projection(own, member_event.pk)
    DirectPermissionGrant.objects.create(user=user, permission=PermissionCode.EVENTS_READ_BOARD)
    # Board access is privileged and requires an MFA-verified session.
    with pytest.raises(PermissionDenied):
        selectors.participant_projection(own, member_event.pk)


def test_calendar_ui_create_publish_and_register(local_cms):
    _, client = account("event-ui-manager", PermissionCode.EVENTS_MANAGE)
    _, member, member_client = create_profile("event-ui-member")
    create = reverse("events:create")
    day = timezone.localdate() + timedelta(days=10)
    response = client.post(create, {
        "title": "Gemeinsamer Testtermin", "date": str(day), "start": "10:00", "end": "12:00",
        "audience": "public", "capacity": "1",
    })
    assert response.status_code == 302
    detail = response.url
    assert member_client.get(detail).status_code == 403
    assert client.post(detail, {"action": "publish"}).status_code == 302
    assert member_client.get(detail).status_code == 200
    assert member_client.post(detail, {"action": "register"}).status_code == 302
    assert Registration.objects.filter(member=member, state="confirmed").exists()
    assert b"Gemeinsamer Testtermin" in member_client.get(reverse("events:calendar")).content


def test_calendar_ui_query_growth_and_scoped_visibility(local_cms):
    _, client = account("event-list-manager", PermissionCode.EVENTS_MANAGE)
    start = timezone.now() + timedelta(days=7)
    Event.objects.create(title="Sichtbar", starts_at=start, ends_at=start + timedelta(hours=1),
                         audience="public", published=True, capacity=3)
    with CaptureQueriesContext(connection) as small:
        assert client.get(reverse("events:calendar")).status_code == 200
    Event.objects.bulk_create([
        Event(title=f"Termin {number}", starts_at=start, ends_at=start + timedelta(hours=1),
              audience="public", published=True, capacity=3) for number in range(25)
    ])
    Event.objects.create(title="Geheim", starts_at=start, ends_at=start + timedelta(hours=1),
                         audience="board", published=True, capacity=3)
    with CaptureQueriesContext(connection) as large:
        result = client.get(reverse("events:calendar"))
    assert result.status_code == 200
    assert b"Geheim" not in result.content
    assert len(large) <= len(small)
    assert len(large) <= 90


def test_public_calendar_is_strictly_public_and_never_lists_people(local_cms):
    manager, client = account("event-public-manager", PermissionCode.EVENTS_MANAGE, PermissionCode.EVENTS_READ_BOARD)
    request = request_for(manager, client)
    public = event_for(request, audience="public")
    private = event_for(request, audience="board")
    public.title = "Öffentlicher Termin"
    public.save(update_fields=["title"])
    private.title = "Vertraulicher Termin"
    private.save(update_fields=["title"])
    guest = services.confirm_guest(request, public.pk, uuid4(), "Vertraulicher Gast")
    browser = Client()
    result = browser.get(reverse("public_events"))
    assert result.status_code == 200 and "Öffentlicher Termin".encode() in result.content
    assert "Vertraulicher Termin".encode() not in result.content and guest.name.encode() not in result.content
    assert browser.get(reverse("public_event_detail", args=[private.pk])).status_code == 404
    assert guest.name.encode() not in browser.get(reverse("public_event_detail", args=[public.pk])).content
    searched = browser.get(reverse("public_events"), {"q": "Vertraulicher"})
    assert b"Vertraulicher Termin" not in searched.content and b"Keine passenden" in searched.content


def test_public_calendar_query_growth(local_cms):
    start = timezone.now() + timedelta(days=7)
    Event.objects.create(title="Öffentlich", starts_at=start, ends_at=start + timedelta(hours=1),
                         audience="public", published=True, capacity=3)
    browser = Client()
    with CaptureQueriesContext(connection) as small:
        assert browser.get(reverse("public_events")).status_code == 200
    Event.objects.bulk_create([
        Event(title=f"Termin {number}", starts_at=start, ends_at=start + timedelta(hours=1),
              audience="public", published=True, capacity=3) for number in range(25)
    ])
    with CaptureQueriesContext(connection) as large:
        assert browser.get(reverse("public_events")).status_code == 200
    assert len(large) <= len(small)
    assert len(large) <= 20


def test_calendar_search_query_is_not_logged():
    record = logging.LogRecord("django.server", logging.INFO, "", 0, 'GET /verwaltung/termine/abc-def/?q=Privat HTTP/1.1', (), None)
    assert RedactResetPath().filter(record)
    assert "Privat" not in record.getMessage()
    assert "[redacted]" in record.getMessage()


def test_public_feed_privacy_escaping_and_limit(local_cms):
    manager, client = account("event-feed-manager", PermissionCode.EVENTS_MANAGE, PermissionCode.EVENTS_READ_BOARD)
    request = request_for(manager, client)
    public = event_for(request, audience="public")
    private = event_for(request, audience="board")
    public.title = "Bienen, Ä" * 10 + "\r\nATTENDEE:malicious"
    public.cancelled = True
    public.save(update_fields=["title", "cancelled"])
    browser = Client()
    result = browser.get(reverse("public_events_feed"))
    assert result.status_code == 200 and result["Content-Type"].startswith("text/calendar")
    assert "no-store" in result["Cache-Control"]
    assert str(public.pk).encode() in result.content and str(private.pk).encode() not in result.content
    assert b"\r\nATTENDEE:" not in result.content and b"STATUS:CANCELLED" in result.content
    assert all(len(line) <= 75 for line in result.content.split(b"\r\n"))
    start = timezone.now() + timedelta(days=7)
    Event.objects.bulk_create([
        Event(title=f"Termin {number}", starts_at=start, ends_at=start + timedelta(hours=1),
              audience="public", published=True, capacity=3) for number in range(500)
    ])
    overflow = browser.get(reverse("public_events_feed"))
    assert overflow.status_code == 503
    assert b"BEGIN:VCALENDAR" not in overflow.content


def test_manager_member_and_capacity_ui_respects_member_scope(local_cms):
    manager, client = account("event-admin-ui", PermissionCode.EVENTS_MANAGE, PermissionCode.MEMBERS_READ)
    request = request_for(manager, client)
    event = event_for(request)
    _, first, _ = create_profile("event-admin-first")
    _, second, _ = create_profile("event-admin-second")
    path = reverse("events:detail", args=[event.pk])
    assert client.post(path, {"action": "member", "member": first.pk}).status_code == 302
    assert client.post(path, {"action": "member", "member": second.pk}).status_code == 400
    assert client.post(path, {"action": "member", "member": second.pk, "allow_overbooking": "on"}).status_code == 302
    assert event.registrations.filter(state="confirmed").count() == 2
    assert client.post(path, {"action": "capacity", "capacity": "3"}).status_code == 302
    event.refresh_from_db()
    assert event.capacity == 3
    assert client.post(path, {"action": "remove_member", "member": first.pk}).status_code == 400
    assert client.post(path, {"action": "remove_member", "member": first.pk, "confirm": "yes"}).status_code == 302
    assert Registration.objects.get(event=event, member=first).state == "cancelled"
    DirectPermissionGrant.objects.filter(user=manager, permission=PermissionCode.MEMBERS_READ).update(revoked_at=timezone.now())
    assert client.post(path, {"action": "member", "member": second.pk}).status_code == 403


def test_private_mail_requires_current_scoped_entitlement(local_cms):
    manager, client = account(
        "event-private-mail-manager", PermissionCode.EVENTS_MANAGE, PermissionCode.EVENTS_READ_MEMBER, PermissionCode.MEMBERS_READ,
    )
    request = request_for(manager, client)
    event = event_for(request, audience="member")
    _, first, _ = create_profile("event-private-mail-first")
    second, second_member, second_client = create_profile("event-private-mail-second")
    verify_email(second)
    grant = DirectPermissionGrant.objects.create(
        user=second, permission=PermissionCode.EVENTS_READ_MEMBER,
        scope_resource="events", scope_id=str(event.pk),
    )
    services.confirm_member(request, event.pk, first.pk)
    assert services.register_self(request_for(second, second_client), event.pk).state == "waiting"
    services.cancel_member(request, event.pk, first.pk)
    job = OutboxMessage.objects.get(kind="event_promotion")
    payload = outbox.decode(job)
    assert outbox.delivery_allowed(job, payload)
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    assert not outbox.delivery_allowed(job, payload)
    claimed = outbox.claim()
    assert claimed.pk == job.pk
    assert outbox.process(claimed) == "cancelled"
    job.refresh_from_db()
    assert job.error_code == "event_unavailable"
    assert second_member.display_name.encode() in client.get(reverse("events:manual_notices")).content
    assert Registration.objects.get(event=event, member=second_member).state == "confirmed"


def test_board_notification_entitlement_requires_factor_and_correct_scope(local_cms):
    manager, client = account("event-board-mail-manager", PermissionCode.EVENTS_MANAGE, PermissionCode.EVENTS_READ_BOARD)
    event = event_for(request_for(manager, client), audience="board")
    user, _, _ = create_profile("event-board-mail-reader")
    grant = DirectPermissionGrant.objects.create(
        user=user, permission=PermissionCode.EVENTS_READ_BOARD,
        scope_resource="events", scope_id=str(event.pk),
    )
    from events import access

    assert not access.notification_audience_allowed(user, event)
    MFADevice.objects.create(user=user, encrypted_seed=mfa.encrypt_seed(user, pyotp.random_base32()))
    assert access.notification_audience_allowed(user, event)
    grant.scope_id = str(uuid4())
    grant.save(update_fields=["scope_id"])
    assert not access.notification_audience_allowed(user, event)


def test_cancel_notice_remains_deliverable_after_event_start(local_cms):
    manager, client = account("event-delayed-cancel", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = event_for(request)
    user, _, member_client = create_profile("event-delayed-recipient")
    verify_email(user)
    services.register_self(request_for(user, member_client), event.pk)
    services.cancel_event(request, event.pk)
    job = OutboxMessage.objects.get(kind="event_cancel")
    past = timezone.now() - timedelta(minutes=10)
    Event.objects.filter(pk=event.pk).update(starts_at=past, ends_at=past + timedelta(hours=1))
    assert outbox.delivery_allowed(job, outbox.decode(job))
    assert outbox.process(outbox.claim()) == "sent"
    OutboxMessage.objects.filter(pk=job.pk).update(updated_at=timezone.now() - timedelta(days=31))
    outbox.maintain()
    assert not OutboxMessage.objects.filter(pk=job.pk).exists()
    assert ManualNotice.objects.get(mail_event=job.pk).mail_state == "sent"
    assert b"event-delayed-recipient" not in client.get(reverse("events:manual_notices")).content


def test_expired_cancellation_notice_becomes_manual_task(local_cms):
    manager, client = account("event-expired-cancel", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = event_for(request)
    user, member, member_client = create_profile("event-expired-recipient")
    verify_email(user)
    services.register_self(request_for(user, member_client), event.pk)
    services.cancel_event(request, event.pk)
    job = OutboxMessage.objects.get(kind="event_cancel")
    page = client.get(reverse("events:manual_notices"))
    assert member.display_name.encode() not in page.content
    OutboxMessage.objects.filter(pk=job.pk).update(expires_at=timezone.now() - timedelta(seconds=1))
    page = client.get(reverse("events:manual_notices"))
    assert member.display_name.encode() in page.content
    notice = ManualNotice.objects.get(mail_event=job.pk)
    services.record_manual_notice(request, notice.pk, method="phone", note="Synthetische Mitteilung",
                                  occurred_on=timezone.localdate())
    job.refresh_from_db()
    assert job.state == "expired" and job.encrypted_payload == ""


def test_manager_member_scope_is_enforced_by_service_and_http(local_cms):
    manager, client = account("event-target-scope-manager", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = event_for(request)
    _, allowed, _ = create_profile("event-scope-allowed")
    _, foreign, _ = create_profile("event-scope-foreign")
    grant = DirectPermissionGrant.objects.create(
        user=manager, permission=PermissionCode.MEMBERS_READ,
        scope_resource="members", scope_id=str(allowed.pk),
    )
    before = EventAudit.objects.count()
    with pytest.raises(PermissionDenied):
        services.confirm_member(request, event.pk, foreign.pk)
    assert not event.registrations.exists() and EventAudit.objects.count() == before
    services.confirm_member(request, event.pk, allowed.pk)
    Registration.objects.create(event=event, member=foreign, state="waiting")
    before = EventAudit.objects.count()
    with pytest.raises(PermissionDenied):
        services.cancel_member(request, event.pk, foreign.pk)
    path = reverse("events:detail", args=[event.pk])
    assert client.post(path, {"action": "remove_member", "member": foreign.pk, "confirm": "yes"}).status_code == 403
    assert EventAudit.objects.count() == before
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    with pytest.raises(PermissionDenied):
        services.cancel_member(request, event.pk, allowed.pk)
    assert event.registrations.get(member=allowed).state == "confirmed"


def test_ordinary_member_does_not_see_management_block(local_cms):
    manager, client = account("event-ui-permission-manager", PermissionCode.EVENTS_MANAGE)
    event = event_for(request_for(manager, client))
    _, _, member_client = create_profile("event-ui-permission-member")
    page = member_client.get(reverse("events:detail", args=[event.pk]))
    assert page.status_code == 200 and b"Anmeldungen verwalten" not in page.content


def test_capacity_reduction_preserves_confirmations_and_blocks_self(local_cms):
    manager, client = account("event-capacity", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = event_for(request, capacity=2)
    one, _, client_one = create_profile("event-capacity-one")
    two, _, client_two = create_profile("event-capacity-two")
    three, _, client_three = create_profile("event-capacity-three")
    services.register_self(request_for(one, client_one), event.pk)
    services.register_self(request_for(two, client_two), event.pk)
    services.set_capacity(request, event.pk, 1)
    assert services.register_self(request_for(three, client_three), event.pk).state == "waiting"
    assert event.registrations.filter(state="confirmed").count() == 2


def test_cancel_fifo_queue_and_stale_notification(local_cms):
    manager, client = account("event-cancel-manager", PermissionCode.EVENTS_MANAGE, PermissionCode.MEMBERS_READ)
    request = request_for(manager, client)
    event = event_for(request)
    first, first_member, first_client = create_profile("event-cancel-first")
    second, second_member, second_client = create_profile("event-cancel-second")
    third, third_member, third_client = create_profile("event-cancel-third")
    verify_email(second)
    verify_email(third)
    first_request = request_for(first, first_client)
    second_request = request_for(second, second_client)
    services.register_self(first_request, event.pk)
    services.register_self(second_request, event.pk)
    services.register_self(request_for(third, third_client), event.pk)
    services.cancel_self(first_request, event.pk)
    assert Registration.objects.get(event=event, member=second_member).state == "confirmed"
    assert Registration.objects.get(event=event, member=third_member).state == "waiting"
    job = OutboxMessage.objects.get(kind="event_promotion")
    payload = outbox.decode(job)
    assert outbox.delivery_allowed(job, payload)
    assert EventAudit.objects.get(event=event, member=second_member, action="promoted").details == {
        "state": {"before": "waiting", "after": "confirmed"}, "automatic": True,
    }
    services.cancel_member(request, event.pk, second_member.pk)
    assert not outbox.delivery_allowed(job, payload)
    assert Registration.objects.get(event=event, member=third_member).state == "confirmed"
    assert OutboxMessage.objects.filter(kind="event_promotion").count() == 2
    before = EventAudit.objects.count()
    services.cancel_self(first_request, event.pk)
    assert EventAudit.objects.count() == before
    assert Registration.objects.get(event=event, member=first_member).state == "cancelled"


def test_cancel_creates_manual_task_without_safe_recipient(local_cms):
    manager, client = account("event-rollback-manager", PermissionCode.EVENTS_MANAGE)
    event = event_for(request_for(manager, client))
    first, first_member, first_client = create_profile("event-rollback-first")
    second, second_member, second_client = create_profile("event-rollback-second")
    first_request = request_for(first, first_client)
    services.register_self(first_request, event.pk)
    services.register_self(request_for(second, second_client), event.pk)
    services.cancel_self(first_request, event.pk)
    assert Registration.objects.get(event=event, member=first_member).state == "cancelled"
    assert Registration.objects.get(event=event, member=second_member).state == "confirmed"
    assert EventAudit.objects.filter(action="promoted").exists()
    assert ManualNotice.objects.filter(registration__member=second_member, state="pending").exists()
    assert not OutboxMessage.objects.filter(kind="event_promotion").exists()


def test_guest_overbooking_visibility_and_promotion(local_cms):
    manager, client = account("event-guest-manager", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = event_for(request)
    first, first_member, first_client = create_profile("event-guest-first")
    second, second_member, second_client = create_profile("event-guest-second")
    verify_email(second)
    services.register_self(request_for(first, first_client), event.pk)
    services.register_self(request_for(second, second_client), event.pk)
    guest_id = uuid4()
    with pytest.raises(ValidationError):
        services.confirm_guest(request, event.pk, guest_id, "Gast Biene")
    guest = services.confirm_guest(request, event.pk, guest_id, "Gast Biene", allow_overbooking=True)
    assert services.confirm_guest(request, event.pk, guest_id, "Gast Biene", allow_overbooking=True) == guest
    own = selectors.participant_projection(request_for(first, first_client), event.pk)
    assert own["confirmed_members"] == [first_member.display_name]
    assert own["confirmed_guests"] == ["Gast Biene"]
    assert own["waiting_members"] == []
    waiting = selectors.participant_projection(request_for(second, second_client), event.pk)
    assert waiting["own_waiting"] is True
    assert selectors.participant_projection(request, event.pk)["waiting_members"] == [second_member.display_name]
    services.cancel_self(request_for(first, first_client), event.pk)
    assert Registration.objects.get(member=second_member, event=event).state == "waiting"
    services.cancel_guest(request, event.pk, guest_id)
    assert Registration.objects.get(member=second_member, event=event).state == "confirmed"
    audit = EventAudit.objects.get(event=event, action="guest_confirmed")
    assert audit.details["overbooking"] is True and audit.actor == manager
    grant = DirectPermissionGrant.objects.get(user=manager, permission=PermissionCode.EVENTS_MANAGE)
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    with pytest.raises(PermissionDenied):
        selectors.participant_projection(request, event.pk)
    with pytest.raises(PermissionDenied):
        services.confirm_guest(request, event.pk, uuid4(), "Anderer Gast")


def test_event_cancel_notifies_confirmed_and_waiting_atomically(local_cms):
    manager, client = account("event-cancel-all-manager", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = event_for(request)
    first, first_member, first_client = create_profile("event-cancel-all-first")
    second, second_member, second_client = create_profile("event-cancel-all-second")
    services.register_self(request_for(first, first_client), event.pk)
    services.register_self(request_for(second, second_client), event.pk)
    verify_email(first)
    verify_email(second)
    services.cancel_event(request, event.pk)
    services.cancel_event(request, event.pk)
    jobs = list(OutboxMessage.objects.filter(kind="event_cancel"))
    assert len(jobs) == 2
    assert all(outbox.delivery_allowed(job, outbox.decode(job)) for job in jobs)
    second.is_active = False
    second.save(update_fields=["is_active"])
    second_job = next(job for job in jobs if outbox.decode(job)["recipients"] == [second.email])
    assert not outbox.delivery_allowed(second_job, outbox.decode(second_job))
    assert Registration.objects.get(event=event, member=first_member).state == "confirmed"
    assert Registration.objects.get(event=event, member=second_member).state == "waiting"
    assert selectors.participant_projection(request_for(first, first_client), event.pk)["own_waiting"] is False
    with pytest.raises(ValidationError):
        services.cancel_self(request_for(first, first_client), event.pk)


def test_synthetic_outbox_delivery_and_guest_cancellation_guard(local_cms):
    manager, client = account("event-delivery-manager", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = event_for(request)
    first, _, first_client = create_profile("event-delivery-first")
    second, _, second_client = create_profile("event-delivery-second")
    verify_email(second)
    services.register_self(request_for(first, first_client), event.pk)
    services.register_self(request_for(second, second_client), event.pk)
    services.cancel_self(request_for(first, first_client), event.pk)
    job = outbox.claim()
    assert job.kind == "event_promotion"
    assert outbox.process(job) == "sent"
    assert len(test_mail.outbox) == 1
    assert test_mail.outbox[0].to == [second.email]
    assert event.title not in test_mail.outbox[0].body
    services.confirm_guest(request, event.pk, uuid4(), "Gast", allow_overbooking=True)
    services.cancel_event(request, event.pk)
    event.refresh_from_db()
    assert event.cancelled
    assert ManualNotice.objects.filter(event=event, guest__isnull=False, state="pending").exists()


def test_manual_notice_scope_task_and_evidence(local_cms):
    manager, client = account("event-notice-manager", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = event_for(request)
    first, _, first_client = create_profile("event-notice-first")
    second, member, second_client = create_profile("event-notice-second")
    services.register_self(request_for(first, first_client), event.pk)
    services.register_self(request_for(second, second_client), event.pk)
    services.cancel_self(request_for(first, first_client), event.pk)
    notice = ManualNotice.objects.get(registration__member=member)
    path = reverse("events:manual_notices")
    _, outsider_client = account("event-notice-outsider", PermissionCode.EVENTS_MANAGE, scope=("events", str(uuid4())))
    assert outsider_client.get(path).status_code == 200
    assert member.display_name.encode() not in outsider_client.get(path).content
    data = {"notice": notice.pk, "method": "phone", "note": "Angerufen", "occurred_on": str(timezone.localdate())}
    assert outsider_client.post(path, data).status_code == 403
    strict = Client(enforce_csrf_checks=True)
    strict.force_login(manager)
    assert strict.post(path, data).status_code == 403
    response = client.get(path)
    assert response.status_code == 200 and member.display_name.encode() in response.content
    home = client.get(reverse("accounts:home"))
    assert any(item.title == "Offene Terminbenachrichtigungen" and item.task_count == 1
               for section in home.context["dashboard_sections"] for item in section.items)
    assert client.post(path, data).status_code == 302
    notice.refresh_from_db()
    assert notice.state == "done" and notice.delivered_by == manager
    assert EventAudit.objects.filter(action="notice_delivered", details__notice_id=notice.pk).exists()
    assert client.post(path, data).status_code == 302
    assert ManualNotice.objects.filter(state="pending").count() == 0
    grant = DirectPermissionGrant.objects.get(user=manager, permission=PermissionCode.EVENTS_MANAGE)
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    assert client.get(path).status_code == 403


def test_manual_notice_list_query_growth(local_cms):
    manager, client = account("event-notice-queries", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = event_for(request, capacity=50)
    guests = GuestRegistration.objects.bulk_create([
        GuestRegistration(event=event, name=f"Testgast {number}", state="confirmed")
        for number in range(25)
    ])
    ManualNotice.objects.create(event=event, guest=guests[0], kind="cancellation")
    with CaptureQueriesContext(connection) as small:
        assert client.get(reverse("events:manual_notices")).status_code == 200
    ManualNotice.objects.bulk_create([
        ManualNotice(event=event, guest=guest, kind="cancellation") for guest in guests[1:]
    ])
    with CaptureQueriesContext(connection) as large:
        assert client.get(reverse("events:manual_notices")).status_code == 200
    assert len(large) <= len(small)
    assert len(large) <= 90


def test_no_events_grant_scope_resolution_is_single_query_and_denies(local_cms):
    """Regression: no events grants must resolve through one cheap existence
    check, never the full membership/MFA/object-scope projection."""
    user, client = account("event-no-scope-query", PermissionCode.MEMBERS_READ)
    request = RequestFactory().get("/")
    request.user = user
    request.session = client.session
    with CaptureQueriesContext(connection) as captured:
        scopes = manual_delivery.scope_set(request)
    assert scopes == {
        PermissionCode.EVENTS_MANAGE: frozenset(),
        PermissionCode.EVENTS_READ_MEMBER: frozenset(),
        PermissionCode.EVENTS_READ_BOARD: frozenset(),
    }
    assert len(captured) == 1, captured.captured_queries
    assert connection.vendor == "postgresql"
    assert manual_delivery.can_list(request) is False


def test_events_manage_grant_still_resolves_authoritative_scope(local_cms):
    """Negative: the cheap early return must never under-grant a real scope."""
    user, client = account("event-manage-scope", PermissionCode.EVENTS_MANAGE)
    request = RequestFactory().get("/")
    request.user = user
    request.session = client.session
    scopes = manual_delivery.scope_set(request)
    assert scopes[PermissionCode.EVENTS_MANAGE] is None
    assert scopes[PermissionCode.EVENTS_READ_MEMBER] == frozenset()
    assert scopes[PermissionCode.EVENTS_READ_BOARD] == frozenset()
    assert manual_delivery.can_list(request) is True


@pytest.mark.django_db(transaction=True)
def test_concurrent_registrations_do_not_exceed_capacity(local_cms):
    MembershipType.objects.get_or_create(key="ORDINARY", defaults={"name": "Ordentlich"})
    manager, client = account("event-race-manager", PermissionCode.EVENTS_MANAGE)
    event = event_for(request_for(manager, client))
    one, _, client_one = create_profile("event-race-one")
    two, _, client_two = create_profile("event-race-two")
    requests = [request_for(one, client_one), request_for(two, client_two)]
    barrier = Barrier(2)

    def run(request):
        close_old_connections()
        try:
            barrier.wait(timeout=10)
            return services.register_self(request, event.pk).state
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run, requests))
    assert sorted(results) == ["confirmed", "waiting"]
    assert event.registrations.filter(state="confirmed").count() == 1
    confirmed_index = results.index("confirmed")
    waiting_user = [one, two][results.index("waiting")]
    verify_email(waiting_user)
    barrier = Barrier(2)
    manager_request = request_for(manager, client)

    def transition(which):
        close_old_connections()
        try:
            barrier.wait(timeout=10)
            if which == "cancel":
                services.cancel_self(requests[confirmed_index], event.pk)
            else:
                services.set_capacity(manager_request, event.pk, 2)
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(transition, ["cancel", "capacity"]))
    assert event.registrations.filter(state="confirmed").count() == 1
    assert event.registrations.get(member__user=waiting_user).state == "confirmed"
    assert OutboxMessage.objects.filter(kind="event_promotion").count() == 1
    assert EventAudit.objects.filter(event=event, action="promoted").count() == 1
    other_event = event_for(manager_request)
    shared_guest = uuid4()
    barrier = Barrier(2)

    def create_guest(event_id):
        close_old_connections()
        try:
            barrier.wait(timeout=10)
            try:
                services.confirm_guest(manager_request, event_id, shared_guest, "Gast", allow_overbooking=True)
                return "created"
            except ValidationError:
                return "conflict"
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(create_guest, [event.pk, other_event.pk]))
    assert sorted(outcomes) == ["conflict", "created"]
    assert GuestRegistration.objects.filter(pk=shared_guest).count() == 1
