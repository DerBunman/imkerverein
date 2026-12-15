from datetime import datetime, timezone
from unittest.mock import patch

import pytest
from django.test import Client, override_settings
from django.urls import reverse

from accounts.models import AuthRateBucket
from accounts.rate_limits import LIMITS

pytestmark = pytest.mark.django_db


@pytest.fixture
def enabled():
    with override_settings(
        CONTACT_FORM_ENABLED=True,
        CONTACT_RECIPIENT="kontakt@example.invalid",
        DEFAULT_FROM_EMAIL="dev@example.invalid",
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    ):
        yield reverse("website:contact_form")


def payload(**changes):
    return {"name": "Testperson", "email": "visitor@example.invalid",
            "subject": "Test", "message": "Synthetische Anfrage", "website": "", **changes}


def test_disabled_and_unsafe_recipient(enabled, mailoutbox):
    with override_settings(CONTACT_FORM_ENABLED=False):
        assert Client().get(enabled).status_code == 404
        assert Client().post(enabled, payload()).status_code == 404
    with override_settings(CONTACT_RECIPIENT="real@example.com"):
        assert Client().get(enabled).status_code == 404
        assert Client().post(enabled, payload()).status_code == 404
    assert not mailoutbox


def test_public_form_csrf_and_fixed_recipient(enabled, mailoutbox):
    client = Client(enforce_csrf_checks=True)
    assert enabled.encode() in client.get(reverse("website:home")).content
    assert client.get(enabled).status_code == 200
    assert client.post(enabled, payload()).status_code == 403
    token = client.cookies["csrftoken"].value
    data = payload(to="other@example.invalid", from_email="forged@example.invalid")
    response = client.post(enabled, {**data, "csrfmiddlewaretoken": token})
    assert response.status_code == 302
    assert response.url == enabled
    assert len(mailoutbox) == 1
    message = mailoutbox[0]
    assert message.to == ["kontakt@example.invalid"]
    assert message.from_email == "dev@example.invalid"
    assert message.reply_to == ["visitor@example.invalid"]
    assert "Synthetische Anfrage" in message.body
    assert "Deine Testnachricht wurde entgegengenommen" in client.get(response.url).content.decode()
    assert "Deine Testnachricht wurde entgegengenommen" not in client.get(enabled + "?sent=1").content.decode()
    assert len(mailoutbox) == 1


@pytest.fixture(autouse=True)
def fixed_rate_window():
    with patch("accounts.rate_limits.timezone.now", return_value=datetime(2026, 12, 15, 12, tzinfo=timezone.utc)):
        yield


def test_honeypot_invalid_and_rate_limit(enabled, mailoutbox):
    client = Client()
    assert client.post(enabled, payload(website="spam")).status_code == 302
    assert client.post(enabled, payload(email="not-an-email")).status_code == 400
    assert client.post(enabled, payload(message="x" * 4001)).status_code == 400
    assert client.post(enabled, payload()).status_code == 302
    assert client.post(enabled, payload()).status_code == 302
    assert LIMITS["contact"].source == 5
    response = client.post(enabled, payload())
    assert response.status_code == 429
    assert int(response["Retry-After"]) > 0
    assert len(mailoutbox) == 2
    assert not AuthRateBucket.objects.filter(action="contact", key="127.0.0.1").exists()


def test_mail_failure_does_not_claim_success(enabled, mailoutbox):
    with patch("website.contact.EmailMessage.send", side_effect=OSError):
        response = Client().post(enabled, payload())
    assert response.status_code == 503
    assert not mailoutbox


def test_request_size_limit(enabled, mailoutbox):
    response = Client().post(enabled, payload(message="x" * 33000))
    assert response.status_code == 413
    assert not mailoutbox


def test_global_rate_limit_across_sources(enabled, mailoutbox):
    client = Client()
    for i in range(LIMITS["contact"].total):
        assert client.post(enabled, payload(), REMOTE_ADDR=f"192.0.2.{i + 1}").status_code == 302
    response = client.post(enabled, payload(), REMOTE_ADDR="192.0.2.200")
    assert response.status_code == 429
    assert len(mailoutbox) == LIMITS["contact"].total
