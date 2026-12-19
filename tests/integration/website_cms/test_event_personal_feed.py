import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from uuid import uuid4

import pyotp
import pytest
from django.db import close_old_connections, connection
from django.test import Client, RequestFactory
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts import mfa
from accounts.logging import RedactResetPath
from accounts.models import DirectPermissionGrant, MFADevice, Role, RoleAssignment, RolePermission
from accounts.permissions import PermissionCode
from events.models import CalendarFeedAudit, CalendarFeedToken, Event
from members.models import MembershipType

from .test_event_services import verify_email
from .test_own_profile import create_profile

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]


def enable_mfa(user, client):
    MFADevice.objects.create(user=user, encrypted_seed=mfa.encrypt_seed(user, pyotp.random_base32()))
    session = client.session
    session[mfa.MARKER] = {"user": user.pk, "epoch": user.mfa_epoch, "at": int(timezone.now().timestamp())}
    session.save()


def event(title, audience="public"):
    start = timezone.now() + timedelta(days=10)
    return Event.objects.create(title=title, audience=audience, starts_at=start,
                                ends_at=start + timedelta(hours=1), capacity=5, published=True)


def issued_url(response):
    return response.context["feed_url"]


def issue(client):
    return client.post(reverse("events:feed_settings"), {"action": "issue", "operation_id": str(uuid4())})


def test_feed_mfa_current_scope_rotation_and_no_cross_endpoint_access(local_cms):
    user, member, client = create_profile("private-feed-member")
    verify_email(user)
    settings_path = reverse("events:feed_settings")
    assert client.post(settings_path, {"action": "issue"}).status_code == 403
    enable_mfa(user, client)
    visible = event("Erlaubter Vorstand", "board")
    other = event("Fremder Vorstand", "board")
    public = event("Öffentlicher Termin")
    member_event = event("Mitgliedertermin", "member")
    grant = DirectPermissionGrant.objects.create(
        user=user, permission=PermissionCode.EVENTS_READ_BOARD,
        scope_resource="events", scope_id=str(visible.pk),
    )
    member_grant = DirectPermissionGrant.objects.create(
        user=user, permission=PermissionCode.EVENTS_READ_MEMBER,
        scope_resource="events", scope_id=str(member_event.pk),
    )
    operation_id = uuid4()
    response = client.post(settings_path, {"action": "issue", "operation_id": str(operation_id)})
    assert response.status_code == 200 and "no-store" in response["Cache-Control"]
    assert response["Referrer-Policy"] == "no-referrer"
    url = issued_url(response)
    token = url.rstrip("/").rsplit("/", 1)[-1]
    row = CalendarFeedToken.objects.get(member=member)
    assert token != row.digest and len(row.digest) == 64
    anonymous = Client()
    result = anonymous.get(reverse("private_event_feed", args=[token]))
    assert result.status_code == 200
    assert "no-store" in result["Cache-Control"] and result["Referrer-Policy"] == "no-referrer"
    assert str(visible.pk).encode() in result.content and str(public.pk).encode() in result.content
    assert str(member_event.pk).encode() in result.content and str(other.pk).encode() not in result.content
    assert b"ATTENDEE" not in result.content and member.display_name.encode() not in result.content
    assert anonymous.get(reverse("events:calendar"), HTTP_AUTHORIZATION=f"Bearer {token}").status_code == 403
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    member_grant.revoked_at = timezone.now()
    member_grant.save(update_fields=["revoked_at"])
    result = anonymous.get(reverse("private_event_feed", args=[token]))
    assert str(visible.pk).encode() not in result.content and str(member_event.pk).encode() not in result.content
    assert client.post(settings_path, {"action": "issue", "operation_id": str(operation_id)}).status_code == 400
    assert anonymous.get(reverse("private_event_feed", args=[token])).status_code == 200
    rotated = issued_url(issue(client)).rstrip("/").rsplit("/", 1)[-1]
    assert anonymous.get(reverse("private_event_feed", args=[token])).status_code == 404
    assert anonymous.get(reverse("private_event_feed", args=[rotated])).status_code == 200
    assert client.post(settings_path, {"action": "revoke"}).status_code == 200
    assert anonymous.get(reverse("private_event_feed", args=[rotated])).status_code == 404
    assert list(CalendarFeedAudit.objects.values_list("action", flat=True)) == ["issued", "rotated", "revoked"]


