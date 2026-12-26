from dataclasses import replace
from datetime import timedelta
from unittest.mock import patch

import pyotp
import pytest
from django.contrib.auth import HASH_SESSION_KEY
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from accounts import mfa
from accounts.models import DirectPermissionGrant, MFADevice, MFARecoveryCode, User
from accounts.permissions import PermissionCode
from accounts.policy import AccessContext, allows_request
from accounts.rate_limits import LIMITS, Limit

pytestmark = pytest.mark.django_db

EMAIL = "mfa-test@example.invalid"
PASSWORD = "Synthetic MFA test passphrase 39!"


@pytest.fixture
def account():
    return User.objects.create_user(EMAIL, password=PASSWORD)


def url(name):
    return reverse(f"accounts:{name}")


def login(client):
    return client.post(url("login"), {"username": EMAIL, "password": PASSWORD})


def enroll(client, account):
    client.force_login(account)
    response = client.post(url("mfa_setup"), {"password": PASSWORD})
    assert response.url == url("mfa_confirm")
    response = client.get(response.url)
    assert response.status_code == 200
    assert "no-store" in response["Cache-Control"]
    assert 'data:image/svg+xml;base64,' in response.content.decode()
    seed = response.context["seed"]
    assert seed not in str(client.session[mfa.PENDING])
    result = client.post(url("mfa_confirm"), {"code": pyotp.TOTP(seed).now()})
    assert result.status_code == 200
    assert len(result.context["codes"]) == 8
    account.refresh_from_db()
    return seed, result.context["codes"]


def test_enrollment_secret_recovery_and_mfa_login(client, account):
    seed, codes = enroll(client, account)
    device = MFADevice.objects.get(user=account)
    assert seed not in device.encrypted_seed
    assert mfa.decrypt_seed(account, device.encrypted_seed) == seed
    assert device.last_timecode >= 0
    assert MFARecoveryCode.objects.filter(device=device, used_at__isnull=True).count() == 8
    stored = set(device.recovery_codes.values_list("digest", flat=True))
    assert stored == {mfa.recovery_digest(code) for code in codes}
    assert not stored.intersection(codes)
    assert mfa.PENDING not in client.session
    assert client.get(url("home")).status_code == 200
    assert client.get(url("mfa_confirm")).url == url("mfa_setup")

    client.post(url("logout"))
    assert login(client).url == url("mfa_challenge")
    account.refresh_from_db()
    assert account.completed_login_at is None
    assert client.get(url("home")).url == url("mfa_challenge")
    # Enrollment consumed the current code. Use the actual accepted step,
    # not a wall-clock guess that could cross an interval during CI.
    consumed = pyotp.TOTP(seed).generate_otp(device.last_timecode)
    assert client.post(url("mfa_challenge"), {"code": consumed}).status_code == 200
    assert client.get(url("home")).url == url("mfa_challenge")
    next_step = device.last_timecode + 1
    future = timezone.now() + timedelta(seconds=30)
    with patch("accounts.mfa.timezone.now", return_value=future):
        response = client.post(
            url("mfa_challenge"), {"code": pyotp.TOTP(seed).generate_otp(next_step)}
        )
        assert response.url == url("home")
        account.refresh_from_db()
        assert account.completed_login_at == future
        assert client.get(url("home")).status_code == 200


def test_recovery_once_and_other_sessions_revoked(client, account):
    _, codes = enroll(client, account)
    previous = Client()
    previous.force_login(account)
    previous_hash = previous.session[HASH_SESSION_KEY]
    assert previous.get(url("home")).url == url("mfa_challenge")
    client.post(url("logout"))
    assert login(client).url == url("mfa_challenge")
    assert client.post(url("mfa_challenge"), {"code": codes[0]}).url == url("home")
    assert client.get(url("home")).status_code == 200
    account.refresh_from_db()
    assert previous_hash != account.get_session_auth_hash()
    assert previous.get(url("home")).url.startswith(url("login"))
    assert MFARecoveryCode.objects.filter(used_at__isnull=False).count() == 1
    client.post(url("logout"))
    login(client)
    assert client.post(url("mfa_challenge"), {"code": codes[0]}).status_code == 200
    assert client.get(url("home")).url == url("mfa_challenge")


