import inspect
import os
import subprocess
import sys
import types
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.contrib.auth.models import AnonymousUser
from django.http import HttpResponse
from django.template import Context, Template
from django.template.loader import render_to_string
from django.test import RequestFactory, override_settings
from django.utils import timezone

from accounts import mfa_views
from accounts.forms import ClubPasswordResetForm
from fees import statement_pdf
from notifications import mail
from website import cms
from website.theme import resolve_theme

ROOT = Path(__file__).resolve().parents[2]


def load_settings(extra_environment):
    environment = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": str(ROOT / "src"),
        "DJANGO_SETTINGS_MODULE": "config.settings_test",
        "PYTHONIOENCODING": "utf-8",
        **extra_environment,
    }
    return subprocess.run(
        [
            sys.executable,
            "-c",
            "import config.settings_test as s; "
            "print('\\n'.join((s.CLUB_NAME, s.CLUB_TAGLINE, s.CLUB_HOME_EYEBROW)))",
        ],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def test_club_settings_defaults_and_cms_identity(settings):
    assert settings.CLUB_NAME == "Imkerverein Brohltal"
    assert settings.CLUB_TAGLINE == "Bienen · Natur · Gemeinschaft"
    assert settings.CLUB_HOME_EYEBROW == "Imkern im Brohltal"
    assert cms.DEFAULT_IDENTITY == {
        "name": settings.CLUB_NAME,
        "tagline": settings.CLUB_TAGLINE,
    }


def test_club_settings_load_environment_overrides_and_accept_configured_maximums():
    defaults = load_settings({})
    assert defaults.returncode == 0, defaults.stderr
    assert defaults.stdout.splitlines() == [
        "Imkerverein Brohltal",
        "Bienen · Natur · Gemeinschaft",
        "Imkern im Brohltal",
    ]

    overrides = load_settings({
        "CLUB_NAME": "Synthetischer Verein",
        "CLUB_TAGLINE": "Synthetischer Untertitel",
        "CLUB_HOME_EYEBROW": "Willkommen im Verein",
    })
    assert overrides.returncode == 0, overrides.stderr
    assert overrides.stdout.splitlines() == [
        "Synthetischer Verein",
        "Synthetischer Untertitel",
        "Willkommen im Verein",
    ]

    maximums = load_settings({
        "CLUB_NAME": "x" * 100,
        "CLUB_TAGLINE": "y" * 140,
        "CLUB_HOME_EYEBROW": "z" * 120,
    })
    assert maximums.returncode == 0, maximums.stderr
    assert maximums.stdout.splitlines() == ["x" * 100, "y" * 140, "z" * 120]


@pytest.mark.parametrize(("variable", "value"), [
    ("CLUB_NAME", ""),
    ("CLUB_NAME", "   "),
    ("CLUB_NAME", "x" * 101),
    ("CLUB_NAME", "Zeile\nZweite"),
    ("CLUB_TAGLINE", ""),
    ("CLUB_TAGLINE", "y" * 141),
    ("CLUB_HOME_EYEBROW", ""),
    ("CLUB_HOME_EYEBROW", "z" * 121),
])
def test_club_settings_reject_invalid_values(variable, value):
    result = load_settings({variable: value})
    assert result.returncode != 0
    assert "ImproperlyConfigured" in result.stderr
    assert variable in result.stderr


def render(source):
    return Template(source).render(Context())


def test_club_template_tags_default_and_override():
    assert render("{% load club %}{% club_name %}") == "Imkerverein Brohltal"
    assert render("{% load club %}{% club_tagline %}") == "Bienen · Natur · Gemeinschaft"
    assert render("{% load club %}{% club_home_eyebrow %}") == "Imkern im Brohltal"
    with override_settings(
        CLUB_NAME="Synthetischer Verein",
        CLUB_TAGLINE="Synthetischer Untertitel",
        CLUB_HOME_EYEBROW="Willkommen im Verein",
    ):
        assert render("{% load club %}{% club_name %}") == "Synthetischer Verein"
        assert render("{% load club %}{% club_tagline %}") == "Synthetischer Untertitel"
        assert render("{% load club %}{% club_home_eyebrow %}") == "Willkommen im Verein"


def test_club_template_tags_escape_html_values():
    with override_settings(CLUB_NAME="Verein <Synthetisch> & Co"):
        assert render("{% load club %}{% club_name %}") == "Verein &lt;Synthetisch&gt; &amp; Co"


def test_home_and_account_templates_render_configured_identity():
    request = RequestFactory().get("/")
    request.user = AnonymousUser()
    context = {
        "request": request,
        "site_theme": resolve_theme("a", {"sections": ["hero"], "menu": [], "hero_asset": "none"}),
        "site_name": cms.DEFAULT_IDENTITY["name"],
        "site_tagline": cms.DEFAULT_IDENTITY["tagline"],
        "theme_media": {},
        "site_menu": [],
        "copyright_notice": "© 2026 Synthetisch",
        "license_name": "AGPL-3.0-or-later",
        "home_page": None,
        "public_news": [],
        "published_pages": [],
        "member_application_available": False,
        "contact_form_available": False,
        "local_theme_preview": False,
        "draft_preview": False,
    }
    home = render_to_string("website/home.html", context)
    account = render_to_string("accounts/base.html", context)
    assert '<p class="eyebrow">Imkern im Brohltal</p>' in home
    assert "<title>Konto – Imkerverein Brohltal</title>" in account

    with override_settings(
        CLUB_NAME="Synthetischer Verein",
        CLUB_HOME_EYEBROW="Willkommen im Verein",
    ):
        home = render_to_string("website/home.html", context)
        account = render_to_string("accounts/base.html", context)
    assert '<p class="eyebrow">Willkommen im Verein</p>' in home
    assert "<title>Konto – Synthetischer Verein</title>" in account


@pytest.mark.parametrize(("kind", "extra_context"), [
    ("assessment", {"year": 2027}),
    ("fee_reminder", {}),
    ("annual_decision", {"year": 2027}),
])
def test_notification_mail_uses_club_name(monkeypatch, kind, extra_context):
    monkeypatch.setattr(mail, "transport_ready", lambda: True)
    base_settings = {
        "DEFAULT_FROM_EMAIL": "dev@example.invalid",
        "NOTIFICATION_ORIGIN": "https://testserver",
        "ALLOWED_HOSTS": ["testserver", "localhost"],
    }
    with override_settings(**base_settings):
        message = mail.message_for(
            kind, ["member@example.invalid"], {"path": "/konto/", **extra_context},
        )
    assert "Imkerverein Brohltal" in message.body
    assert "Imkerverein Brohltal" in message.alternatives[0][0]

    with override_settings(**base_settings, CLUB_NAME="Synthetischer Verein"):
        message = mail.message_for(
            kind, ["member@example.invalid"], {"path": "/konto/", **extra_context},
        )
    assert "Synthetischer Verein" in message.body
    assert "Synthetischer Verein" in message.alternatives[0][0]
    assert "Imkerverein Brohltal" not in message.body
    assert "Imkerverein Brohltal" not in message.alternatives[0][0]


def test_notification_mail_keeps_explicit_club_name(monkeypatch):
    monkeypatch.setattr(mail, "transport_ready", lambda: True)
    with override_settings(
        DEFAULT_FROM_EMAIL="dev@example.invalid",
        NOTIFICATION_ORIGIN="https://testserver",
        ALLOWED_HOSTS=["testserver", "localhost"],
    ):
        message = mail.message_for(
            "fee_reminder",
            ["member@example.invalid"],
            {"path": "/konto/", "club_name": "Eigener Name"},
        )
    assert "Eigener Name" in message.body
    assert "Eigener Name" in message.alternatives[0][0]


def test_password_reset_form_renders_club_name(monkeypatch, mailoutbox):
    monkeypatch.setattr("accounts.forms.restore_quarantine_active", lambda lock=False: False)
    monkeypatch.setattr(
        ClubPasswordResetForm,
        "get_users",
        lambda self, email: iter([SimpleNamespace(id=17, pk=17, email=email)]),
    )
    token_generator = SimpleNamespace(make_token=lambda user: "synthetic-token")
    form = ClubPasswordResetForm(data={"email": "member@example.invalid"})
    assert form.is_valid()
    # Exercise the real form/template path without opening a DB transaction.
    form.send_mail = types.MethodType(inspect.unwrap(ClubPasswordResetForm.send_mail), form)

    def send(overrides):
        with override_settings(**overrides):
            form.save(
                domain_override="testserver",
                use_https=True,
                subject_template_name="accounts/password_reset_subject.txt",
                email_template_name="accounts/password_reset_email.txt",
                from_email="dev@example.invalid",
                token_generator=token_generator,
            )
        return mailoutbox[-1]

    message = send({})
    assert message.subject == "Passwort zurücksetzen – Imkerverein Brohltal"
    assert "beim Imkerverein Brohltal wurde" in message.body
    message = send({"CLUB_NAME": "Synthetischer Verein"})
    assert message.subject == "Passwort zurücksetzen – Synthetischer Verein"
    assert "beim Synthetischer Verein wurde" in message.body


def test_password_reset_templates_keep_plain_text_identity():
    with override_settings(CLUB_NAME="Verein & Co"):
        subject = render_to_string("accounts/password_reset_subject.txt", {})
        body = render_to_string("accounts/password_reset_email.txt", {
            "protocol": "https", "domain": "testserver", "uid": "MQ", "token": "synthetic",
        })
    assert subject == "Passwort zurücksetzen – Verein & Co\n"
    assert "beim Verein & Co wurde" in body


def test_statement_pdf_header_uses_club_name(monkeypatch):
    drawn = []
    original = statement_pdf.Canvas.drawString

    def capture(canvas, x, y, text):
        drawn.append(text)
        return original(canvas, x, y, text)

    monkeypatch.setattr(statement_pdf.Canvas, "drawString", capture)
    assessment = SimpleNamespace(
        campaign_id=2027,
        member=SimpleNamespace(display_name="Synthetisch", member_number="SYN-1"),
        schedule=SimpleNamespace(year=2027, version=1),
        due_on=date(2027, 1, 15),
        amount_cents=1000,
        lines=[],
        created_at=timezone.now(),
        colony_revision_id=None,
    )
    instructions = SimpleNamespace(open_cents=0, reference="", bank=None)
    for name in ("Imkerverein Brohltal", "Synthetischer Verein"):
        drawn.clear()
        with override_settings(CLUB_NAME=name):
            content = statement_pdf.document(assessment, None, instructions)
        assert content.startswith(b"%PDF-")
        assert name in drawn


def test_mfa_totp_issuer_uses_club_name(monkeypatch):
    captured = {}

    class FakeTotp:
        def __init__(self, seed):
            captured["seed"] = seed

        def provisioning_uri(self, *, name, issuer_name):
            captured["name"] = name
            captured["issuer"] = issuer_name
            return "otpauth://totp/synthetic"

    class FakeImage:
        def to_string(self):
            return b"<svg/>"

    monkeypatch.setattr(mfa_views.pyotp, "TOTP", FakeTotp)
    monkeypatch.setattr(mfa_views.qrcode, "make", lambda uri, image_factory: FakeImage())
    monkeypatch.setattr(
        mfa_views.mfa,
        "current_account",
        lambda request: SimpleNamespace(email="member@example.invalid"),
    )
    monkeypatch.setattr(mfa_views.mfa, "pending_seed", lambda request, user: "SYNTHETICSEED")
    sentinel = HttpResponse("synthetic")
    monkeypatch.setattr(mfa_views, "render", lambda request, template, context=None: sentinel)
    request = RequestFactory().get("/konto/mfa/bestaetigen/")
    request.user = SimpleNamespace(is_authenticated=True)

    assert mfa_views.confirm(request) is sentinel
    assert captured == {
        "seed": "SYNTHETICSEED",
        "name": "member@example.invalid",
        "issuer": "Imkerverein Brohltal",
    }

    with override_settings(CLUB_NAME="Synthetischer Verein"):
        assert mfa_views.confirm(request) is sentinel
    assert captured == {
        "seed": "SYNTHETICSEED",
        "name": "member@example.invalid",
        "issuer": "Synthetischer Verein",
    }
