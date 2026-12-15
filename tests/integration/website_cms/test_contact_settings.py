from unittest.mock import patch
from uuid import uuid4

import pytest
from django.core.exceptions import ValidationError
from django.test import Client, override_settings
from django.urls import reverse

from accounts.permissions import PermissionCode
from notifications import mail, outbox
from notifications.models import ContactSettings, ContactSettingsAudit

from .helpers import account

pytestmark = pytest.mark.django_db

CODE = PermissionCode.WEBSITE_MANAGE_CONTACT


def data(**changes):
    return {"enabled": "on", "recipients": "a@example.invalid\nb@example.invalid",
            "confirmation": "Nachricht angenommen.", "expected": 0, **changes}


def test_contact_settings_permissions(local_cms):
    url = reverse("website:contact_settings")
    _, manager = account("contact-manager", CODE)
    _, editor = account("contact-editor", PermissionCode.CONTENT_EDIT)
    _, unverified = account("contact-unverified", CODE, verified=False)
    _, scoped = account("contact-scoped", CODE, scope=("website", "contact"))
    for client in (Client(), editor, unverified, scoped):
        assert client.get(url).status_code == 403
        assert client.post(url, data()).status_code == 403
    assert manager.get(url).status_code == 200
    assert url.encode() in manager.get(reverse("accounts:home")).content
    strict = Client(enforce_csrf_checks=True)
    strict.cookies = manager.cookies
    assert strict.post(url, data()).status_code == 403
    with patch("accounts.role_admin.local_enabled", return_value=False):
        assert manager.get(url).status_code == 403


def test_contact_settings_validation_audit_and_delivery(local_cms, mailoutbox):
    actor, client = account("contact-config", CODE)
    url = reverse("website:contact_settings")
    public = reverse("website:contact_form")
    for invalid in ("real@example.com", "a@example.invalid\nA@example.invalid", ""):
        assert client.post(url, data(recipients=invalid)).status_code == 400
    assert not ContactSettings.objects.exists()
    assert client.post(url, data()).status_code == 302
    config = ContactSettings.objects.get()
    assert config.revision == 1
    assert config.recipients == ["a@example.invalid", "b@example.invalid"]
    audit = ContactSettingsAudit.objects.get()
    assert audit.actor_id == actor.pk and audit.recipient_count == 2
    assert client.post(url, data(confirmation="Veraltet")).status_code == 400
    visitor = Client()
    response = visitor.get(public)
    assert response.status_code == 200
    assert b"a@example.invalid" not in response.content
    assert visitor.post(public, {
        "submission_id": str(uuid4()), "email": "visitor@example.invalid", "message": "<script>Test</script>",
        "to": "forged@example.invalid",
    }).status_code == 302
    assert not mailoutbox
    assert outbox.run_batch() == {"sent": 1}
    message = mailoutbox[0]
    assert message.to == [] and message.bcc == config.recipients
    assert message.reply_to == ["visitor@example.invalid"]
    assert "<script>Test</script>" in message.body
    assert "&lt;script&gt;Test&lt;/script&gt;" in message.alternatives[0].content
    assert "Nachricht angenommen." in visitor.get(public).content.decode()
    assert client.post(url, data(enabled="", recipients="", expected=1)).status_code == 302
    assert visitor.get(public).status_code == 404
    assert ContactSettingsAudit.objects.count() == 2


def test_central_mail_templates_and_transport_guard(mailoutbox):
    for kind in ("application", "invitation"):
        message = mail.message_for(kind, ["member@example.invalid"], {"path": "/test/token/"})
        assert "https://testserver/test/token/" in message.body
        assert len(message.alternatives) == 1
    login = reverse("accounts:login")
    reminder = mail.message_for("reminder", ["member@example.invalid"], {"path": login})
    assert f"https://testserver{login}" in reminder.body
    for target in ("https://elsewhere.invalid/", "//elsewhere.invalid/", "/bad\\path"):
        with pytest.raises(ValidationError):
            mail.canonical_link(target)
    with pytest.raises(ValidationError):
        mail.message_for("reminder", ["member@example.invalid"], {"path": "/test/token/"})
    with pytest.raises(ValidationError):
        mail.message_for("invitation", ["real@example.com"], {"path": "/test/token/"})
    with override_settings(NOTIFICATION_ORIGIN="https://elsewhere.invalid"):
        with pytest.raises(ValidationError):
            mail.canonical_link("/test/token/")
    with override_settings(CONTACT_FORM_TEST_MODE=False):
        assert not mail.deliver("invitation", ["member@example.invalid"], {"path": "/test/token/"})
    assert not mailoutbox