def test_replacement_and_explicit_revocation(client, account):
    old_seed, old_codes = enroll(client, account)
    stale = Client()
    stale.force_login(account)
    assert client.post(
        url("mfa_revoke_sessions"), {"password": PASSWORD}
    ).status_code == 200
    assert stale.get(url("home")).url.startswith(url("login"))
    assert client.get(url("home")).status_code == 200

    assert client.post(url("mfa_setup"), {"password": PASSWORD}).url == url("mfa_confirm")
    new_seed = client.get(url("mfa_confirm")).context["seed"]
    assert new_seed != old_seed
    device = MFADevice.objects.get(user=account)
    assert mfa.decrypt_seed(account, device.encrypted_seed) == old_seed
    response = client.post(url("mfa_confirm"), {"code": pyotp.TOTP(new_seed).now()})
    assert response.status_code == 200
    assert len(response.context["codes"]) == 8
    assert not MFARecoveryCode.objects.filter(digest=mfa.recovery_digest(old_codes[0])).exists()
    device.refresh_from_db()
    assert mfa.decrypt_seed(account, device.encrypted_seed) == new_seed


def test_requires_password_and_rejects_pending_after_session_epoch_change(client, account):
    client.force_login(account)
    assert client.post(url("mfa_setup"), {"password": "wrong"}).status_code == 200
    assert mfa.PENDING not in client.session
    assert client.post(url("mfa_setup"), {"password": PASSWORD}).url == url("mfa_confirm")
    User.objects.filter(pk=account.pk).update(mfa_epoch=1)
    assert client.get(url("mfa_confirm")).url.startswith(url("login"))
    assert not MFADevice.objects.exists()


def test_enrollment_expires_and_cannot_cross_accounts(client, account):
    client.force_login(account)
    client.post(url("mfa_setup"), {"password": PASSWORD})
    pending = client.session[mfa.PENDING]
    another = User.objects.create_user("other-mfa@example.invalid", password=PASSWORD)
    other = Client()
    other.force_login(another)
    session = other.session
    session[mfa.PENDING] = pending
    session.save()
    assert other.get(url("mfa_confirm")).url == url("mfa_setup")
    with patch.object(mfa, "ENROLLMENT_SECONDS", -1):
        assert client.get(url("mfa_confirm")).url == url("mfa_setup")
    assert not MFADevice.objects.exists()


def test_privileged_permission_cannot_use_unverified_session(client, account):
    DirectPermissionGrant.objects.create(user=account, permission=PermissionCode.MEMBERS_MANAGE)
    assert login(client).url == url("mfa_setup")
    response = client.get(url("home"))
    assert response.url == url("mfa_setup")
    ctx = AccessContext(
        user_id=account.pk, active_membership=True, mfa_verified=True,
        resource="members", object_id="42", object_allowed=True,
    )
    assert not allows_request(
        response.wsgi_request, PermissionCode.MEMBERS_MANAGE, context=ctx
    )
    enroll(client, account)
    response = client.get(url("home"))
    assert allows_request(response.wsgi_request, PermissionCode.MEMBERS_MANAGE, context=ctx)
    assert not allows_request(response.wsgi_request, PermissionCode.MEMBERS_EXPORT, context=replace(ctx, resource="", object_id="", object_allowed=False))


def test_read_only_member_permission_does_not_require_mfa(client, account):
    DirectPermissionGrant.objects.create(user=account, permission=PermissionCode.MEMBERS_READ)
    assert not mfa.requires_mfa(account)
    assert login(client).url == url("home")
    assert client.get(url("home")).status_code == 200


def test_staff_password_only_must_enroll(client):
    admin = User.objects.create_superuser("mfa-admin@example.invalid", password=PASSWORD)
    client.force_login(admin)
    assert client.get(url("home")).url == url("mfa_setup")
    assert client.get(url("mfa_challenge")).url == url("mfa_setup")


def test_mfa_csrf_and_throttle(account):
    client = Client(enforce_csrf_checks=True)
    client.force_login(account)
    assert client.post(url("mfa_setup"), {"password": PASSWORD}).status_code == 403
    response = client.get(url("mfa_setup"))
    assert response["Referrer-Policy"] == "same-origin"
    token = client.cookies["csrftoken"].value
    data = {"password": "wrong", "csrfmiddlewaretoken": token}
    with patch.dict(LIMITS, {"mfa": Limit(300, 30, 20, 1)}):
        assert client.post(url("mfa_setup"), data, HTTP_ORIGIN="http://testserver").status_code == 200
        assert client.post(url("mfa_setup"), data, HTTP_ORIGIN="http://testserver").status_code == 429
    assert not MFADevice.objects.exists()


