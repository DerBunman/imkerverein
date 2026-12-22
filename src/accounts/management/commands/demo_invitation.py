"""Development-only synthetic invitation delivery; never use real addresses."""
import os

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.views.decorators.debug import sensitive_variables

from accounts import invitations
from accounts.models import User
from notifications.quarantine import restore_quarantine_active


def local_delivery_allowed():
    db = settings.DATABASES["default"]
    return (
        settings.SETTINGS_MODULE == "config.settings_dev"
        and os.environ.get("IMKERVEREIN_LOCAL_DEVELOPMENT") == "1"
        and settings.DEBUG
        and db["HOST"] == "db"
        and db["NAME"] == "imkerverein_dev"
        and db["USER"] == "imkerverein_dev"
        and settings.EMAIL_BACKEND == "notifications.mail.GuardedMailpitBackend"
        and settings.EMAIL_HOST == "mailpit"
        and settings.EMAIL_PORT == 1025
    )


class Command(BaseCommand):
    help = "Send a synthetic invitation to local Mailpit; no production issuance."

    def add_arguments(self, parser):
        parser.add_argument("email")
        parser.add_argument("--port", type=int, default=8000)

    @sensitive_variables("token", "link")
    def handle(self, *args, **options):
        if not local_delivery_allowed():
            raise CommandError("Only the isolated local development stack is allowed.")
        email = User.objects.normalize_email(options["email"])
        port = options["port"]
        if not email.endswith("@example.invalid") or not 1024 <= port <= 65535:
            raise CommandError("Use a synthetic @example.invalid address and a valid local port.")
        try:
            # Issuance also revokes any previous invitation. Leave it intact
            # while blocked, then recheck before the separate SMTP submission.
            with transaction.atomic():
                if restore_quarantine_active(lock=True):
                    raise CommandError("Mailversand gesperrt.")
                invitation, token = invitations.issue(email)
        except (invitations.InvitationUnavailable, ValidationError, IntegrityError):
            raise CommandError("Invitation not issued; address unavailable or invalid.") from None
        link = f"http://127.0.0.1:{port}" + reverse(
            "accounts:invitation_link", kwargs={"token": token},
        )
        try:
            with transaction.atomic():
                if restore_quarantine_active(lock=True):
                    raise CommandError("Mailversand gesperrt.")
                delivered = send_mail(
                    f"Einladung – {settings.CLUB_NAME}",
                    "Du kannst dein Testkonto mit diesem 48 Stunden gültigen Link anlegen:\n\n"
                    f"{link}\n\n"
                    "Falls du keine Einladung erwartet hast, ignoriere die Nachricht.",
                    settings.DEFAULT_FROM_EMAIL,
                    [email],
                )
            if delivered != 1:
                raise RuntimeError("Mail not delivered.")
        except Exception:
            invitations.revoke(invitation.pk)
            raise CommandError("Mailpit delivery failed; invitation revoked.") from None
        self.stdout.write(self.style.SUCCESS("Einladung an Mailpit übergeben (48 Stunden gültig)."))
