"""Rehearse #48 permission and circular schema migrations on PostgreSQL."""
import pytest
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from accounts.models import (
    DirectPermissionGrant,
    Role,
    RolePermission,
    User,
)
from circulars.models import Circular, CircularAudit, CircularDispatch, CircularRecipient
from members.models import Member

PREVIOUS_ACCOUNTS = ("accounts", "0025_equipment_reservation_permission")
ACCOUNTS = ("accounts", "0026_circulars_send_permission")
CIRCULAR = ("circulars", "0004_dispatch_validation_state")
CIRCULAR_TABLES = {
    "circulars_circular",
    "circulars_circular_roles",
    "circulars_circulardispatch",
    "circulars_circularrecipient",
    "circulars_circularaudit",
}
PERMISSION = "members.circulars.send"


def migrate(*targets):
    MigrationExecutor(connection).migrate(list(targets))


def applied_contains(*targets):
    return set(targets) <= set(MigrationExecutor(connection).loader.applied_migrations)


def tables():
    return set(connection.introspection.table_names())


@pytest.mark.django_db(transaction=True)
def test_circular_permission_migration_forward_reverse_and_guard():
    assert connection.vendor == "postgresql"
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    try:
        migrate(("circulars", None))
        assert not applied_contains(CIRCULAR)
        user = User.objects.create_user("circular-permission-migration@example.invalid")
        role = Role.objects.create(name="Rundschreiben-Migrationsrolle")
        grant = DirectPermissionGrant.objects.create(user=user, permission=PERMISSION)
        role_grant = RolePermission.objects.create(role=role, permission=PERMISSION)
        with pytest.raises(RuntimeError, match="circular send permissions"):
            migrate(PREVIOUS_ACCOUNTS)
        assert applied_contains(ACCOUNTS)
        assert DirectPermissionGrant.objects.filter(pk=grant.pk).exists()
        assert RolePermission.objects.filter(pk=role_grant.pk).exists()
        other = DirectPermissionGrant.objects.create(user=user, permission="members.read")
        grant.delete()
        role_grant.delete()
        migrate(PREVIOUS_ACCOUNTS)
        assert applied_contains(PREVIOUS_ACCOUNTS) and not applied_contains(ACCOUNTS)
        assert DirectPermissionGrant.objects.filter(pk=other.pk).exists()
        with pytest.raises(IntegrityError), transaction.atomic():
            DirectPermissionGrant.objects.create(user=user, permission=PERMISSION)
        migrate(ACCOUNTS)
        assert DirectPermissionGrant.objects.filter(pk=other.pk).exists()
        DirectPermissionGrant.objects.create(user=user, permission=PERMISSION)
    finally:
        migrate(*latest)


@pytest.mark.django_db(transaction=True)
def test_circulars_schema_migration_and_reverse_guard():
    assert connection.vendor == "postgresql"
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    try:
        migrate(("circulars", None))
        assert not CIRCULAR_TABLES & tables()
        migrate(CIRCULAR)
        assert applied_contains(CIRCULAR)
        assert tables() >= CIRCULAR_TABLES
        user = User.objects.create_user("circular-migration@example.invalid")
        member = Member.objects.create(
            member_number="MIG-CIRC-1", given_names="Demo", family_name="Migration",
            contact_email="migration-member@example.invalid",
        )
        circular = Circular.objects.create(subject="Migrationsentwurf", created_by=user)
        audit = CircularAudit.objects.create(
            circular=circular, actor=user, action="circular_created",
            details={"subject": circular.subject},
        )
        dispatch = CircularDispatch.objects.create(
            circular=circular, confirmed_by=user, confirmed_at=timezone.now(),
            subject="Migrationsentwurf", rich={"type": "doc", "content": []},
            body_html="<p>Inhalt</p>", body_plain="Inhalt",
            content_digest="a" * 64, preview_token="b" * 64,
            recipient_mode="all_active", roles_snapshot=[], recipient_count=1,
            excluded_summary={}, excluded_total=0,
        )
        recipient = CircularRecipient.objects.create(
            dispatch=dispatch, member=member, email_digest="c" * 64, position=0,
        )
        dispatch.seal(recipient_digest="d" * 64, recipient_scope_digest="e" * 64)
        with pytest.raises(RuntimeError, match="circular data"):
            migrate(("circulars", None))
        assert applied_contains(CIRCULAR)
        assert Circular.objects.filter(pk=circular.pk).exists()
        assert CircularAudit.objects.filter(pk=audit.pk).exists()
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM circulars_circularrecipient WHERE id = %s", [recipient.pk])
            cursor.execute("DELETE FROM circulars_circulardispatch WHERE id = %s", [dispatch.pk])
            cursor.execute("DELETE FROM circulars_circularaudit WHERE id = %s", [audit.pk])
            cursor.execute("DELETE FROM circulars_circular WHERE id = %s", [circular.pk])
        migrate(("circulars", None))
        assert not applied_contains(CIRCULAR)
        assert not CIRCULAR_TABLES & tables()
        migrate(CIRCULAR)
        assert applied_contains(CIRCULAR)
        assert tables() >= CIRCULAR_TABLES
    finally:
        migrate(*latest)


