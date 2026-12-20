"""Bounded mail execution for the Compose worker and local operator."""
from uuid import UUID

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from accounts import role_admin
from notifications import mail, outbox
from notifications.models import OutboxMessage, RestoreQuarantine
from notifications.quarantine import fence_installed


class Command(BaseCommand):
    help = "Lokale Mailwarteschlange abarbeiten oder Status anzeigen (keine echten Empfänger)."

    def add_arguments(self, parser):
        group = parser.add_mutually_exclusive_group()
        group.add_argument("--status", action="store_true")
        group.add_argument("--retry", type=UUID)
        group.add_argument("--scheduled", action="store_true")
        group.add_argument("--quarantine-restored", action="store_true")
        group.add_argument("--clear-restore-quarantine", action="store_true")
        group.add_argument("--restore-state", action="store_true")
        parser.add_argument("--confirm-reviewed", metavar="ZEITSTEMPEL")

    def handle(self, *args, **options):
        if options["confirm_reviewed"] and not options["clear_restore_quarantine"]:
            raise CommandError("Bestätigung nur zum Aufheben der Restore-Sperre zulässig.")
        if options["scheduled"]:
            return self._scheduled()
        if options["restore_state"] or options["quarantine_restored"] or options["clear_restore_quarantine"]:
            return self._restore(options)
        if not mail.transport_ready():
            raise CommandError("Mailtransport nicht freigegeben.")
        if options["status"]:
            return self._status()
        if outbox.restore_quarantine_active():
            raise CommandError("Mailversand nach Wiederherstellung gesperrt.")
        try:
            if options["retry"]:
                outbox.retry_dead(options["retry"])
                self.stdout.write("Wiederholung vorgemerkt.")
                return
            counts = outbox.run_batch()
        except ValidationError as error:
            raise CommandError("Mailwarteschlange nicht verfügbar oder Auftrag nicht wiederholbar.") from error
        self._report(counts)

    def _restore(self, options):
        if options["restore_state"]:
            if not fence_installed() or not RestoreQuarantine.objects.filter(pk=1).exists():
                raise CommandError("Mail-Sperre unvollständig; Wiederanlauf verweigert.")
            self.stdout.write("blocked" if outbox.restore_quarantine_active() else "open")
            return
        if options["quarantine_restored"]:
            if not role_admin.local_enabled():
                raise CommandError("Nur im isolierten lokalen Restore zulässig.")
            mail_count = outbox.quarantine_restored()
            self.stdout.write(
                "Wiederherstellung gesperrt: Mailaufträge zur Prüfung und automatische "
                f"Mailerzeugung wurden angehalten ({mail_count} Aufträge). "
                "Vor dem Wiederanlauf Status und offene Vorgänge prüfen."
            )
            return
        if options["clear_restore_quarantine"]:
            try:
                outbox.clear_restore_quarantine(reviewed_at=options["confirm_reviewed"])
            except ValidationError as error:
                raise CommandError(error.messages[0]) from error
            self.stdout.write("Restore-Quarantäne aufgehoben; automatische Mailerzeugung wieder aktiv.")
            return

    def _scheduled(self):
        if outbox.restore_quarantine_active():
            return
        from circulars import notifications as circular_notifications
        from equipment import reminders as equipment_reminders
        from events import batches
        from events import reminders as event_reminders
        from fees import notices, reminders
        from members import colony_reminders, lifecycle

        lifecycle.process_due()
        # Production scaffold remains idle until the explicit transport gate.
        # Loan reminders still record their manual obligations without a
        # released mail channel; no message is submitted to SMTP.
        if not mail.transport_ready():
            try:
                equipment_reminders.schedule_due()
            except ValidationError as error:
                raise CommandError("Mailplanung fehlgeschlagen.") from error
            except Exception:
                raise CommandError("Mailworker-Durchlauf fehlgeschlagen.") from None
            return
        try:
            counts = outbox.run_batch()
        except Exception:
            raise CommandError("Mailworker-Durchlauf fehlgeschlagen.") from None
        invalid, failed = self._run_planners((
            colony_reminders.schedule_due, notices.schedule_due, notices.schedule_decisions,
            reminders.schedule_due, event_reminders.schedule_due, batches.schedule_due,
            circular_notifications.materialize_due, equipment_reminders.schedule_due,
        ))
        if failed:
            raise CommandError("Mailworker-Durchlauf fehlgeschlagen.")
        if invalid:
            raise CommandError("Mindestens eine Mailplanung ist fehlgeschlagen.")
        if counts:
            self._report(counts)

    @staticmethod
    def _run_planners(planners):
        invalid = False
        failed = False
        for schedule in planners:
            try:
                schedule()
            except ValidationError:
                # A rejected mail configuration in one module must not
                # prevent another from recording manual obligations.
                invalid = True
            except Exception:
                # An unexpected failure in one planner is isolated from the
                # remaining planners and reported after the full pass.
                failed = True
        return invalid, failed

    def _status(self):
        if outbox.restore_quarantine_active():
            gate = RestoreQuarantine.objects.filter(pk=1).first()
            stamp = gate.set_at.isoformat() if gate and gate.set_at else "unbekannt"
            self.stdout.write(f"Mailversand gesperrt: {stamp}")
        for state, count in sorted(outbox.status().items()):
            self.stdout.write(f"{state}: {count}")
        for job in OutboxMessage.objects.filter(state__in=["dead", "uncertain"]).order_by("-updated_at")[:20]:
            self.stdout.write(f"{job.pk} {job.state} {job.error_code}")

    def _report(self, counts):
        self.stdout.write("Mailwarteschlange: " + (", ".join(f"{key}={value}" for key, value in sorted(counts.items())) or "keine fälligen Aufträge"))
