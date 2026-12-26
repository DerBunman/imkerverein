from datetime import timedelta
from logging import LogRecord
from unittest.mock import patch

import pytest
from django.core.exceptions import ValidationError
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.logging import RedactResetPath
from accounts.models import Invitation, User
from accounts.permissions import PermissionCode
from members import applications
from members.models import Member, MembershipApplication, MembershipType
from notifications import outbox
from notifications.models import OutboxMessage

from .helpers import account

# Fixture accounts use force_login; real authentication tests retain Argon2.
pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]

CODE = PermissionCode.MEMBERS_APPLICATIONS


@pytest.fixture
def enabled(settings, mailoutbox):
    settings.MEMBER_APPLICATIONS_ENABLED = True
    settings.DEFAULT_FROM_EMAIL = "dev@example.invalid"
    return mailoutbox


def data(**changes):
    return {"given_names": "Demo", "family_name": "Biene", "email": "visitor@example.invalid", "person_kind": "adult",
            "privacy": "on", "statute_acknowledged": "on", "postal_code": "01234",
            "street": "Teststraße 1", "locality": "Testort", "beekeeping": "planning", **changes}


def submit(client, **changes):
    return client.post(reverse("member_applications:apply"), data(**changes))


def link():
    job = OutboxMessage.objects.get(kind="application")
    return outbox.decode(job)["context"]["path"]


def test_application_submission_delivery_confirmation_and_review(enabled, local_cms):
    _, reviewer = account("app-reviewer", CODE)
    admin = reverse("member_application_admin:index")
    client = Client()
    users_before = User.objects.count()
    form_response = client.get(reverse("member_applications:apply"))
    assert form_response.status_code == 200
    assert "requested_type" not in form_response.context["form"].fields
    assert submit(client, requested_type="HONORARY").status_code == 302
    application = MembershipApplication.objects.get()
    assert application.verified_at is None and application.postal_code == "01234"
    assert application.requested_type_id is None
    assert application.expires_at - application.created_at == timedelta(hours=24)
    assert not enabled
    path = link()
    token = path.rstrip("/").rsplit("/", 1)[-1]
    job = OutboxMessage.objects.get()
    assert token not in job.encrypted_payload and token != application.token_digest
    html = reviewer.get(admin).content.decode()
    assert "visitor@example.invalid" in html and "E-Mail noch nicht bestätigt" in html
    assert "Wartet auf Versand" in html
    assert "Kontaktdaten anzeigen" not in html
    assert outbox.run_batch() == {"sent": 1}
    assert len(enabled) == 1 and enabled[0].to == ["visitor@example.invalid"]
    assert f"https://testserver{path}" in enabled[0].body
    job.refresh_from_db()
    assert not job.encrypted_payload
    assert "Vom Mailserver angenommen" in reviewer.get(admin).content.decode()
    scanner = Client()
    assert scanner.get(path).status_code == 302
    application.refresh_from_db()
    assert application.verified_at is None
    response = client.get(path)
    assert response.status_code == 302
    assert response.url == reverse("member_applications:confirm")
    assert response["Referrer-Policy"] == "no-referrer"
    assert client.get(response.url).status_code == 200
    assert client.post(response.url).status_code == 302
    application.refresh_from_db()
    assert application.verified_at and application.token_digest is None
    assert b"visitor@example.invalid" in reviewer.get(admin).content
    assert b"Best\xc3\xa4tigung nicht verf\xc3\xbcgbar" in scanner.post(response.url).content
    assert User.objects.count() == users_before
    assert not Member.objects.exists() and not Invitation.objects.exists()
    assert outbox.run_batch() == {}


def test_application_validation_rate_limit_and_duplicate(enabled):
    client = Client()
    assert submit(client, email="real@example.com").status_code == 400
    assert submit(client, email="no-privacy@example.invalid", privacy="").status_code == 400
    assert submit(client, email="spam@example.invalid", website="bot").status_code == 302
    assert not MembershipApplication.objects.exists()
    assert submit(client).status_code == 302
    assert submit(client, family_name="Abweichend").status_code == 302
    assert submit(client).status_code == 429
    assert MembershipApplication.objects.count() == OutboxMessage.objects.count() == 1
    assert MembershipApplication.objects.get().family_name == "Biene"
    assert not enabled


