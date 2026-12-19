import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from io import StringIO
from unittest.mock import patch
from urllib.parse import urlsplit

import pytest
from django.core import mail
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import close_old_connections
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from accounts import invitations
from accounts.logging import RedactResetPath
from accounts.models import DirectPermissionGrant, Invitation, RoleAssignment, User
from accounts.rate_limits import LIMITS, Limit
from notifications.models import RestoreQuarantine

pytestmark = pytest.mark.django_db

EMAIL = "invited@example.invalid"
PASSWORD = "Synthetic invitation test password 92!"


def url(name, **kwargs):
    return reverse(f"accounts:{name}", kwargs=kwargs)


def open_link(client, token):
    return client.get(url("invitation_link", token=token))


def accept(client, **extra):
    return client.post(url("invitation_accept"), {
        "new_password1": PASSWORD, "new_password2": PASSWORD, **extra,
    })


def test_single_use_and_email_verification(client):
    invitation, token = invitations.issue(EMAIL.upper())
    assert invitation.email == EMAIL
    assert invitation.token_digest == invitations.token_digest(token)
    assert invitation.token_digest != token
    assert invitation.expires_at - invitation.created_at == timedelta(days=2)
    scanner = Client()
    assert open_link(scanner, token).url == url("invitation_accept")
    assert scanner.get(url("invitation_accept")).status_code == 200
    assert not User.objects.filter(email=EMAIL).exists()
    invitation.refresh_from_db()
    assert invitation.accepted_at is None

    response = open_link(client, token)
    assert response.url == url("invitation_accept")
    assert "no-store" in response["Cache-Control"]
    assert token not in str(client.session.items())
    assert token not in client.get(response.url).content.decode()
    assert accept(client, email="attacker@example.invalid", is_staff="1", role="admin").url == url(
        "invitation_complete"
    )
    user = User.objects.get(email=EMAIL)
    assert user.check_password(PASSWORD)
    assert user.is_active
    assert not user.is_staff and not user.is_superuser
    assert invitations.has_verified_email(user)
    assert not RoleAssignment.objects.exists()
    assert not DirectPermissionGrant.objects.exists()
    assert "_auth_user_id" not in client.session
    invitation.refresh_from_db()
    assert invitation.accepted_user == user
    assert invitation.accepted_at is not None
    assert "nicht verfügbar" in scanner.get(url("invitation_accept")).content.decode()
    assert "nicht verfügbar" in scanner.post(url("invitation_accept")).content.decode()
    assert User.objects.filter(email=EMAIL).count() == 1
    user.email = "changed@example.invalid"
    user.save()
    assert not invitations.has_verified_email(user)


def test_reissue_revokes_prior_token_and_pending_session(client):
    first, token = invitations.issue(EMAIL)
    open_link(client, token)
    second, new_token = invitations.issue(EMAIL.upper())
    first.refresh_from_db()
    assert first.revoked_at is not None
    assert second.pk != first.pk
    assert "nicht verfügbar" in accept(client).content.decode()
    assert not User.objects.exists()
    open_link(client, new_token)
    assert accept(client).url == url("invitation_complete")


def test_expired_revoked_unknown_links(client):
    invitation, token = invitations.issue(EMAIL)
    open_link(client, token)
    Invitation.objects.filter(pk=invitation.pk).update(
        created_at=timezone.now() - timedelta(days=3),
        expires_at=timezone.now() - timedelta(days=1),
    )
    assert "nicht verfügbar" in accept(client).content.decode()
    invitation, token = invitations.issue(EMAIL)
    open_link(client, token)
    assert invitations.revoke(invitation.pk)
    assert "nicht verfügbar" in accept(client).content.decode()
    assert open_link(client, "unknown").url == url("invitation_accept")
    assert "nicht verfügbar" in client.get(url("invitation_accept")).content.decode()
    assert not User.objects.exists()


def test_never_overwrite_existing_account(client):
    invitation, token = invitations.issue(EMAIL)
    open_link(client, token)
    user = User.objects.create_user(EMAIL)
    user.is_active = False
    user.save(update_fields=["is_active"])
    before = user.password
    with pytest.raises(invitations.InvitationUnavailable):
        invitations.issue(EMAIL.upper())
    assert "nicht verfügbar" in accept(client).content.decode()
    user.refresh_from_db()
    assert user.password == before
    assert not user.is_active
    assert not invitations.has_verified_email(user)
    invitation.refresh_from_db()
    assert invitation.accepted_at is None


