"""Central local/test transport; live SMTP is not enabled by this module."""
from smtplib import SMTPException
from urllib.parse import urlsplit

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.mail import EmailMultiAlternatives
from django.core.mail.backends.smtp import EmailBackend
from django.core.validators import validate_email
from django.db import transaction
from django.template.loader import render_to_string
from django.urls import reverse

from accounts import role_admin

from .quarantine import restore_quarantine_active

MAX_RECIPIENTS = 10
MAX_ADDRESS_LENGTH = 254
SUBJECTS = {
    "contact": "Kontaktformular – Imkerverein",
    "application": "E-Mail-Adresse bestätigen – Imkerverein",
    "invitation": "Einladung zum Mitgliederbereich",
    "reminder": "Dein Zugang zum Mitgliederbereich",
    "colony_reminder": "Völkermeldung – Imkerverein",
    "assessment": "Jahresabrechnung – Imkerverein",
    "fee_reminder": "Hinweis zu offenen Jahresbeiträgen – Imkerverein",
    "annual_decision": "Rückmeldung zur Jahresmeldung – Imkerverein",
    "email_change": "Neue E-Mail-Adresse bestätigen",
    "email_change_notice": "Deine Login-Adresse wurde geändert",
    "event_promotion": "Teilnahme an einem Termin bestätigt",
    "event_cancel": "Ein Termin wurde abgesagt",
    "event_change": "Ein Termin wurde geändert",
    "event_confirm": "Teilnahme an einem Termin bestätigt",
    "event_removed": "Abmeldung von einem Termin",
    "event_reminder": "Erinnerung an einen Termin",
    "event_guest": "Anmeldung zu einem Termin bestätigt",
    "event_guest_removed": "Abmeldung von einem Termin",
    "reservation_confirmed": "Deine Gerätereservierung wurde bestätigt",
    "reservation_rejected": "Deine Gerätereservierung wurde abgelehnt",
    "extension_approved": "Deine Verlängerung wurde genehmigt",
    "extension_rejected": "Deine Verlängerung wurde abgelehnt",
    "reservation_cancelled": "Deine Gerätereservierung wurde storniert",
    "loan_issued": "Dein Vereinsgerät wurde ausgegeben",
    "loan_returned": "Deine Geräterückgabe wurde dokumentiert",
    "loan_extension_approved": "Deine Leihverlängerung wurde genehmigt",
    "loan_extension_rejected": "Deine Leihverlängerung wurde abgelehnt",
    "loan_due_soon": "Erinnerung: Dein Vereinsgerät wird bald fällig",
    "loan_overdue": "Erinnerung: Dein Vereinsgerät ist überfällig",
    "circular": "Rundschreiben – Imkerverein",
    "order_pickup_ready": "Deine Bestellung ist abholbereit – Imkerverein",
}

# Guest notices are informational and carry no member-area link.
GUEST_KINDS = frozenset({"event_guest", "event_guest_removed"})


class GuardedMailpitBackend(EmailBackend):
    """Cover even direct Django mail in the only enabled SMTP profile."""

    @transaction.atomic
    def send_messages(self, email_messages):
        if not transport_ready() or restore_quarantine_active(lock=True):
            return 0
        return super().send_messages(email_messages)


def synthetic_address(value):
    if not isinstance(value, str) or len(value) > MAX_ADDRESS_LENGTH or not value.lower().endswith("@example.invalid"):
        return False
    try:
        validate_email(value)
    except ValidationError:
        return False
    return True


def address_allowed(value):
    """Allow synthetic addresses locally and real addresses only in pilot operations."""
    if not isinstance(value, str) or len(value) > MAX_ADDRESS_LENGTH or not value:
        return False
    if role_admin.local_enabled():
        return synthetic_address(value)
    if synthetic_address(value):
        return True
    if not role_admin.production_operations_enabled():
        return False
    try:
        validate_email(value)
    except ValidationError:
        return False
    return True


def valid_recipients(values):
    return (
        isinstance(values, list) and 1 <= len(values) <= MAX_RECIPIENTS
        and all(address_allowed(value) for value in values)
        and len({value.casefold() for value in values}) == len(values)
    )