def test_feed_device_account_and_token_fail_closed(local_cms):
    user, _, client = create_profile("private-feed-eligibility")
    verify_email(user)
    enable_mfa(user, client)
    token = issued_url(issue(client)).rstrip("/").rsplit("/", 1)[-1]
    url = reverse("private_event_feed", args=[token])
    anonymous = Client()
    assert anonymous.get(url).status_code == 200
    CalendarFeedToken.objects.filter(user=user).update(issued_at=timezone.now() - timedelta(days=3650))
    assert anonymous.get(url).status_code == 200
    MFADevice.objects.filter(user=user).delete()
    assert anonymous.get(url).status_code == 404
    MFADevice.objects.create(user=user, encrypted_seed=mfa.encrypt_seed(user, pyotp.random_base32()))
    assert anonymous.get(url).status_code == 404
    replacement = issued_url(issue(client)).rstrip("/").rsplit("/", 1)[-1]
    assert anonymous.get(reverse("private_event_feed", args=[replacement])).status_code == 200
    assert anonymous.get(url).status_code == 404
    user.is_active = False
    user.save(update_fields=["is_active"])
    assert anonymous.get(reverse("private_event_feed", args=[replacement])).status_code == 404
    assert anonymous.get(reverse("private_event_feed", args=["bad-token"])).status_code == 404
    strict = Client(enforce_csrf_checks=True)
    strict.force_login(user)
    assert strict.post(reverse("events:feed_settings"), {"action": "issue"}).status_code == 403
    record = logging.LogRecord("django.server", logging.INFO, "", 0,
                               f'GET /termine/abo/{token}/ HTTP/1.1', (), None)
    RedactResetPath().filter(record)
    assert token not in record.getMessage() and "[redacted]" in record.getMessage()


def test_feed_mfa_lifecycle_and_other_accounts_are_independent(local_cms):
    user, _, client = create_profile("private-feed-mfa-reset")
    other, _, other_client = create_profile("private-feed-mfa-other")
    verify_email(user)
    verify_email(other)
    enable_mfa(user, client)
    enable_mfa(other, other_client)
    token = issued_url(issue(client)).rstrip("/").rsplit("/", 1)[-1]
    other_token = issued_url(issue(other_client)).rstrip("/").rsplit("/", 1)[-1]
    browser = Client()
    url = reverse("private_event_feed", args=[token])
    other_url = reverse("private_event_feed", args=[other_token])
    assert browser.get(url).status_code == 200
    # Real enrollment and recovery paths advance this epoch, including replacement
    # in place where the device primary key itself does not change.
    mfa.advance_epoch(user)
    assert browser.get(url).status_code == 404
    assert browser.get(other_url).status_code == 200
    # Advancing the auth hash invalidates the previous Django session; re-login
    # before creating the new MFA-confirmed capability.
    client.force_login(user)
    session = client.session
    session[mfa.MARKER] = {"user": user.pk, "epoch": user.mfa_epoch, "at": int(timezone.now().timestamp())}
    session.save()
    new_token = issued_url(issue(client)).rstrip("/").rsplit("/", 1)[-1]
    assert browser.get(url).status_code == 404
    assert browser.get(reverse("private_event_feed", args=[new_token])).status_code == 200
    assert browser.get(other_url).status_code == 200
    CalendarFeedToken.objects.filter(user=user).update(mfa_epoch=None, mfa_device_id_at_issue=None)
    assert browser.get(reverse("private_event_feed", args=[new_token])).status_code == 404


def test_calendar_does_not_offer_feed_link_without_mfa(local_cms):
    user, _, client = create_profile("private-feed-no-mfa")
    verify_email(user)
    page = client.get(reverse("events:calendar"))
    assert page.status_code == 200
    assert reverse("events:feed_settings") not in page.content.decode()
    assert "MFA-bestätigte Sitzung" in page.content.decode()


