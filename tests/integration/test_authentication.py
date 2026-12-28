import logging
from datetime import datetime, timedelta
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import pytest
from django.conf import settings
from django.contrib.auth.tokens import default_token_generator
from django.contrib.sessions.models import Session
from django.core import mail
from django.test import Client, RequestFactory, override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from accounts.logging import RedactResetPath
from accounts.models import AuthRateBucket, User
from accounts.rate_limits import LIMITS, Limit, retry_after, source_key
from notifications.models import RestoreQuarantine

pytestmark = pytest.mark.django_db

EMAIL = "auth-test@example.invalid"
PASSWORD = "Synthetic only test password 92!"
NEW_PASSWORD = "Another synthetic test password 48!"


@pytest.fixture
def account():
    return User.objects.create_user(EMAIL, password=PASSWORD)


def url(name, **kwargs):
    return reverse(f"accounts:{name}", kwargs=kwargs)


def login(client, email=EMAIL, password=PASSWORD, **extra):
    return client.post(url("login"), {"username": email, "password": password, **extra})


def reset_request(client, email=EMAIL, **extra):
    return client.post(url("password_reset"), {"email": email}, **extra)


def reset_link():
    assert len(mail.outbox) == 1
    link = next(line for line in mail.outbox[0].body.splitlines() if line.startswith("https://"))
    assert urlsplit(link).hostname == "testserver"
    return urlsplit(link).path


def token_path(account, token=None):
    return url(
        "password_reset_confirm",
        uidb64=urlsafe_base64_encode(force_bytes(account.pk)),
        token=token or default_token_generator.make_token(account),
    )


def test_login_logout_and_argon2(client, account):
    assert account.password.startswith("argon2$")
    assert client.get(url("home")).status_code == 302
    response = client.get(url("login"))
    assert response.status_code == 200
    assert "Anmelden" in response.content.decode()
    assert "no-store" in response["Cache-Control"]
    assert login(client, email=EMAIL.upper()).url == url("home")
    assert client.session["_auth_user_id"] == str(account.pk)
    response = client.get(url("home"))
    assert response.status_code == 200
    assert [section.title for section in response.context["dashboard_sections"]] == ["Öffentliche Nachrichten"]
    assert [group["key"] for group in response.context["portal_groups"]] == ["account"]
    assert not response.context["show_cms"]
    assert not response.context["show_internal_news"]
    assert not response.context["show_role_admin"]
    assert client.get(url("logout")).status_code == 405
    assert client.post(url("logout")).url == url("login")
    assert "_auth_user_id" not in client.session
    assert client.get(url("home")).status_code == 302


def test_wrong_inactive_and_unknown_login(client, account):
    response = login(client, password="wrong")
    assert response.status_code == 200
    assert response.context["form"].non_field_errors()
    assert "_auth_user_id" not in client.session
    assert login(client, email="missing@example.invalid").status_code == 200
    account.is_active = False
    account.save(update_fields=["is_active"])
    assert login(client).status_code == 200
    assert "_auth_user_id" not in client.session


def test_redirect_only_to_safe_hosts(client, account):
    assert login(client, next="https://attacker.invalid/").url == url("home")
    client.post(url("logout"))
    assert login(client, next="//attacker.invalid/").url == url("home")



def test_session_expiry_uses_eight_hours_of_inactivity(client, account):
    assert settings.SESSION_COOKIE_AGE == 8 * 60 * 60
    assert settings.SESSION_SAVE_EVERY_REQUEST is True
    assert login(client).status_code == 302
    session_key = client.session.session_key
    first = Session.objects.get(pk=session_key).expire_date
    later = timezone.now() + timedelta(hours=1)
    with patch("django.contrib.sessions.backends.base.timezone.now", return_value=later):
        assert client.get(url("home")).status_code == 200
    second = Session.objects.get(pk=session_key).expire_date
    assert second - first > timedelta(minutes=30)


def test_expired_session_redirects_to_login_with_notice(client, account):
    assert login(client).status_code == 302
    session_key = client.session.session_key
    Session.objects.filter(pk=session_key).delete()
    response = client.get(reverse("member_admin:index") + "?page=2")
    assert response.status_code == 302
    target = urlsplit(response.url)
    assert target.path == url("login")
    assert parse_qs(target.query) == {"next": ["/verwaltung/mitglieder/?page=2"]}
    page = client.get(response.url)
    assert page.status_code == 200
    assert "Deine Sitzung ist abgelaufen. Bitte melde dich erneut an." in page.content.decode()


