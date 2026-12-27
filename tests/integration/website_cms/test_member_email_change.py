from datetime import timedelta

import pyotp
import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from accounts import invitations, mfa
from accounts.models import DirectPermissionGrant, MFADevice, RoleAdministration, User
from accounts.permissions import PermissionCode
from accounts.reset_tokens import token_generator
from members.models import MemberEmailChange
from notifications import outbox
from notifications.models import OutboxMessage

from .helpers import account
from .test_member_accounts import PASSWORD, target

pytestmark = pytest.mark.django_db

NEW = "changed-address@example.invalid"


def url(name):
    return reverse("accounts:" + name)


def setup_member():
    actor, _ = account("email-change-manager", PermissionCode.MEMBERS_MANAGE)
    member, user = target(actor)
    client = Client()
    client.force_login(user)
    return member, user, client


def issue(client, email=NEW):
    result = client.post(url("email_change"), {"email": email, "password": PASSWORD})
    assert result.status_code == 200
    job = OutboxMessage.objects.filter(kind="email_change").latest("created_at")
    return outbox.decode(job)["context"]["path"]


def test_verified_change_keeps_identity_and_revokes_sessions(local_cms, mailoutbox):
    member, user, client = setup_member()
    old_email = user.email
    grant = DirectPermissionGrant.objects.create(user=user, permission=PermissionCode.CONTENT_READ_INTERNAL)
    session = Client()
    session.force_login(user)
    reset = token_generator.make_token(user)
    link = issue(client)
    assert outbox.run_batch() == {"sent": 1}
    assert mailoutbox[0].to == [NEW]
    scanner = Client()
    assert scanner.get(link).url == url("email_change_confirm")
    user.refresh_from_db()
    assert user.email == old_email
    assert MemberEmailChange.objects.get().completed_at is None
    assert client.get(link).url == url("email_change_confirm")
    assert client.get(url("email_change_confirm")).status_code == 200
    assert client.post(url("email_change_confirm"), {"password": "wrong"}).status_code == 400
    assert client.post(url("email_change_confirm"), {"password": PASSWORD}).url == url("email_change_complete")
    user.refresh_from_db()
    member.refresh_from_db()
    grant.refresh_from_db()
    assert user.email == member.contact_email == NEW and member.user_id == user.pk
    assert user.mfa_epoch == 1 and grant.revoked_at is None
    assert user.check_password(PASSWORD) and invitations.has_verified_email(user)
    assert not token_generator.check_token(user, reset)
    assert session.get(url("home")).url.startswith(url("login"))
    assert not User.objects.filter(email=old_email).exists()
    assert MemberEmailChange.objects.get().completed_at is not None
    assert member.changes.get(action="email_changed").details["fields"] == ["contact_email", "email"]
    assert outbox.run_batch() == {"sent": 1}
    assert mailoutbox[1].to == [old_email]
    client.force_login(user)
    client.get(link)
    assert client.post(url("email_change_confirm"), {"password": PASSWORD}).status_code == 400


def test_change_reissue_wrong_account_and_expiry(local_cms):
    member, user, client = setup_member()
    first = issue(client)
    second = issue(client, "second-change@example.invalid")
    client.get(first)
    assert client.get(url("email_change_confirm")).status_code == 400
    _, other = account("email-change-other")
    other.get(second)
    assert other.post(url("email_change_confirm"), {"password": PASSWORD}).status_code == 400
    assert outbox.run_batch() == {"cancelled": 1, "sent": 1}
    MemberEmailChange.objects.filter(revoked_at__isnull=True).update(
        created_at=timezone.now() - timedelta(days=2), expires_at=timezone.now() - timedelta(days=1),
    )
    client.get(second)
    assert client.post(url("email_change_confirm"), {"password": PASSWORD}).status_code == 400
    user.refresh_from_db()
    member.refresh_from_db()
    assert user.email == member.contact_email != NEW


def test_change_denies_collisions_and_recovery_accounts(local_cms):
    _, user, client = setup_member()
    User.objects.create_user(NEW, password=PASSWORD)
    assert client.post(url("email_change"), {"email": NEW, "password": PASSWORD}).status_code == 400
    assert not MemberEmailChange.objects.exists()
    RoleAdministration.objects.create(user=user, recovery=True)
    assert client.get(url("email_change")).status_code == 403
    assert not OutboxMessage.objects.exists()


def test_change_requires_recent_mfa_and_rejects_credential_change(local_cms):
    _, user, client = setup_member()
    seed = pyotp.random_base32()
    MFADevice.objects.create(user=user, encrypted_seed=mfa.encrypt_seed(user, seed))
    start = client.get(url("email_change"))
    assert start.url == url("mfa_challenge")
    assert client.post(url("email_change"), {"email": NEW, "password": PASSWORD}).url == url("mfa_challenge")
    assert not MemberEmailChange.objects.exists()
    assert client.post(url("mfa_challenge"), {"code": pyotp.TOTP(seed).now()}).url == url("email_change")
    link = issue(client)
    session = client.session
    session[mfa.MARKER] = {
        **session[mfa.MARKER], "at": int(timezone.now().timestamp()) - mfa.RECENT_SECONDS - 1,
    }
    session.save()
    client.get(link)
    assert client.post(url("email_change_confirm"), {"password": PASSWORD}).url == url("mfa_challenge")
    assert MemberEmailChange.objects.get().completed_at is None
    # Recovery code rotates the credential epoch and invalidates the pending link.
    codes = mfa.new_recovery_codes(MFADevice.objects.get(user=user))
    assert client.post(url("mfa_challenge"), {"code": codes[0]}).url == url("email_change_confirm")
    assert client.get(url("email_change_confirm")).status_code == 400
    assert outbox.run_batch() == {"cancelled": 1}


def test_change_rechecks_collisions_and_membership_at_confirmation(local_cms):
    member, user, client = setup_member()
    original_email = user.email
    link = issue(client)
    client.get(link)
    assert client.get(url("email_change_confirm")).status_code == 200
    User.objects.create_user(NEW, password=PASSWORD)
    assert client.post(url("email_change_confirm"), {"password": PASSWORD}).status_code == 400
    second = issue(client, "next-address@example.invalid")
    client.get(second)
    member.status_periods.update(status="ended")
    # Effective termination denies even an existing session before scheduled cleanup.
    assert client.get(url("email_change_confirm")).status_code == 403
    assert client.post(url("email_change_confirm"), {"password": PASSWORD}).status_code == 403
    assert client.get(url("email_change")).status_code == 403
    user.refresh_from_db()
    member.refresh_from_db()
    assert user.email == member.contact_email == original_email
    assert not MemberEmailChange.objects.filter(completed_at__isnull=False).exists()
    assert not member.changes.filter(action="email_changed").exists()
