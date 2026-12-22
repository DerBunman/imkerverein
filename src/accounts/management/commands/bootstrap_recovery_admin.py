"""One-time bootstrap of the first real recovery administrator for pilot operations."""
import getpass

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.views.decorators.debug import sensitive_variables

from accounts import role_admin


class Command(BaseCommand):
    help = "Create the first production-like recovery administrator once."

    def add_arguments(self, parser):
        parser.add_argument("email")

    @sensitive_variables("password", "confirmation")
    def handle(self, *args, **options):
        if not role_admin.production_operations_enabled():
            raise CommandError(
                "Nur mit ausdrücklich aktiviertem Produktionsbetrieb und realer Datenbank zulässig."
            )
        email = options["email"].strip().lower()
        password = getpass.getpass("Passwort für den Recovery-Administrator: ")
        confirmation = getpass.getpass("Passwort wiederholen: ")
        if password != confirmation:
            raise CommandError("Die Passwörter stimmen nicht überein.")
        try:
            role_admin.bootstrap_production(email, password)
        except (PermissionDenied, ValidationError):
            raise CommandError(
                "Bootstrap verweigert: Instanz bereits initialisiert, Konto vorhanden oder Eingaben ungültig."
            ) from None
        self.stdout.write(self.style.SUCCESS(
            "Recovery-Administration eingerichtet. Jetzt anmelden und MFA unter "
            "/konto/mfa/einrichten/ einrichten."
        ))
