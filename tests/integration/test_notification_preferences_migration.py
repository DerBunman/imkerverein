"""Rehearse notifications.0005 preference migration up/down/guard on PostgreSQL."""
import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from accounts.models import User
from notifications.models import NotificationPreference, NotificationPreferenceEvent

PREVIOUS = ("notifications", "0004_mail_fence")
PREFERENCES = ("notifications", "0005_notification_preferences")


def migrate(*targets):
    MigrationExecutor(connection).migrate(list(targets))


def applied_contains(*targets):
    return set(targets) <= set(MigrationExecutor(connection).loader.applied_migrations)


@pytest.mark.django_db(transaction=True)
def test_notification_preferences_migration_and_reverse_guard():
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
        preference = NotificationPreference.objects.create(
            user=user, events_enabled=True, revision=1,
        )
        event = NotificationPreferenceEvent.objects.create(
            user=user, actor=user, before={"events": False}, after={"events": True},
            changed_fields=["events"],
        )
        with pytest.raises(RuntimeError, match="notification preferences"):
            migrate(PREVIOUS)
        assert applied_contains(PREFERENCES)
        assert NotificationPreference.objects.filter(pk=preference.pk).exists()
        assert NotificationPreferenceEvent.objects.filter(pk=event.pk).exists()
        event.delete()
        preference.delete()
        migrate(PREVIOUS)
        assert not applied_contains(PREFERENCES)
        assert "notifications_notificationpreference" not in connection.introspection.table_names()
        migrate(PREFERENCES)
        assert applied_contains(PREFERENCES)
    finally:
        migrate(*latest)
