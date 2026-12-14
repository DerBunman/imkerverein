"""One-time local bootstrap of an explicit recovery administrator."""
from django.core.exceptions import PermissionDenied
from django.core.management.base import BaseCommand, CommandError

from accounts import role_admin


class Command(BaseCommand):
    help = "Initialize the local synthetic recovery administrator once."

    def add_arguments(self, parser):
        parser.add_argument("email")

    def handle(self, *args, **options):
        try:
            role_admin.bootstrap_local(options["email"].strip().lower())
        except PermissionDenied:
            raise CommandError(
                "Local bootstrap refused: check isolated environment, active synthetic account, "
                "enrolled MFA and absence of an existing initialization."
            ) from None
        self.stdout.write(self.style.SUCCESS("Lokale Recovery-Administration eingerichtet."))