def test_recent_verification_required_for_rotation(client, account):
    enroll(client, account)
    session = client.session
    marker = session[mfa.MARKER]
    marker["at"] -= mfa.RECENT_SECONDS + 1
    session[mfa.MARKER] = marker
    session.save()
    assert client.get(url("home")).status_code == 200
    assert client.get(url("mfa_setup")).url == url("mfa_challenge")
    assert client.post(
        url("mfa_revoke_sessions"), {"password": PASSWORD}
    ).status_code == 403


def test_mfa_preserves_internal_next_and_rejects_external_target(client, account):
    _, codes = enroll(client, account)
    client.post(url("logout"))
    target = url("security") + "?source=dashboard"
    assert client.post(url("login"), {
        "username": EMAIL, "password": PASSWORD, "next": target,
    }).url == url("mfa_challenge")
    # Visiting the dashboard during the challenge must not replace the target.
    assert client.get(url("home")).url == url("mfa_challenge")
    assert client.post(url("mfa_challenge"), {"code": codes[0]}).url == target
    assert client.get(target).status_code == 200
    assert "club_mfa_return_to" not in client.session
    client.post(url("logout"))
    assert client.post(url("login"), {
        "username": EMAIL, "password": PASSWORD, "next": "//attacker.invalid/redirect",
    }).url == url("mfa_challenge")
    assert client.post(url("mfa_challenge"), {"code": codes[1]}).url == url("home")


def test_initial_enrollment_preserves_safe_destination(client, account):
    account.is_staff = True
    account.save(update_fields=["is_staff"])
    target = url("profile")
    assert client.post(url("login"), {
        "username": EMAIL, "password": PASSWORD, "next": target,
    }).url == url("mfa_setup")
    assert client.post(url("mfa_setup"), {"password": PASSWORD}).url == url("mfa_confirm")
    seed = client.get(url("mfa_confirm")).context["seed"]
    response = client.post(url("mfa_confirm"), {"code": pyotp.TOTP(seed).now()})
    assert response.status_code == 200
    assert len(response.context["codes"]) == 8
    assert response.context["continue_url"] == target
    assert client.get(target).status_code == 200


def test_mfa_account_identity_and_separate_actions(client, account):
    anonymous = client.get(url("login")).content.decode()
    assert 'class="account-identity"' not in anonymous
    account.first_name = "MFA"
    account.last_name = "Testkonto"
    account.save(update_fields=["first_name", "last_name"])
    client.force_login(account)
    setup = client.get(url("mfa_setup")).content.decode()
    assert "Konto für diese Anmeldung" in setup
    assert "MFA Testkonto" in setup
    assert EMAIL in setup
    assert 'class="account-actions"' in setup
    assert 'form="mfa-factor-form"' in setup
    assert f'action="{url("logout")}"' in setup
    assert setup.count('name="csrfmiddlewaretoken"') == 2

    enroll(client, account)
    client.post(url("logout"))
    assert login(client).url == url("mfa_challenge")
    challenge = client.get(url("mfa_challenge"))
    html = challenge.content.decode()
    assert challenge.status_code == 200
    assert "MFA Testkonto" in html
    assert EMAIL in html
    assert 'class="account-confirm"' in html
    assert 'class="account-logout"' in html
    assert 'data-portal-icon="check-circle"' in html
    assert 'data-portal-icon="logout"' in html
    assert 'aria-label="Kontonavigation"' not in html
    assert html.count('name="csrfmiddlewaretoken"') == 2
    assert client.get(url("home")).url == url("mfa_challenge")
    client.post(url("logout"))
    assert client.get(url("home")).url.startswith(url("login"))


def test_explicit_step_up_destination_is_local_and_survives_invalid_code(client, account):
    _, codes = enroll(client, account)
    target = url("security") + "?source=step-up#factor"
    assert client.get(url("mfa_challenge"), {"next": target}).status_code == 200
    assert client.post(url("mfa_challenge"), {"code": "invalid"}).status_code == 200
    response = client.post(url("mfa_challenge"), {"code": codes[0], "next": "//attacker.invalid/"})
    assert response.url == target
    assert "club_mfa_return_to" not in client.session
    assert client.get(url("mfa_challenge"), {"next": "//attacker.invalid/redirect"}).status_code == 200
    assert client.post(url("mfa_challenge"), {"code": codes[1]}).url == url("home")
