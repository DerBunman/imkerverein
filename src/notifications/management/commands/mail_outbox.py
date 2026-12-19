"""Bounded mail execution for the Compose worker and local operator."""
from uuid import UUID

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from accounts import role_admin
from notifications import mail, outbox
from notifications.models import OutboxMessage


class Command(BaseCommand):
    help = "Lokale Mailwarteschlange abarbeiten oder Status anzeigen (keine echten Empfänger)."

    def add_arguments(self, parser):
        group = parser.add_mutually_exclusive_group()
        group.add_argument("--status", action="store_true")
        group.add_argument("--retry", type=UUID)
        group.add_argument("--scheduled", action="store_true")
        group.add_argument("--quarantine-restored", action="store_true")

    def handle(self, *args, **options):
        if options["quarantine_restored"]:
            if not role_admin.local_enabled():
                raise CommandError("Nur im isolierten lokalen Restore zulässig.")
            count = outbox.quarantine_restored()
            self.stdout.write(f"Wiederhergestellte Mailaufträge zur Prüfung gesperrt: {count}")
            return
        if options["scheduled"]:
            from events import batches
            from events import reminders as event_reminders
            from fees import notices, reminders
            from members import colony_reminders, lifecycle

            lifecycle.process_due()
            # Production scaffold remains idle until the explicit transport gate.
            if not mail.transport_ready():
                return
            try:
                counts = outbox.run_batch()
                colony_reminders.schedule_due()
                notices.schedule_due()
                notices.schedule_decisions()
                reminders.schedule_due()
                event_reminders.schedule_due()
                batches.schedule_due()
            except Exception:
                raise CommandError("Mailworker-Durchlauf fehlgeschlagen.") from None
            if counts:
                self.stdout.write("Mailwarteschlange: " + ", ".join(f"{key}={value}" for key, value in sorted(counts.items())))
            return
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