def transport_ready():
    if not address_allowed(settings.DEFAULT_FROM_EMAIL):
        return False
    if settings.CONTACT_FORM_TEST_MODE:
        db = settings.DATABASES["default"]
        test_name = db.get("TEST", {}).get("NAME")
        return (
            not settings.DEBUG
            and db["ENGINE"] == "django.db.backends.postgresql"
            and isinstance(test_name, str) and test_name.startswith("test_")
            and db["NAME"] == test_name
            and settings.EMAIL_BACKEND == "django.core.mail.backends.locmem.EmailBackend"
        )
    pilot_mailpit = (
        role_admin.production_operations_enabled()
        and getattr(settings, "PILOT_MAILPIT_ENABLED", False)
    )
    return (
        (role_admin.local_enabled() or pilot_mailpit)
        and settings.EMAIL_BACKEND == "notifications.mail.GuardedMailpitBackend"
        and settings.EMAIL_HOST == "mailpit" and settings.EMAIL_PORT == 1025
        and not settings.EMAIL_USE_TLS and not settings.EMAIL_USE_SSL
        and not settings.EMAIL_HOST_USER and not settings.EMAIL_HOST_PASSWORD
        and isinstance(settings.EMAIL_TIMEOUT, (int, float))
        and 0 < settings.EMAIL_TIMEOUT <= 5
    )


def canonical_link(path):
    """Use a configured origin, never an incoming Host/forwarded header."""
    try:
        origin = urlsplit(settings.NOTIFICATION_ORIGIN)
        if not isinstance(path, str):
            raise ValueError
        target = urlsplit(path)
        if (
            origin.username or origin.password or origin.query or origin.fragment
            or origin.path not in ("", "/") or origin.hostname not in settings.ALLOWED_HOSTS
            or not path.startswith("/") or path.startswith("//")
            or target.scheme or target.netloc or target.fragment or "\\" in path
            or any(ord(char) < 33 or ord(char) == 127 for char in path)
        ):
            raise ValueError
        secure = origin.scheme == "https" and origin.port in (None, 443)
        local = (
            origin.scheme == "http" and origin.hostname == "localhost" and origin.port == 8000
            and role_admin.local_enabled()
        )
        if not (secure or local):
            raise ValueError
    except (ValueError, TypeError, AttributeError) as error:
        raise ValidationError("Ungültige kanonische Mail-URL.") from error
    return f"{origin.scheme}://{origin.netloc}{path}"


def message_for(kind, recipients, context, *, reply_to=None):
    if kind not in SUBJECTS or not valid_recipients(recipients) or not transport_ready():
        raise ValidationError("Mailversand nicht freigegeben oder Empfänger ungültig.")
    if kind != "contact" and len(recipients) != 1:
        raise ValidationError("Persönliche Nachrichten benötigen genau einen Empfänger.")
    context = dict(context)
    context.setdefault("club_name", settings.CLUB_NAME)
    if kind != "contact" and kind not in GUEST_KINDS:
        path = context.pop("path", "")
        if kind == "reminder" and path != reverse("accounts:login"):
            raise ValidationError("Anmeldeerinnerung darf nur auf die Anmeldung verweisen.")
        context["url"] = canonical_link(path)
    subject = SUBJECTS[kind]
    if kind == "circular":
        from circulars import notifications as circular_notifications

        subject, body_html, body_text = circular_notifications.mail_content(context)
        context.update({"subject": subject, "body_html": body_html, "body_text": body_text})
    if reply_to:
        if kind != "contact" or len(reply_to) != 1:
            raise ValidationError("Ungültige Antwortadresse.")
        validate_email(reply_to[0])
    # BCC protects other configured recipients from unnecessary disclosure.
    message = EmailMultiAlternatives(
        subject=subject,
        body=render_to_string(f"notifications/{kind}.txt", context),
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=recipients if len(recipients) == 1 else [],
        bcc=recipients if len(recipients) > 1 else [],
        reply_to=reply_to,
    )
    message.attach_alternative(render_to_string(f"notifications/{kind}.html", context), "text/html")
    return message


def deliver(kind, recipients, context, *, reply_to=None):
    """Synchronous local adapter. #47 owns persistent state and retry semantics."""
    try:
        message = message_for(kind, recipients, context, reply_to=reply_to)
        with transaction.atomic():
            return not restore_quarantine_active(lock=True) and message.send() == 1
    except (OSError, SMTPException, ValueError, ValidationError):
        return False
