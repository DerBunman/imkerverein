"""Rehearse notification preference migrations including the #48 removal on PostgreSQL."""
import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from accounts.models import User
from notifications.models import NotificationPreference, NotificationPreferenceEvent

PREVIOUS = ("notifications", "0004_mail_fence")
PREFERENCES = ("notifications", "0005_notification_preferences")
REMOVAL = ("notifications", "0006_remove_circulars_preference")


def migrate(*targets):
    MigrationExecutor(connection).migrate(list(targets))


def applied_contains(*targets):
    return set(targets) <= set(MigrationExecutor(connection).loader.applied_migrations)


def columns(table):
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema='public' AND table_name=%s",
            [table],
        )
        return {row[0] for row in cursor.fetchall()}


@pytest.mark.django_db(transaction=True)
def test_notification_preferences_migration_removal_and_reverse_guard():
    assert connection.vendor == "postgresql"
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    try:
        migrate(PREVIOUS)
        user = User.objects.create_user("preference-migration@example.invalid")
        migrate(PREFERENCES)
        assert applied_contains(PREFERENCES)
        assert {"notifications_notificationpreference",
                "notifications_notificationpreferenceevent"} <= set(
            connection.introspection.table_names(),
        )
        old_apps = MigrationExecutor(connection).loader.project_state(PREFERENCES).apps
        OldPreference = old_apps.get_model("notifications", "NotificationPreference")
        OldEvent = old_apps.get_model("notifications", "NotificationPreferenceEvent")
        preference = OldPreference.objects.create(
            user_id=user.pk, events_enabled=True, circulars_enabled=True, revision=1,
        )
        event = OldEvent.objects.create(
            user_id=user.pk, actor_id=user.pk, before={"circulars": True},
            after={"circulars": False, "events": True}, changed_fields=["circulars", "events"],
        )
        # #48 removes only the obsolete opt-in column; users, rows and events stay.
        migrate(REMOVAL)
        assert applied_contains(REMOVAL)
        assert "circulars_enabled" not in columns("notifications_notificationpreference")
        kept = NotificationPreference.objects.get(pk=preference.pk)
        assert kept.user_id == user.pk and kept.events_enabled is True and kept.revision == 1
        assert NotificationPreferenceEvent.objects.filter(pk=event.pk).exists()
        # Reversing re-adds the column with default false; old opt-in values are not reconstructed.
        migrate(PREFERENCES)
        assert applied_contains(PREFERENCES) and not applied_contains(REMOVAL)
        assert "circulars_enabled" in columns("notifications_notificationpreference")
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT circulars_enabled FROM notifications_notificationpreference WHERE id=%s",
                [preference.pk],
            )
            assert cursor.fetchone() == (False,)
        assert NotificationPreferenceEvent.objects.filter(pk=event.pk).exists()
        migrate(REMOVAL)
        assert applied_contains(REMOVAL)
        # The existing 0005 reverse guard still protects preference/audit data.
        # Django unapplies 0006 first, then refuses 0005 and keeps the rows.
        with pytest.raises(RuntimeError, match="notification preferences"):
            migrate(PREVIOUS)
        assert applied_contains(PREFERENCES) and not applied_contains(REMOVAL)
        assert NotificationPreference.objects.filter(pk=preference.pk).exists()
        assert NotificationPreferenceEvent.objects.filter(pk=event.pk).exists()
        event.delete()
        preference.delete()
        migrate(PREVIOUS)
        assert not applied_contains(PREFERENCES)
        assert "notifications_notificationpreference" not in connection.introspection.table_names()
        migrate(REMOVAL)
        assert applied_contains(REMOVAL)
    finally:
        migrate(*latest)


@pytest.mark.django_db(transaction=True)
def test_restore_generation_token_migration_upgrade_and_reverse():
    assert connection.vendor == "postgresql"
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    previous = ("notifications", "0007_restore_generation")
    current = ("notifications", "0008_restore_generation_token")
    try:
        migrate(previous)
        executor = MigrationExecutor(connection)
        old_apps = executor.loader.project_state(previous).apps
        OldGate = old_apps.get_model("notifications", "RestoreQuarantine")
        OldGate.objects.update_or_create(
            pk=1, defaults={"active": True, "generation": 1},
        )
        migrate(current)
        assert "generation_token" in columns("notifications_restorequarantine")
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT generation_token IS NOT NULL FROM notifications_restorequarantine WHERE id=1",
            )
            assert cursor.fetchone() == (True,)
        migrate(previous)
        assert applied_contains(previous) and not applied_contains(current)
        assert "generation_token" not in columns("notifications_restorequarantine")
        migrate(current)
        assert applied_contains(current)
    finally:
        migrate(*latest)


@pytest.mark.django_db(transaction=True)
def test_notification_preference_default_active_migration_preserves_explicit_rows():
    assert connection.vendor == "postgresql"
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    previous = ("notifications", "0009_inapp_notification")
    current = ("notifications", "0010_notification_preference_defaults_active")
    try:
        migrate(previous)
        old_apps = MigrationExecutor(connection).loader.project_state(previous).apps
        OldPreference = old_apps.get_model("notifications", "NotificationPreference")
        user = User.objects.create_user("default-active-migration@example.invalid")
        preference = OldPreference.objects.create(
            user_id=user.pk, events_enabled=False, news_enabled=True, revision=1,
        )
        migrate(current)
        assert applied_contains(current)
        kept = NotificationPreference.objects.get(pk=preference.pk)
        assert kept.events_enabled is False and kept.news_enabled is True
        fresh_user = User.objects.create_user("default-active-new@example.invalid")
        fresh = NotificationPreference.objects.create(user=fresh_user)
        assert fresh.events_enabled is True and fresh.news_enabled is True
        migrate(previous)
        assert not applied_contains(current)
        NotificationPreference.objects.filter(user__in=[user, fresh_user]).delete()
        migrate(current)
        assert applied_contains(current)
    finally:
        migrate(*latest)
