"""One bounded execution; suitable for an external lightweight timer."""
from uuid import UUID

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from notifications import mail, outbox
from notifications.models import OutboxMessage


class Command(BaseCommand):
    help = "Lokale Mailwarteschlange abarbeiten oder Status anzeigen (keine echten Empfänger)."

    def add_arguments(self, parser):
        group = parser.add_mutually_exclusive_group()
        group.add_argument("--status", action="store_true")
        group.add_argument("--retry", type=UUID)

    def handle(self, *args, **options):
        if not mail.transport_ready():
            raise CommandError("Mailtransport nicht freigegeben.")
        try:
            if options["status"]:
                for state, count in sorted(outbox.status().items()):
                    self.stdout.write(f"{state}: {count}")
                for job in OutboxMessage.objects.filter(state__in=["dead", "uncertain"]).order_by("-updated_at")[:20]:
                    self.stdout.write(f"{job.pk} {job.state} {job.error_code}")
                return
            if options["retry"]:
                outbox.retry_dead(options["retry"])
                self.stdout.write("Wiederholung vorgemerkt.")
                return
            counts = outbox.run_batch()
        except ValidationError as error:
            raise CommandError("Mailwarteschlange nicht verfügbar oder Auftrag nicht wiederholbar.") from error
        self.stdout.write("Mailwarteschlange: " + (", ".join(f"{key}={value}" for key, value in sorted(counts.items())) or "keine fälligen Aufträge"))
