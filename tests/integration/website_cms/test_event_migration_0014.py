from datetime import timedelta

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.recorder import MigrationRecorder
from django.test import TransactionTestCase
from django.utils import timezone

TARGET = ("events", "0014_remove_eventreminder_event_reminder_once_and_more")
PREVIOUS = ("events", "0013_eventreminder_event_reminder_enabled_and_more")
LATEST = ("events", "0016_history_scope")


def migrate(target):
    executor = MigrationExecutor(connection)
    executor.migrate([target])
    return executor.loader.project_state([target]).apps


def column_exists(table, column):
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT EXISTS (
                SELECT FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = %s AND column_name = %s
            )
        """, [table, column])
        return cursor.fetchone() == (True,)


def history_function_exists():
    with connection.cursor() as cursor:
        cursor.execute("SELECT to_regprocedure('events_history_scope(uuid, text, integer)') IS NOT NULL")
        return cursor.fetchone() == (True,)


def applied(app, name):
    return MigrationRecorder(connection).migration_qs.filter(app=app, name=name).exists()


class ReminderVersionMigrationTests(TransactionTestCase):
    def test_reverse_0014_is_blocked_fail_closed(self):
        self.assertEqual(connection.vendor, "postgresql")
        try:
            apps = migrate(TARGET)
            start = timezone.now()
            event = apps.get_model("events", "Event").objects.create(
                title="Migration", capacity=1, audience="public", starts_at=start,
                ends_at=start + timedelta(hours=1), reminder_version=2,
            )
            # Reversing would drop reminder_version history and can violate the
            # restored three-column unique constraint; it must fail closed.
            with self.assertRaises(RuntimeError):
                migrate(PREVIOUS)
            event.refresh_from_db()
            self.assertEqual(event.reminder_version, 2)
        finally:
            migrate(LATEST)

    def test_reverse_to_0013_from_latest_leaves_schema_and_data_intact(self):
        self.assertEqual(connection.vendor, "postgresql")
        try:
            apps = migrate(LATEST)
            start = timezone.now()
            event = apps.get_model("events", "Event").objects.create(
                title="Rückmigration", capacity=1, audience="public", starts_at=start,
                ends_at=start + timedelta(hours=1), reminder_version=2,
            )
            with self.assertRaises(RuntimeError):
                migrate(PREVIOUS)
            event.refresh_from_db()
            self.assertEqual(event.reminder_version, 2)
            self.assertTrue(column_exists("events_event", "reminder_version"))
            self.assertTrue(column_exists("events_eventnoticebatchitem", "deferred_at"))
            self.assertTrue(history_function_exists())
            self.assertTrue(applied("events", "0016_history_scope"))
            self.assertTrue(applied("events", "0015_eventnoticebatchitem_deferred"))
            self.assertTrue(applied("events", "0014_remove_eventreminder_event_reminder_once_and_more"))
        finally:
            migrate(LATEST)

    def test_empty_calendar_can_rollback_to_0013_and_forward_again(self):
        self.assertEqual(connection.vendor, "postgresql")
        try:
            apps = migrate(LATEST)
            self.assertFalse(apps.get_model("events", "Event").objects.exists())
            migrate(PREVIOUS)
            self.assertFalse(column_exists("events_event", "reminder_version"))
            self.assertFalse(column_exists("events_eventnoticebatchitem", "deferred_at"))
            self.assertFalse(history_function_exists())
        finally:
            migrate(LATEST)
        self.assertTrue(column_exists("events_event", "reminder_version"))
        self.assertTrue(history_function_exists())

    def test_reverse_to_0013_from_0015_with_event_keeps_deferred_at(self):
        self.assertEqual(connection.vendor, "postgresql")
        intermediate = ("events", "0015_eventnoticebatchitem_deferred")
        try:
            migrate(LATEST)
            apps = migrate(intermediate)
            start = timezone.now()
            event = apps.get_model("events", "Event").objects.create(
                title="Zwischenstand", capacity=1, audience="public", starts_at=start,
                ends_at=start + timedelta(hours=1), reminder_version=1,
            )
            with self.assertRaises(RuntimeError):
                migrate(PREVIOUS)
            event.refresh_from_db()
            self.assertEqual(event.reminder_version, 1)
            self.assertTrue(column_exists("events_event", "reminder_version"))
            self.assertTrue(column_exists("events_eventnoticebatchitem", "deferred_at"))
            self.assertTrue(applied("events", "0015_eventnoticebatchitem_deferred"))
            self.assertTrue(applied("events", "0014_remove_eventreminder_event_reminder_once_and_more"))
        finally:
            migrate(LATEST)