def test_application_permission_and_csrf(enabled, local_cms):
    admin = reverse("member_application_admin:index")
    _, manager = account("app-general", PermissionCode.MEMBERS_MANAGE)
    _, unverified = account("app-no-mfa", CODE, verified=False)
    _, scoped = account("app-scoped", CODE, scope=("members", "42"))
    for client in (Client(), manager, unverified, scoped):
        assert client.get(admin).status_code == 403
    _, reviewer = account("app-authorized", CODE)
    assert reviewer.get(admin).status_code == 200
    assert admin.encode() in reviewer.get(reverse("accounts:home")).content
    strict = Client(enforce_csrf_checks=True)
    assert submit(strict).status_code == 403
    assert submit(Client()).status_code == 302
    assert strict.get(link()).status_code == 302
    assert strict.post(reverse("member_applications:confirm")).status_code == 403
    assert MembershipApplication.objects.get().verified_at is None
    with override_settings(MEMBER_APPLICATIONS_ENABLED=False):
        assert Client().get(reverse("member_applications:apply")).status_code == 404
        assert Client().get(link()).status_code == 404


def test_application_rollback_and_stale_delivery(enabled):
    client = Client()
    with patch("notifications.outbox.enqueue_application", side_effect=ValidationError("queue full")):
        assert submit(client).status_code == 503
    assert not MembershipApplication.objects.exists()
    assert not OutboxMessage.objects.exists()
    assert submit(client).status_code == 302
    path = link()
    client.get(path)
    assert client.post(reverse("member_applications:confirm")).status_code == 302
    assert outbox.run_batch() == {"cancelled": 1}
    assert not enabled
    assert OutboxMessage.objects.get().encrypted_payload == ""


def test_application_expired_link_cleanup_and_redaction(enabled):
    client = Client()
    assert submit(client).status_code == 302
    path = link()
    token = path.rstrip("/").rsplit("/", 1)[-1]
    record = LogRecord("django.server", 20, "", 0, "GET %s", (path,), None)
    RedactResetPath().filter(record)
    assert token not in record.getMessage()
    application = MembershipApplication.objects.get()
    MembershipApplication.objects.filter(pk=application.pk).update(
        created_at=timezone.now() - timedelta(days=10),
        expires_at=timezone.now() - timedelta(days=9),
    )
    client.get(path)
    assert b"Best\xc3\xa4tigung nicht verf\xc3\xbcgbar" in client.post(
        reverse("member_applications:confirm")
    ).content
    applications.purge_unverified()
    assert not MembershipApplication.objects.exists()
    assert outbox.run_batch() == {"cancelled": 1}
    assert not enabled


def test_pending_application_mail_failure_visible(enabled, local_cms):
    _, reviewer = account("app-mail-reviewer", CODE)
    assert submit(Client(), street="Synthetische Straße 1").status_code == 302
    OutboxMessage.objects.filter(kind="application").update(state="dead", error_code="connect")
    html = reviewer.get(reverse("member_application_admin:index")).content.decode()
    assert "Versand fehlgeschlagen" in html and "E-Mail noch nicht bestätigt" in html
    assert "Synthetische Straße 1" not in html


def test_public_application_function_in_editor_and_home(enabled, local_cms):
    from website import richtext

    _, editor = account("app-link-editor", PermissionCode.CONTENT_EDIT)
    target = "action:membership-application"
    url = reverse("member_applications:apply")
    assert richtext.valid_target(target)
    assert richtext.target_url(target) == url
    editor_url = reverse("website:editor_targets", kwargs={"key": "home"})
    response = editor.get(editor_url)
    assert response.status_code == 200
    assert [target, "Mitgliedsantrag stellen"] in response.json()["targets"]
    assert url.encode() in Client().get(reverse("website:home")).content
    with override_settings(MEMBER_APPLICATIONS_ENABLED=False):
        assert richtext.target_url(target) is None
        assert target not in {item[0] for item in editor.get(editor_url).json()["targets"]}
        assert url.encode() not in Client().get(reverse("website:home")).content


@pytest.mark.parametrize("expired", [False, True])
def test_application_resend_rotates_token_and_preserves_delivery_history(enabled, local_cms, expired):
    _, board = account("app-resend-board", CODE, PermissionCode.MEMBERS_MANAGE)
    _, reader = account("app-resend-reader", CODE)
    client = Client()
    assert submit(client).status_code == 302
    application = MembershipApplication.objects.get()
    created = application.created_at
    path = link()
    first = OutboxMessage.objects.get()
    admin = reverse("member_application_admin:index")
    resend = reverse("member_application_admin:resend", kwargs={"key": application.pk})
    assert resend.encode() not in board.get(admin).content  # Already queued.
    assert outbox.run_batch() == {"sent": 1}
    if expired:
        MembershipApplication.objects.filter(pk=application.pk).update(
            created_at=created - timedelta(days=2), expires_at=timezone.now() - timedelta(seconds=1),
        )
        application.refresh_from_db()
        created = application.created_at
    assert resend.encode() in board.get(admin).content
    assert resend.encode() not in reader.get(admin).content
    assert reader.post(resend).status_code == 403
    assert board.get(resend).status_code == 405
    assert board.post(resend).status_code == 302
    application.refresh_from_db()
    first.refresh_from_db()
    assert application.created_at == created
    assert timedelta(hours=23) < application.expires_at - timezone.now() <= timedelta(hours=24)
    assert first.state == "sent" and first.encrypted_payload == ""
    current = OutboxMessage.objects.get(dedup_key=outbox.digest(str(application.pk), "application.event"))
    new_path = outbox.decode(current)["context"]["path"]
    assert current.pk != first.pk and new_path != path
    assert board.post(resend).status_code == 302  # Pending: no replacement or duplicate.
    assert OutboxMessage.objects.count() == 2
    assert outbox.run_batch() == {"sent": 1}
    assert len(enabled) == 2
    client.get(path)
    assert b"Best\xc3\xa4tigung nicht verf\xc3\xbcgbar" in client.post(reverse("member_applications:confirm")).content
    client.get(new_path)
    assert client.post(reverse("member_applications:confirm")).status_code == 302
    assert resend.encode() not in board.get(admin).content
    assert board.post(resend).status_code == 302
    assert OutboxMessage.objects.count() == 2
    assert MembershipApplication.objects.count() == 1
    assert not Member.objects.exists() and not Invitation.objects.exists()