def test_password_validation_and_csrf():
    _, token = invitations.issue(EMAIL)
    client = Client(enforce_csrf_checks=True)
    open_link(client, token)
    assert accept(client).status_code == 403
    response = client.get(url("invitation_accept"))
    assert response["Referrer-Policy"] == "same-origin"
    csrf = client.cookies["csrftoken"].value
    assert client.post(url("invitation_accept"), {
        "new_password1": "123", "new_password2": "123", "csrfmiddlewaretoken": csrf,
    }, HTTP_ORIGIN="http://testserver").status_code == 200
    assert not User.objects.exists()
    assert accept(client, csrfmiddlewaretoken=csrf).url == url("invitation_complete")


def test_logged_in_account_cannot_accept(client):
    _, token = invitations.issue(EMAIL)
    existing = User.objects.create_user("existing@example.invalid")
    client.force_login(existing)
    assert open_link(client, token).url == url("invitation_accept")
    response = client.get(url("invitation_accept"))
    assert response.status_code == 200
    assert "Abmelden und Einladung annehmen" in response.content.decode()
    assert accept(client).status_code == 409
    assert User.objects.count() == 1
    assert client.session["_auth_user_id"] == str(existing.pk)
    assert client.get(url("invitation_switch")).status_code == 405
    assert client.post(url("invitation_switch")).url == url("invitation_accept")
    assert "_auth_user_id" not in client.session
    assert accept(client).url == url("invitation_complete")
    assert User.objects.count() == 2
    existing.refresh_from_db()
    assert existing.email == "existing@example.invalid"


def test_invitation_switch_requires_csrf_and_valid_link():
    _, token = invitations.issue(EMAIL)
    existing = User.objects.create_user("switch@example.invalid")
    client = Client(enforce_csrf_checks=True)
    client.force_login(existing)
    open_link(client, token)
    assert client.post(url("invitation_switch")).status_code == 403
    assert client.session["_auth_user_id"] == str(existing.pk)
    assert User.objects.count() == 1


def test_rate_limit(client):
    _, token = invitations.issue(EMAIL)
    open_link(client, token)
    with patch.dict(LIMITS, {"invite": Limit(900, 20, 1)}):
        assert client.post(url("invitation_accept"), {}).status_code == 200
        response = accept(client)
        assert response.status_code == 429
        assert int(response["Retry-After"]) > 0
    assert not User.objects.exists()


def test_demo_command_refuses_nonlocal():
    with pytest.raises(CommandError, match="isolated local"):
        call_command("demo_invitation", EMAIL, stdout=StringIO())
    assert not Invitation.objects.exists()


def test_demo_command_during_restore_denies_mail():
    previous, _ = invitations.issue(EMAIL)
    RestoreQuarantine.objects.update_or_create(pk=1, defaults={"active": True})
    with (
        patch("accounts.management.commands.demo_invitation.local_delivery_allowed", return_value=True),
        pytest.raises(CommandError),
    ):
        call_command("demo_invitation", EMAIL)
    assert not mail.outbox
    assert Invitation.objects.get() == previous
    previous.refresh_from_db()
    assert previous.revoked_at is None


def test_demo_command_local_mail_and_failure():
    stdout = StringIO()
    guard = "accounts.management.commands.demo_invitation.local_delivery_allowed"
    with patch(guard, return_value=True):
        with pytest.raises(CommandError):
            call_command("demo_invitation", "person@example.com")
        call_command("demo_invitation", EMAIL, port=8001, stdout=stdout)
        assert len(mail.outbox) == 1
        assert mail.outbox[0].to == [EMAIL]
        link = next(line for line in mail.outbox[0].body.splitlines() if line.startswith("http://"))
        assert urlsplit(link).netloc == "127.0.0.1:8001"
        assert link not in stdout.getvalue()
        with patch("accounts.management.commands.demo_invitation.send_mail", return_value=0), pytest.raises(CommandError, match="revoked"):
            call_command("demo_invitation", "failed@example.invalid")
    assert Invitation.objects.get(email="failed@example.invalid").revoked_at is not None


def test_invitation_path_redaction():
    _, token = invitations.issue(EMAIL)
    record = logging.LogRecord(
        "django.server", logging.INFO, "", 0, "GET %s", (url("invitation_link", token=token),), None
    )
    assert RedactResetPath().filter(record)
    assert token not in record.getMessage()


@pytest.mark.django_db(transaction=True)
def test_concurrent_redemption():
    invitation, _ = invitations.issue(EMAIL)
    digest = invitation.token_digest

    def redeem():
        close_old_connections()
        try:
            invitations.accept(digest, PASSWORD)
            return True
        except invitations.InvitationUnavailable:
            return False
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: redeem(), range(2)))
    assert sorted(results) == [False, True]
    assert User.objects.filter(email=EMAIL).count() == 1