def test_anonymous_without_session_cookie_stays_forbidden_and_login_is_not_a_loop():
    response = Client().get(reverse("member_admin:index"))
    assert response.status_code == 403
    stale = Client()
    stale.cookies[settings.SESSION_COOKIE_NAME] = "stale-session-key"
    assert stale.get(url("login")).status_code == 200

def test_csrf_required_for_login_logout_and_reset(account):
    client = Client(enforce_csrf_checks=True)
    assert login(client).status_code == 403
    assert reset_request(client).status_code == 403
    client.get(url("login"))
    csrf = client.cookies["csrftoken"].value
    assert login(client, csrfmiddlewaretoken=csrf).status_code == 302
    assert client.post(url("logout")).status_code == 403
    assert client.get(url("home")).status_code == 200
    csrf = client.cookies["csrftoken"].value
    assert client.post(url("logout"), {"csrfmiddlewaretoken": csrf}).status_code == 302


def test_reset_mail_generic_and_canonical(client, account):
    inactive = User.objects.create_user("inactive@example.invalid", password=PASSWORD)
    inactive.is_active = False
    inactive.save(update_fields=["is_active"])
    User.objects.create_user("unusable@example.invalid")
    for email in ("missing@example.invalid", inactive.email, "unusable@example.invalid"):
        response = reset_request(client, email)
        assert response.url == url("password_reset_done")
        assert len(mail.outbox) == 0
    response = reset_request(client)
    assert response.url == url("password_reset_done")
    assert mail.outbox[0].to == [EMAIL]
    assert reset_link().startswith("/konto/passwort-zuruecksetzen/")


def test_reset_during_restore_stays_generic_without_delivery(client, account):
    RestoreQuarantine.objects.update_or_create(pk=1, defaults={"active": True})
    assert reset_request(client).url == url("password_reset_done")
    assert not mail.outbox


def test_reset_success_invalidates_token_and_prior_session(client, account):
    old_session = Client()
    assert login(old_session).status_code == 302
    reset_request(client)
    path = reset_link()
    response = client.get(path)
    assert response.status_code == 302
    assert response.url.endswith("/set-password/")
    assert client.get(response.url).context["validlink"]
    result = client.post(
        response.url, {"new_password1": NEW_PASSWORD, "new_password2": NEW_PASSWORD}
    )
    assert result.url == url("password_reset_complete")
    account.refresh_from_db()
    assert account.check_password(NEW_PASSWORD)
    assert not account.check_password(PASSWORD)
    assert "_auth_user_id" not in client.session
    assert old_session.get(url("home")).status_code == 302
    replay = Client().get(path)
    assert replay.status_code == 200
    assert not replay.context["validlink"]


def test_invalid_expired_and_deactivated_token(client, account):
    invalid = client.get(token_path(account, "invalid-token"))
    assert invalid.status_code == 200
    assert not invalid.context["validlink"]
    with patch.object(default_token_generator, "_now", return_value=datetime.now() - timedelta(hours=1)):
        expired = token_path(account)
    response = client.get(expired)
    assert not response.context["validlink"]
    path = token_path(account)
    account.is_active = False
    account.save(update_fields=["is_active"])
    assert not client.get(path).context["validlink"]


@override_settings(AUTH_RESET_EMAIL_ENABLED=False)
def test_live_mail_disabled(client, account):
    assert reset_request(client).url == url("password_reset_done")
    assert len(mail.outbox) == 0


@override_settings(AUTH_TRUST_PROXY=False)
def test_rate_limit_normalized_identity_and_untrusted_forwarding(client, account):
    with patch.dict(LIMITS, {"login": Limit(300, 30, 20, 2)}):
        assert login(client, password="wrong").status_code == 200
        assert login(client, email=EMAIL.upper(), password="wrong").status_code == 200
        result = client.post(
            url("login"), {"username": EMAIL, "password": PASSWORD},
            HTTP_X_FORWARDED_FOR="203.0.113.1",
        )
    assert result.status_code == 429
    assert 1 <= int(result["Retry-After"]) <= 300
    assert "_auth_user_id" not in client.session
    assert AuthRateBucket.objects.count() == 3
    for key in AuthRateBucket.objects.values_list("key", flat=True):
        assert len(key) == 64
        assert EMAIL not in key


