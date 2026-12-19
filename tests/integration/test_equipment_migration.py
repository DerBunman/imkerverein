"""Rehearse the #78 upgrade and rollback on populated, isolated PostgreSQL."""
from uuid import uuid4

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from accounts.models import DirectPermissionGrant, Role, RolePermission, User
from members.models import MembershipType

PREVIOUS = ("accounts", "0024_remove_directpermissiongrant_accounts_direct_permission_known_and_more")
GRANTS = ("accounts", "0025_equipment_reservation_permission")
EQUIPMENT = ("equipment", "0001_initial")
CODE = "equipment.reservation.manage"


def migrate(*targets):
    MigrationExecutor(connection).migrate(list(targets))


def equipment_models():
    """Use the historical #78 model state while the database is at equipment.0001."""
    apps = MigrationExecutor(connection).loader.project_state(EQUIPMENT).apps
    return tuple(
        apps.get_model("equipment", name)
        for name in ("EquipmentType", "EquipmentAsset", "EquipmentAudit")
    )


def assert_shared_schema():
    with connection.cursor() as cursor:
        cursor.execute("SELECT EXISTS (SELECT FROM pg_extension WHERE extname='btree_gist')")
        assert cursor.fetchone() == (True,)
        cursor.execute("SELECT COUNT(*) FROM pg_constraint WHERE contype='x' AND conrelid::regclass::text LIKE 'members_%'")
        assert cursor.fetchone()[0] > 0


def _applied_contains(*targets):
    return set(targets) <= set(MigrationExecutor(connection).loader.applied_migrations)


def _seed_legacy_data():
    user = User.objects.create_user("test-equipment-upgrade@example.invalid")
    role = Role.objects.create(name="Synthetische Altrolle")
    kind = MembershipType.objects.create(key="TEST78", name="Synthetischer Altbestand")
    scope = str(uuid4())
    grant = DirectPermissionGrant.objects.create(
        user=user, permission="equipment.inventory.manage", scope_resource="equipment", scope_id=scope,
    )
    role_grant = RolePermission.objects.create(role=role, permission="equipment.loan.issue")
    return user, role, kind, grant, role_grant, scope


def _exercise_grant_guards(user, role):
    choices = ((DirectPermissionGrant, {"user": user}), (RolePermission, {"role": role}))
    for model, kwargs in choices:
        migrate(("equipment", None))
        new = model.objects.create(permission=CODE, **kwargs)
        with pytest.raises(RuntimeError, match="reservation permissions"):
            migrate(PREVIOUS)
        assert model.objects.filter(pk=new.pk, permission=CODE).exists()
        assert _applied_contains(GRANTS, PREVIOUS)
        new.delete()
        migrate(PREVIOUS)
        assert_shared_schema()
        migrate(EQUIPMENT)


def _exercise_populated_guards(user):
    EquipmentType, EquipmentAsset, EquipmentAudit = equipment_models()
    category = EquipmentType.objects.create(name="Synthetische Sperre")
    asset = EquipmentAsset.objects.create(equipment_type_id=category.pk, inventory_number="GUARD78")
    new = DirectPermissionGrant.objects.create(user=user, permission=CODE)
    for target in (PREVIOUS, ("equipment", None)):
        with pytest.raises(RuntimeError, match="reservation permissions"):
            migrate(target)
        assert _applied_contains(GRANTS, EQUIPMENT)
        assert DirectPermissionGrant.objects.filter(pk=new.pk).exists()
    new.delete()
    with pytest.raises(RuntimeError, match="equipment data"):
        migrate(("equipment", None))
    assert _applied_contains(GRANTS, EQUIPMENT)
    EquipmentAudit.objects.filter(asset=asset).delete()
    asset.delete()
    category.delete()
    migrate(PREVIOUS)
    assert_shared_schema()
    migrate(EQUIPMENT)


@pytest.mark.django_db(transaction=True)
def test_equipment_populated_forward_empty_reverse_and_guarded_downgrade():
    assert connection.vendor == "postgresql"
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    try:
        migrate(PREVIOUS)
        assert "equipment_equipmentasset" not in connection.introspection.table_names()
        assert_shared_schema()
        user, role, kind, grant, role_grant, scope = _seed_legacy_data()
        migrate(GRANTS, EQUIPMENT)
        assert not DirectPermissionGrant.objects.filter(permission=CODE).exists()
        assert not RolePermission.objects.filter(permission=CODE).exists()
        _exercise_grant_guards(user, role)
        _exercise_populated_guards(user)
        EquipmentType, EquipmentAsset, EquipmentAudit = equipment_models()
        category = EquipmentType.objects.create(name="Synthetische Geräte")
        asset = EquipmentAsset.objects.create(equipment_type_id=category.pk, inventory_number="MIG78")
        audit = EquipmentAudit.objects.create(
            asset_id=asset.pk, actor_id=user.pk, action="asset_created",
        )
        for target in (("equipment", None), PREVIOUS):
            with pytest.raises(RuntimeError, match="equipment data"):
                migrate(target)
            assert EquipmentAudit.objects.filter(pk=audit.pk, asset_id=asset.pk).exists()
            assert _applied_contains(GRANTS, EQUIPMENT)
        assert_shared_schema()
        assert DirectPermissionGrant.objects.get(pk=grant.pk).scope_id == scope
        assert RolePermission.objects.get(pk=role_grant.pk).permission == "equipment.loan.issue"
        assert MembershipType.objects.get(pk=kind.pk).name == "Synthetischer Altbestand"
    finally:
        migrate(*latest)
