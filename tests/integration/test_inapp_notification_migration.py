"""Rehearse the additive in-app notification migration on PostgreSQL (#125)."""
import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from accounts.models import User
from notifications.models import InAppNotification, InAppNotificationAudit

PREVIOUS = ("notifications", "0008_restore_generation_token")
CURRENT = ("notifications", "0009_inapp_notification")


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
def test_inapp_notification_migration_upgrade_and_reverse_guard():
    assert connection.vendor == "postgresql"
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    try:
        migrate(PREVIOUS)
        user = User.objects.create_user("inapp-migration@example.invalid")
        assert "notifications_inappnotification" not in connection.introspection.table_names()
        migrate(CURRENT)
        assert applied_contains(CURRENT)
        assert "notifications_inappnotification" in connection.introspection.table_names()
        assert columns("notifications_inappnotification") == {
            "id", "user_id", "kind", "dedup_key", "target_kind", "target_id",
            "created_at", "read_at", "hidden_at",
        }
        assert columns("notifications_inappnotificationaudit") == {
            "id", "user_id", "notification_id", "action", "created_at",
        }
        row = InAppNotification.objects.create(
            user=user, kind="circular_notice", dedup_key="migration-digest",
            target_kind="notification_center", target_id="",
        )
        audit = InAppNotificationAudit.objects.create(
            user=user, notification_id=row.pk, action=InAppNotificationAudit.Action.CREATE,
        )
        # Reverse guard refuses rollback while notifications or audit exist.
        with pytest.raises(RuntimeError, match="in-app notifications"):
            migrate(PREVIOUS)
        assert applied_contains(CURRENT)
        assert InAppNotification.objects.filter(pk=row.pk).exists()
        # Even with the notification deleted, retained audit evidence blocks rollback.
        row.delete()
        with pytest.raises(RuntimeError, match="in-app notifications"):
            migrate(PREVIOUS)
        assert applied_contains(CURRENT)
        with connection.cursor() as cursor:
            cursor.execute(
                "DELETE FROM notifications_inappnotificationaudit WHERE id = %s",
                [audit.pk],
            )
        migrate(PREVIOUS)
        assert not applied_contains(CURRENT)
        assert "notifications_inappnotification" not in connection.introspection.table_names()
        assert "notifications_inappnotificationaudit" not in connection.introspection.table_names()
        migrate(CURRENT)
        assert applied_contains(CURRENT)
    finally:
        migrate(*latest)
