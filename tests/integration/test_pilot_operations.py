from http import HTTPStatus
from unittest.mock import patch

import pyotp
import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts import mfa, role_admin
from accounts.models import MFADevice, RoleAdministration, RoleAuditEvent, RoleControl, User
from notifications import mail

pytestmark = pytest.mark.django_db

PASSWORD = "Pilot operations passphrase 2026!"


def _production_operations():
    return patch("accounts.role_admin.production_operations_enabled", return_value=True)


def _local_mode_disabled():
    return patch("accounts.role_admin.local_enabled", return_value=False)


def _reset_control():
    RoleControl.objects.update_or_create(pk=1, defaults={"initialized": False})
    RoleAdministration.objects.all().delete()


def _verified_client(user):
    MFADevice.objects.create(user=user, encrypted_seed=mfa.encrypt_seed(user, pyotp.random_base32()))
    client = Client()
    client.force_login(user)
    session = client.session
    session[mfa.MARKER] = {
        "user": user.pk, "epoch": user.mfa_epoch, "at": int(timezone.now().timestamp()),
    }
    session.save()
    return client


def test_bootstrap_recovery_admin_creates_real_admin_once():
    _reset_control()
    with _production_operations(), _local_mode_disabled(), patch(
        "getpass.getpass", side_effect=[PASSWORD, PASSWORD],
    ):
        call_command("bootstrap_recovery_admin", "admin@example.org")
    user = User.objects.get(email="admin@example.org")
    assert RoleAdministration.objects.get(user=user).recovery
    assert RoleControl.objects.get(pk=1).initialized
    assert RoleAuditEvent.objects.filter(actor=user, action="recovery.bootstrap").count() == 1
    with _production_operations(), _local_mode_disabled(), patch(
        "getpass.getpass", side_effect=[PASSWORD, PASSWORD],
    ), pytest.raises(CommandError):
        call_command("bootstrap_recovery_admin", "second@example.org")
    assert not User.objects.filter(email="second@example.org").exists()


def test_bootstrap_recovery_admin_requires_production_operations_and_real_email():
    _reset_control()
    with patch("accounts.role_admin.production_operations_enabled", return_value=False), pytest.raises(CommandError):
        call_command("bootstrap_recovery_admin", "admin@example.org")
    with _production_operations(), _local_mode_disabled(), patch(
        "getpass.getpass", side_effect=[PASSWORD, PASSWORD],
    ), pytest.raises(CommandError):
        call_command("bootstrap_recovery_admin", "admin@example.invalid")
    assert not User.objects.filter(email__endswith="@example.invalid").exists()


def test_real_admin_account_works_in_production_operations():
    _reset_control()
    with _production_operations(), _local_mode_disabled():
        user = role_admin.bootstrap_production("admin@example.org", PASSWORD)
        target = User.objects.create_user("member@example.org", password=PASSWORD)
        MFADevice.objects.create(user=target, encrypted_seed=mfa.encrypt_seed(target, pyotp.random_base32()))
        client = _verified_client(user)
        assert client.get(reverse("accounts:role_admin")).status_code == HTTPStatus.OK
        grant_page = client.get(reverse("accounts:role_grant"))
        assert grant_page.status_code == HTTPStatus.OK
        choices = list(grant_page.context["form"].fields["user"].queryset.values_list("email", flat=True))
        assert "member@example.org" in choices


def test_pilot_mailpit_accepts_real_recipients_only_in_explicit_pilot_mode():
    settings = dict(
        PILOT_MAILPIT_ENABLED=True,
        EMAIL_BACKEND="notifications.mail.GuardedMailpitBackend",
        EMAIL_HOST="mailpit",
        EMAIL_PORT=1025,
        EMAIL_USE_TLS=False,
        EMAIL_USE_SSL=False,
        EMAIL_HOST_USER="",
        EMAIL_HOST_PASSWORD="",
        EMAIL_TIMEOUT=5,
        DEFAULT_FROM_EMAIL="pilot@example.invalid",
        CONTACT_FORM_TEST_MODE=False,
        NOTIFICATION_ORIGIN="https://pilot.example",
        ALLOWED_HOSTS=["pilot.example"],
    )
    with _production_operations(), _local_mode_disabled(), override_settings(**settings):
        assert mail.transport_ready()
        assert mail.address_allowed("member@example.org")
        message = mail.message_for(
            "reminder", ["member@example.org"], {"path": reverse("accounts:login")},
        )
        assert message.to == ["member@example.org"]
    with _production_operations(), _local_mode_disabled(), override_settings(
        **{**settings, "PILOT_MAILPIT_ENABLED": False},
    ):
        assert not mail.transport_ready()
        with pytest.raises(ValidationError):
            mail.message_for("reminder", ["member@example.org"], {"path": reverse("accounts:login")})
    with patch("accounts.role_admin.local_enabled", return_value=True), patch(
        "accounts.role_admin.production_operations_enabled", return_value=False,
    ):
        assert not mail.address_allowed("member@example.org")