def test_feed_query_growth_is_bounded(local_cms):
    user, _, client = create_profile("private-feed-query")
    verify_email(user)
    enable_mfa(user, client)
    token = issued_url(issue(client)).rstrip("/").rsplit("/", 1)[-1]
    url = reverse("private_event_feed", args=[token])
    event("Erster")
    browser = Client()
    with CaptureQueriesContext(connection) as small:
        assert browser.get(url).status_code == 200
    start = timezone.now() + timedelta(days=10)
    Event.objects.bulk_create([
        Event(title=f"Termin {number}", audience="public", starts_at=start, ends_at=start + timedelta(hours=1),
              capacity=5, published=True) for number in range(25)
    ])
    with CaptureQueriesContext(connection) as large:
        assert browser.get(url).status_code == 200
    assert len(large) <= len(small)
    assert len(large) <= 25


def test_feed_role_scope_revocation_and_csrf(local_cms):
    user, _, client = create_profile("private-feed-role")
    verify_email(user)
    enable_mfa(user, client)
    allowed = event("Rollentermin", "board")
    other = event("Anderer Termin", "board")
    role = Role.objects.create(name="Synthetische Leseberechtigung")
    RolePermission.objects.create(role=role, permission=PermissionCode.EVENTS_READ_BOARD)
    assignment = RoleAssignment.objects.create(
        user=user, role=role, scope_resource="events", scope_id=str(allowed.pk),
    )
    strict = Client(enforce_csrf_checks=True)
    strict.force_login(user)
    session = strict.session
    session[mfa.MARKER] = {"user": user.pk, "epoch": user.mfa_epoch, "at": int(timezone.now().timestamp())}
    session.save()
    assert strict.post(reverse("events:feed_settings"), {"action": "issue"}).status_code == 403
    assert not CalendarFeedToken.objects.exists()
    token = issued_url(issue(client)).rstrip("/").rsplit("/", 1)[-1]
    feed_url = reverse("private_event_feed", args=[token])
    content = Client().get(feed_url).content
    assert str(allowed.pk).encode() in content and str(other.pk).encode() not in content
    assignment.revoked_at = timezone.now()
    assignment.save(update_fields=["revoked_at"])
    assert str(allowed.pk).encode() not in Client().get(feed_url).content


def test_feed_settings_csrf_origin_and_secret_result_has_no_post_form(local_cms):
    user, _, _ = create_profile("private-feed-csrf")
    verify_email(user)
    strict = Client(enforce_csrf_checks=True)
    strict.force_login(user)
    enable_mfa(user, strict)
    path = reverse("events:feed_settings")
    page = strict.get(path, secure=True)
    assert page.status_code == 200 and page["Referrer-Policy"] != "no-referrer"
    csrf = strict.cookies["csrftoken"].value
    response = strict.post(
        path, {"action": "issue", "operation_id": str(uuid4())}, secure=True,
        HTTP_ORIGIN="https://testserver", HTTP_X_CSRFTOKEN=csrf,
    )
    assert response.status_code == 200 and response["Referrer-Policy"] == "no-referrer"
    assert b"<form" not in response.content.split(b'<main', 1)[1]


@pytest.mark.django_db(transaction=True)
def test_concurrent_feed_rotation_leaves_only_one_live_token(local_cms):
    MembershipType.objects.get_or_create(key="ORDINARY", defaults={"name": "Ordentlich"})
    user, member, client = create_profile("private-feed-race")
    verify_email(user)
    enable_mfa(user, client)
    requests = []
    for _ in range(2):
        request = RequestFactory().post("/")
        request.user = user
        request.session = client.session
        requests.append(request)
    barrier = Barrier(2)

    def run(request):
        from events import personal_feed

        close_old_connections()
        try:
            barrier.wait(timeout=10)
            return personal_feed.issue(request, operation_id=uuid4())
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        tokens = list(pool.map(run, requests))
    browser = Client()
    statuses = [browser.get(reverse("private_event_feed", args=[token])).status_code for token in tokens]
    assert sorted(statuses) == [200, 404]
    assert CalendarFeedToken.objects.filter(member=member, revoked_at__isnull=True).count() == 1