def test_rate_limit_global_cap_and_window_cleanup():
    request = RequestFactory().post("/", REMOTE_ADDR="192.0.2.1")
    with patch.dict(LIMITS, {"reset": Limit(900, 2, 10, 3)}):
        now = timezone.now()
        with patch("accounts.rate_limits.timezone.now", return_value=now):
            assert retry_after(request, "reset", "one@example.invalid") == 0
            assert retry_after(request, "reset", "two@example.invalid") == 0
            count = AuthRateBucket.objects.count()
            assert retry_after(request, "reset", "three@example.invalid") > 0
            assert AuthRateBucket.objects.count() == count
        with patch("accounts.rate_limits.timezone.now", return_value=now + timedelta(days=2)):
            assert retry_after(request, "reset", "three@example.invalid") == 0
            assert AuthRateBucket.objects.count() == 3


@override_settings(AUTH_TRUST_PROXY=True)
def test_proxy_ip_parsing():
    factory = RequestFactory()
    assert source_key(factory.get("/", HTTP_X_FORWARDED_FOR="192.0.2.3")) == "192.0.2.3"
    assert source_key(factory.get("/", HTTP_X_FORWARDED_FOR="192.0.2.3, 192.0.2.4")) == "unknown"


def test_reset_path_log_redaction():
    record = logging.LogRecord(
        "django.server", logging.INFO, "", 0,
        '"GET %s HTTP/1.1" 302', ("/konto/passwort-zuruecksetzen/abc/example-token/",), None,
    )
    assert RedactResetPath().filter(record)
    assert "example-token" not in record.getMessage()
    assert "[redacted]/[redacted]" in record.getMessage()


def test_email_change_path_log_redaction_and_normal_message_unchanged():
    token = "synthetic-email-change-token"
    record = logging.LogRecord(
        "django.server", logging.INFO, "", 0,
        '"GET %s HTTP/1.1" 302', (f"/konto/email-aendern/link/{token}/",), None,
    )
    assert RedactResetPath().filter(record)
    assert token not in record.getMessage()
    assert "/konto/email-aendern/link/[redacted]/" in record.getMessage()

    message = "GET /konto/email-aendern/ HTTP/1.1 200"
    normal = logging.LogRecord("django.server", logging.INFO, "", 0, message, (), None)
    assert RedactResetPath().filter(normal)
    assert normal.getMessage() == message
    assert normal.msg == message


@pytest.mark.parametrize("secure", [False, True])
def test_browser_form_origin_and_referrer_policy(account, secure):
    client = Client(enforce_csrf_checks=True)
    origin = "https://testserver" if secure else "http://testserver"
    response = client.get(url("login"), secure=secure)
    assert response["Referrer-Policy"] == "same-origin"
    assert 'name="referrer"' not in response.content.decode()
    csrf = client.cookies["csrftoken"].value
    data = {"username": EMAIL, "password": PASSWORD, "csrfmiddlewaretoken": csrf}
    for rejected_origin in ("null", "https://attacker.invalid"):
        assert client.post(
            url("login"), data, secure=secure, HTTP_ORIGIN=rejected_origin,
        ).status_code == 403
    assert client.post(url("login"), data, secure=secure, HTTP_ORIGIN=origin).status_code == 302
    response = client.get(url("home"), secure=secure)
    assert response["Referrer-Policy"] == "same-origin"
    csrf = client.cookies["csrftoken"].value
    # HTTPS clients without Origin must still supply a matching Referer.
    if secure:
        assert client.post(url("logout"), {"csrfmiddlewaretoken": csrf}, secure=True).status_code == 403
        assert client.post(
            url("logout"), {"csrfmiddlewaretoken": csrf}, secure=True,
            HTTP_REFERER=origin + url("home"),
        ).status_code == 302
    else:
        assert client.post(
            url("logout"), {"csrfmiddlewaretoken": csrf}, HTTP_ORIGIN=origin,
        ).status_code == 302


def test_reset_form_same_origin_csrf(account):
    client = Client(enforce_csrf_checks=True)
    response = client.get(url("password_reset"), secure=True)
    assert response["Referrer-Policy"] == "same-origin"
    assert 'name="referrer"' not in response.content.decode()
    csrf = client.cookies["csrftoken"].value
    response = client.post(
        url("password_reset"), {"email": EMAIL, "csrfmiddlewaretoken": csrf},
        secure=True, HTTP_ORIGIN="https://testserver",
    )
    assert response.url == url("password_reset_done")
    response = client.get(reset_link(), secure=True)
    confirm = client.get(response.url, secure=True)
    assert confirm["Referrer-Policy"] == "same-origin"
    assert confirm.context["validlink"]
    csrf = client.cookies["csrftoken"].value
    assert client.post(
        response.url,
        {"csrfmiddlewaretoken": csrf, "new_password1": NEW_PASSWORD, "new_password2": NEW_PASSWORD},
        secure=True, HTTP_ORIGIN="https://testserver",
    ).url == url("password_reset_complete")
