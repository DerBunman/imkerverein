"""Rehearse the #87 loan migration on populated #78 PostgreSQL data."""
from datetime import timedelta

import pytest
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from accounts.models import User
from equipment.models import LoanEvent as CurrentLoanEvent
from members.models import Member

PREVIOUS = ("equipment", "0001_initial")
LOANS = ("equipment", "0002_equipment_loans")
EXPECTED_CONSTRAINTS = {
    "equipment_loan_one_active_per_asset", "equipment_loan_reservation_unique",
    "equipment_notice_one_overdue_per_loan", "equipment_notice_binding",
    "equipment_reservation_no_overlap",
}


def migrate(*targets):
    MigrationExecutor(connection).migrate(list(targets))


def models_at(target, *names):
    apps = MigrationExecutor(connection).loader.project_state(target).apps
    return tuple(apps.get_model("equipment", name) for name in names)


def applied_contains(*targets):
    return set(targets) <= set(MigrationExecutor(connection).loader.applied_migrations)


def constraint_names():
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT conname FROM pg_constraint WHERE conrelid::regclass::text LIKE 'equipment_%'
            UNION
            SELECT indexname FROM pg_indexes WHERE schemaname = 'public' AND tablename LIKE 'equipment_%'
        """)
        return {row[0] for row in cursor.fetchall()}


def seed_78_data():
    Type, Asset, Reservation, Audit, Notice = models_at(
        PREVIOUS, "EquipmentType", "EquipmentAsset", "Reservation", "EquipmentAudit", "EquipmentNotice",
    )
    user = User.objects.create_user("loan-migration@example.invalid")
    member = Member.objects.create(
        member_number="MIG-LOAN-1", given_names="Demo", family_name="Biene",
    )
    type_ = Type.objects.create(name="Migrationsgerät")
    asset = Asset.objects.create(equipment_type_id=type_.pk, inventory_number="MIG-LOAN-1")
    now = timezone.now()
    reservation = Reservation.objects.create(
        asset_id=asset.pk, member_id=member.pk, starts_at=now + timedelta(days=1),
        ends_at=now + timedelta(days=2), status="confirmed", source="member",
        requested_by_id=user.pk, decided_by_id=user.pk, decided_at=now, revision=1,
    )
    Audit.objects.create(asset_id=asset.pk, actor_id=user.pk, action="asset_created", details={
        "type_name": type_.name, "inventory_number": asset.inventory_number,
    })
    decision = Audit.objects.create(
        reservation_id=reservation.pk, actor_id=user.pk, action="reservation_confirmed",
        details={"revision": 1, "member_name": "Biene", "type_name": type_.name,
                 "inventory_number": asset.inventory_number},
    )
    notice = Notice.objects.create(
        reservation_id=reservation.pk, decision_id=decision.pk, decision_revision=1,
        kind="decision", recipient_kind="member",
    )
    return {
        "user": user, "member": member, "type": type_, "asset": asset,
        "reservation": reservation, "decision": decision, "notice": notice, "now": now,
    }


def assert_forward_schema(seeded):
    assert applied_contains(LOANS)
    assert {"equipment_loan", "equipment_loanevent", "equipment_loanextension"} <= set(
        connection.introspection.table_names(),
    )
    assert constraint_names() >= EXPECTED_CONSTRAINTS
    with connection.cursor() as cursor:
        cursor.execute("SELECT EXISTS (SELECT FROM pg_extension WHERE extname='btree_gist')")
        assert cursor.fetchone() == (True,)
    Notice = models_at(LOANS, "EquipmentNotice")[0]
    existing_notice = Notice.objects.get(pk=seeded["notice"].pk)
    assert existing_notice.reservation_id == seeded["reservation"].pk
    assert existing_notice.loan_id is None
    Asset = models_at(LOANS, "EquipmentAsset")[0]
    assert Asset.objects.filter(pk=seeded["asset"].pk).exists()
    assert Notice.objects.count() == 1


def create_loan_constraints(seeded):
    now = seeded["now"]
    Asset, Loan, LoanEvent, LoanExtension = models_at(
        LOANS, "EquipmentAsset", "Loan", "LoanEvent", "LoanExtension",
    )
    asset = Asset.objects.get(pk=seeded["asset"].pk)
    user = User.objects.get(pk=seeded["user"].pk)
    member = Member.objects.get(pk=seeded["member"].pk)
    loan = Loan.objects.create(
        asset_id=asset.pk, member_id=member.pk, issued_at=now,
        due_at=now + timedelta(days=1), issued_by_id=user.pk, status="active",
    )
    event = CurrentLoanEvent.objects.create(
        loan_id=loan.pk, actor_id=user.pk, action="issued", details={},
    )
    event.action = "returned"
    with pytest.raises(ValueError, match="unveränderlich"):
        event.save()
    with pytest.raises(IntegrityError) as conflict, transaction.atomic():
        Loan.objects.create(
            asset_id=asset.pk, member_id=member.pk, issued_at=now,
            due_at=now + timedelta(days=1), issued_by_id=user.pk, status="active",
        )
    assert conflict.value.__cause__.diag.constraint_name == "equipment_loan_one_active_per_asset"
    LoanExtension.objects.create(
        loan_id=loan.pk, proposed_due_at=now + timedelta(days=2), requested_by_id=user.pk,
    )
    with pytest.raises(IntegrityError) as duplicate, transaction.atomic():
        LoanExtension.objects.create(
            loan_id=loan.pk, proposed_due_at=now + timedelta(days=3), requested_by_id=user.pk,
        )
    assert duplicate.value.__cause__.diag.constraint_name == "equipment_loan_extension_one_open"
    return loan


def exercise_reverse_cycle(seeded, loan):
    Asset, Audit, Loan, LoanEvent, LoanExtension = models_at(
        LOANS, "EquipmentAsset", "EquipmentAudit", "Loan", "LoanEvent", "LoanExtension",
    )
    with pytest.raises(RuntimeError, match="loan data"):
        migrate(PREVIOUS)
    assert applied_contains(LOANS)
    assert Loan.objects.filter(pk=loan.pk).exists()
    LoanExtension.objects.filter(loan_id=loan.pk).delete()
    with connection.cursor() as cursor:
        cursor.execute("DELETE FROM equipment_loanevent WHERE loan_id = %s", [loan.pk])
    Loan.objects.filter(pk=loan.pk).delete()
    migrate(PREVIOUS)
    assert not applied_contains(LOANS)
    assert "equipment_loan" not in connection.introspection.table_names()
    OldNotice = models_at(PREVIOUS, "EquipmentNotice")[0]
    assert OldNotice.objects.get(pk=seeded["notice"].pk).reservation_id == seeded["reservation"].pk
    migrate(LOANS)
    assert applied_contains(LOANS)
    Notice = models_at(LOANS, "EquipmentNotice")[0]
    assert Notice.objects.get(pk=seeded["notice"].pk).reservation_id == seeded["reservation"].pk
    Audit = models_at(LOANS, "EquipmentAudit")[0]
    assert Audit.objects.filter(pk=seeded["decision"].pk).exists()


@pytest.mark.django_db(transaction=True)
def test_loans_migration_preserves_78_data_and_guards_reverse():
    assert connection.vendor == "postgresql"
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    try:
        migrate(PREVIOUS)
        seeded = seed_78_data()
        assert "equipment_loan" not in connection.introspection.table_names()
        migrate(LOANS)
        assert_forward_schema(seeded)
        loan = create_loan_constraints(seeded)
        exercise_reverse_cycle(seeded, loan)
    finally:
        migrate(*latest)