@pytest.mark.django_db(transaction=True)
def test_circulars_scope_migration_upgrade_and_reverse_guard():
    assert connection.vendor == "postgresql"
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    previous = ("circulars", "0002_dispatch_seal")
    current = ("circulars", "0003_dispatch_scope_and_validation")
    try:
        migrate(previous)
        executor = MigrationExecutor(connection)
        old_apps = executor.loader.project_state(previous).apps
        OldCircular = old_apps.get_model("circulars", "Circular")
        OldDispatch = old_apps.get_model("circulars", "CircularDispatch")
        user = User.objects.create_user("circular-scope-migration@example.invalid")
        circular = OldCircular.objects.create(
            subject="Scope-Migration", created_by_id=user.pk,
        )
        dispatch = OldDispatch.objects.create(
            circular_id=circular.pk, confirmed_by_id=user.pk, confirmed_at=timezone.now(),
            subject="Scope-Migration", rich={"type": "doc", "content": []},
            body_html="<p>Inhalt</p>", body_plain="Inhalt",
            content_digest="a" * 64, preview_token="b" * 64,
            recipient_mode="all_active", roles_snapshot=[], recipient_count=1,
            recipient_digest="c" * 64, sealed_at=timezone.now(),
            excluded_summary={}, excluded_total=0,
        )
        migrate(current)
        current_apps = MigrationExecutor(connection).loader.project_state(current).apps
        OldDispatch3 = current_apps.get_model("circulars", "CircularDispatch")
        migrated = OldDispatch3.objects.get(pk=dispatch.pk)
        assert migrated.recipient_scope_digest == ""
        assert migrated.validation_checked_at is None
        with pytest.raises(RuntimeError, match="circular data"):
            migrate(previous)
        assert applied_contains(current)
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM circulars_circulardispatch WHERE id = %s", [dispatch.pk])
            cursor.execute("DELETE FROM circulars_circular WHERE id = %s", [circular.pk])
        migrate(previous)
        assert applied_contains(previous) and not applied_contains(current)
        migrate(current)
        assert applied_contains(current)
    finally:
        migrate(*latest)


@pytest.mark.django_db(transaction=True)
def test_circulars_validation_state_migration_upgrade_and_reverse_guard():
    assert connection.vendor == "postgresql"
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    previous = ("circulars", "0003_dispatch_scope_and_validation")
    current = ("circulars", "0004_dispatch_validation_state")
    try:
        migrate(previous)
        executor = MigrationExecutor(connection)
        old_apps = executor.loader.project_state(previous).apps
        OldCircular = old_apps.get_model("circulars", "Circular")
        OldDispatch = old_apps.get_model("circulars", "CircularDispatch")
        user = User.objects.create_user("circular-validation-migration@example.invalid")
        circular = OldCircular.objects.create(
            subject="Validierungs-Migration", created_by_id=user.pk,
        )
        dispatch = OldDispatch.objects.create(
            circular_id=circular.pk, confirmed_by_id=user.pk, confirmed_at=timezone.now(),
            subject="Validierungs-Migration", rich={"type": "doc", "content": []},
            body_html="<p>Inhalt</p>", body_plain="Inhalt",
            content_digest="a" * 64, preview_token="b" * 64,
            recipient_mode="all_active", roles_snapshot=[], recipient_count=1,
            recipient_digest="c" * 64, recipient_scope_digest="d" * 64,
            sealed_at=timezone.now(), excluded_summary={}, excluded_total=0,
        )
        migrate(current)
        migrated = CircularDispatch.objects.get(pk=dispatch.pk)
        assert migrated.validation_error == ""
        assert migrated.scope_checked_at is None
        with pytest.raises(RuntimeError, match="circular data"):
            migrate(previous)
        assert applied_contains(current)
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM circulars_circulardispatch WHERE id = %s", [dispatch.pk])
            cursor.execute("DELETE FROM circulars_circular WHERE id = %s", [circular.pk])
        migrate(previous)
        assert applied_contains(previous) and not applied_contains(current)
        migrate(current)
        assert applied_contains(current)
    finally:
        migrate(*latest)
