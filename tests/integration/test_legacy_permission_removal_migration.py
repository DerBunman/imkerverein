"""Rehearse removal of the legacy membership_types.approve permission on PostgreSQL."""
from datetime import date

import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor

from accounts.models import (
    DirectPermissionGrant,
    Role,
    RoleAdministration,
    RoleAuditEvent,
    RolePermission,
)
from annualcycle.models import AnnualCycleStep, AnnualCycleVersion

ACCOUNTS_OLD = ("accounts", "0028_finance_auditor_role")
ACCOUNTS_NEW = ("accounts", "0029_remove_membership_types_approve")
ANNUAL_OLD = ("annualcycle", "0003_step_draft_guard")
ANNUAL_NEW = ("annualcycle", "0004_remove_membership_types_approve")
LEGACY = "membership_types.approve"
MANAGE = "membership_types.manage"


def migrate(*targets):
    MigrationExecutor(connection).migrate(list(targets))


@pytest.mark.django_db(transaction=True)
def test_remove_membership_types_approve_cleans_grants_and_preserves_audit():
    assert connection.vendor == "postgresql"
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    try:
        migrate(ANNUAL_OLD, ACCOUNTS_OLD)
        actor = get_user_model().objects.create_user("legacy-approve-migration@example.invalid")
        role = Role.objects.create(name="Legacy approve migration")
        legacy_role_permission = RolePermission.objects.create(role=role, permission=LEGACY)
        kept_role_permission = RolePermission.objects.create(role=role, permission=MANAGE)
        legacy_grant = DirectPermissionGrant.objects.create(user=actor, permission=LEGACY)
        kept_grant = DirectPermissionGrant.objects.create(user=actor, permission=MANAGE)
        audit = RoleAuditEvent.objects.create(
            actor=actor, action="permission.assign", role=role, details={"permission": LEGACY},
        )
        administration = RoleAdministration.objects.create(
            user=actor, can_manage=True, can_assign=True, delegable_codes=[LEGACY, MANAGE],
        )
        migrate(ACCOUNTS_NEW)
        assert not RolePermission.objects.filter(pk=legacy_role_permission.pk).exists()
        assert not DirectPermissionGrant.objects.filter(pk=legacy_grant.pk).exists()
        assert RolePermission.objects.filter(pk=kept_role_permission.pk).exists()
        assert DirectPermissionGrant.objects.filter(pk=kept_grant.pk).exists()
        assert RoleAuditEvent.objects.filter(pk=audit.pk, details={"permission": LEGACY}).exists()
        administration.refresh_from_db()
        assert administration.delegable_codes == [MANAGE]
        with pytest.raises(IntegrityError), transaction.atomic():
            DirectPermissionGrant.objects.create(user=actor, permission=LEGACY)
        with pytest.raises(IntegrityError), transaction.atomic():
            RolePermission.objects.create(role=role, permission=LEGACY)
        # Reversing restores the old constraints without restoring deleted rows.
        migrate(ACCOUNTS_OLD)
        assert not DirectPermissionGrant.objects.filter(user=actor, permission=LEGACY).exists()
        assert RoleAuditEvent.objects.filter(pk=audit.pk).exists()
        migrate(ACCOUNTS_NEW)
        with pytest.raises(IntegrityError), transaction.atomic():
            RolePermission.objects.create(role=role, permission=LEGACY)
    finally:
        migrate(*latest)


@pytest.mark.django_db(transaction=True)
def test_remove_membership_types_approve_cleans_draft_annual_step_and_rejects_unresolved():
    assert connection.vendor == "postgresql"
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    try:
        migrate(ACCOUNTS_NEW, ANNUAL_OLD)
        actor = get_user_model().objects.create_user("legacy-step-migration@example.invalid")
        role = Role.objects.create(name="Legacy annual role")
        version = AnnualCycleVersion.objects.create(year=2096, version=1, created_by=actor)
        step = AnnualCycleStep.objects.create(
            version=version, process="colony_report", title="Legacy step",
            due_on=date(2096, 1, 31), responsible_role=role, responsible_code=LEGACY,
        )
        migrate(ANNUAL_NEW)
        step.refresh_from_db()
        assert step.responsible_code == ""
        assert step.responsible_role_id == role.pk
        with pytest.raises(IntegrityError), transaction.atomic():
            AnnualCycleStep.objects.filter(pk=step.pk).update(responsible_code=LEGACY)

        migrate(ANNUAL_OLD)
        AnnualCycleStep.objects.filter(pk=step.pk).update(
            responsible_role=None, responsible_code=LEGACY,
        )
        with pytest.raises(RuntimeError, match="membership_types.approve"):
            migrate(ANNUAL_NEW)
        AnnualCycleStep.objects.filter(pk=step.pk).update(
            responsible_role=role, responsible_code="",
        )
        migrate(ANNUAL_NEW)
        step.refresh_from_db()
        assert step.responsible_code == "" and step.responsible_role_id == role.pk
    finally:
        migrate(*latest)