def test_application_resend_permissions_and_rollback(enabled, local_cms):
    assert submit(Client()).status_code == 302
    application = MembershipApplication.objects.get()
    path = reverse("member_application_admin:resend", kwargs={"key": application.pk})
    _, manager = account("resend-manager-only", PermissionCode.MEMBERS_MANAGE)
    _, no_mfa = account("resend-no-mfa", CODE, PermissionCode.MEMBERS_MANAGE, verified=False)
    _, scoped = account("resend-scoped", CODE, PermissionCode.MEMBERS_MANAGE, scope=("members", "42"))
    for client in (Client(), manager, no_mfa, scoped):
        assert client.post(path).status_code == 403
    _, board = account("resend-board-rollback", CODE, PermissionCode.MEMBERS_MANAGE)
    board.handler.enforce_csrf_checks = True
    assert board.post(path).status_code == 403
    board.handler.enforce_csrf_checks = False
    assert outbox.run_batch() == {"sent": 1}
    with patch("notifications.outbox.enqueue_application", side_effect=ValidationError("queue full")):
        assert board.post(path).status_code == 302
    current = MembershipApplication.objects.get()
    assert current.token_digest == application.token_digest and current.expires_at == application.expires_at
    assert OutboxMessage.objects.count() == 1



def test_application_intake_fields_and_admission(enabled, local_cms):
    _, board = account("app-intake", CODE, PermissionCode.MEMBERS_MANAGE)
    client = Client()
    assert submit(client, birth_date="1980-03-15", salutation="Herr", mobile="0123456789",
                  beekeeping="keeping", colony_count="5", applicant_message="Synthetische Mitteilung").status_code == 302
    application = MembershipApplication.objects.get()
    assert application.birth_date.isoformat() == "1980-03-15"
    assert application.colony_count == 5 and application.statute_acknowledged is True
    assert application.mobile == "0123456789"
    overview = reverse("member_application_admin:index")
    assert b"Synthetische Mitteilung" not in board.get(overview).content
    assert client.get(link()).status_code == 302
    assert client.post(reverse("member_applications:confirm")).status_code == 302
    url = reverse("member_application_admin:decide", kwargs={"key": application.pk})
    assert b"Synthetische Mitteilung" in board.get(url).content
    assert board.post(url, {
        "outcome": "approved", "membership_type": MembershipType.objects.get(key="ORDINARY").pk,
        "entry_date": timezone.localdate().isoformat(), "decision_date": timezone.localdate().isoformat(),
        "late_entry_exception": "on",
        "late_entry_reason": "Synthetischer Ausnahmegrund",
        "resolution_reference": "Vorstand Test", "confirm": "on",
    }).status_code == 302
    member = Member.objects.get()
    assert member.birth_date == application.birth_date and member.mobile == application.mobile
    assert member.salutation == "Herr" and member.initial_colony_count == 5
    assert member.initial_beekeeping == "keeping" and member.initial_reported_on is not None
    assert member.user_id is None


@pytest.mark.parametrize("changes", [
    {"email": ""}, {"street": ""}, {"statute_acknowledged": ""},
    {"beekeeping": "keeping", "colony_count": ""}, {"beekeeping": "keeping", "colony_count": "-1"},
    {"birth_date": "2999-01-01"},
])
def test_application_intake_required_and_optional_validation(enabled, changes):
    assert submit(Client(), **changes).status_code == 400
    assert not MembershipApplication.objects.exists()


def test_application_intake_without_optional_birth_date(enabled):
    assert submit(Client(), beekeeping="supporting", colony_count="99").status_code == 302
    application = MembershipApplication.objects.get()
    assert application.birth_date is None and application.colony_count is None
