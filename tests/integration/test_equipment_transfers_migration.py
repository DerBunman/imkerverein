"""Rehearse equipment.0004 transfer migration, constraints and reverse guard."""
from datetime import timedelta

import pytest
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from accounts.models import User
from equipment.models import EquipmentAudit, EquipmentNotice, Loan, LoanTransfer
from members.models import Member

PREVIOUS = ("equipment", "0003_reminder_settings_and_intervals")
TRANSFERS = ("equipment", "0006_b06_transfer_due_binding")


def migrate(*targets):
    MigrationExecutor(connection).migrate(list(targets))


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


def models_at(target, *names):
    apps = MigrationExecutor(connection).loader.project_state(target).apps
    return tuple(apps.get_model("equipment", name) for name in names)


def seed_loan():
    OldType, OldAsset = models_at(PREVIOUS, "EquipmentType", "EquipmentAsset")
    user = User.objects.create_user("transfer-migration@example.invalid")
    member = Member.objects.create(
        member_number="MIG-TRANSFER-1", given_names="Demo", family_name="Biene",
    )
    other = Member.objects.create(
        member_number="MIG-TRANSFER-2", given_names="Demo", family_name="Ziel",
    )
    type_ = OldType.objects.create(name="Weiterverleihungsgerät")
    asset = OldAsset.objects.create(equipment_type_id=type_.pk, inventory_number="MIG-TR-1")
    now = timezone.now()
    loan = Loan.objects.create(
        asset_id=asset.pk, member_id=member.pk, issued_at=now,
        due_at=now + timedelta(days=2), issued_by_id=user.pk, status="active",
    )
    return user, member, other, loan


@pytest.mark.django_db(transaction=True)
def test_transfer_migration_constraints_slots_and_reverse_guard():
    assert connection.vendor == "postgresql"
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    try:
        migrate(PREVIOUS)
        assert not applied_contains(TRANSFERS)
        user, member, other, loan = seed_loan()
        migrate(TRANSFERS)
        assert applied_contains(TRANSFERS)
        assert "equipment_loantransfer" in connection.introspection.table_names()
        assert {
            "equipment_loan_transfer_one_open",
            "equipment_loan_transfer_members_distinct",
            "equipment_loan_transfer_status_valid",
            "equipment_notice_one_due_soon_per_cycle",
            "equipment_notice_one_overdue_per_cycle",
            "equipment_loan_event_action_valid",
        } <= constraint_names()

        first = LoanTransfer.objects.create(
            loan=loan, from_member=member, to_member=other, due_at=loan.due_at,
            status="pending", source="web", reported_by=user,
        )
        with pytest.raises(IntegrityError) as duplicate, transaction.atomic():
            LoanTransfer.objects.create(
                loan=loan, from_member=member, to_member=other, due_at=loan.due_at,
                status="pending", source="web", reported_by=user,
            )
        assert duplicate.value.__cause__.diag.constraint_name == "equipment_loan_transfer_one_open"
        with pytest.raises(IntegrityError) as self_transfer, transaction.atomic():
            LoanTransfer.objects.create(
                loan=loan, from_member=member, to_member=member, due_at=loan.due_at,
                status="rejected", source="web", reported_by=user,
                decided_by=user, decided_at=timezone.now(), decision_reason="Test",
            )
        assert self_transfer.value.__cause__.diag.constraint_name == (
            "equipment_loan_transfer_members_distinct"
        )

        # Superseded reminder rows no longer block the same cycle for a new borrower.
        old = EquipmentNotice.objects.create(
            loan=loan, member=member, decision=None, decision_revision=0,
            kind="loan_due_soon", recipient_kind="member", reminder_due_at=loan.due_at,
            reminder_scheduled_for=loan.due_at - timedelta(hours=24), state="superseded",
        )
        fresh = EquipmentNotice.objects.create(
            loan=loan, member=member, decision=None, decision_revision=0,
            kind="loan_due_soon", recipient_kind="member", reminder_due_at=loan.due_at,
            reminder_scheduled_for=loan.due_at - timedelta(hours=24),
        )
        assert fresh.pk != old.pk
        with pytest.raises(IntegrityError), transaction.atomic():
            EquipmentNotice.objects.create(
                loan=loan, member=member, decision=None, decision_revision=0,
                kind="loan_due_soon", recipient_kind="member", reminder_due_at=loan.due_at,
                reminder_scheduled_for=loan.due_at - timedelta(hours=24),
            )
        other_cycle = EquipmentNotice.objects.create(
            loan=loan, member=other, decision=None, decision_revision=0,
            kind="loan_due_soon", recipient_kind="member", reminder_due_at=loan.due_at,
            reminder_scheduled_for=loan.due_at - timedelta(hours=24),
        )
        assert other_cycle.pk not in {old.pk, fresh.pk}
        other_cycle.delete()

        with pytest.raises(RuntimeError, match="loan transfer data"):
            migrate(PREVIOUS)
        # 0005 rolls back cleanly before the 0004 reverse guard stops the rollback.
        assert not applied_contains(TRANSFERS)
        migrate(TRANSFERS)
        assert applied_contains(TRANSFERS)
        assert LoanTransfer.objects.filter(pk=first.pk).exists()
        first.delete()
        fresh.delete()
        old.delete()
        with pytest.raises(RuntimeError, match="automatic migration audit"):
            migrate(PREVIOUS)
        EquipmentAudit.objects.filter(
            action="loan_transfer_due_changed", actor__isnull=True,
        ).delete()
        migrate(PREVIOUS)
        assert not applied_contains(TRANSFERS)
        assert "equipment_loantransfer" not in connection.introspection.table_names()
        migrate(TRANSFERS)
        assert applied_contains(TRANSFERS)
    finally:
        migrate(*latest)


@pytest.mark.django_db(transaction=True)
def test_due_binding_migration_reopens_confirmations_and_preserves_history():
    assert connection.vendor == "postgresql"
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    previous = ("equipment", "0005_b06_review_hardening")
    try:
        migrate(previous)
        user = User.objects.create_user("due-migration@example.invalid")
        member = Member.objects.create(
            member_number="MIG-DUE-1", given_names="Demo", family_name="Quelle",
        )
        other = Member.objects.create(
            member_number="MIG-DUE-2", given_names="Demo", family_name="Ziel",
        )
        HistoricalType, HistoricalAsset, HistoricalLoan, HistoricalTransfer, HistoricalEvent = models_at(
            previous, "EquipmentType", "EquipmentAsset", "Loan", "LoanTransfer", "LoanEvent",
        )
        type_ = HistoricalType.objects.create(name="Fristgerät")
        asset = HistoricalAsset.objects.create(equipment_type_id=type_.pk, inventory_number="MIG-DUE-1")
        now = timezone.now()
        current_due = now + timedelta(days=5)
        old_due = now + timedelta(days=2)
        open_loan = HistoricalLoan.objects.create(
            asset_id=asset.pk, member_id=member.pk, issued_at=now,
            due_at=current_due, issued_by_id=user.pk, status="active",
        )
        accepted = HistoricalTransfer.objects.create(
            loan_id=open_loan.pk, from_member_id=member.pk, to_member_id=other.pk,
            status="accepted", source="phone", reported_by_id=user.pk,
            confirmed_by_id=user.pk, confirmed_at=now, revision=0,
        )
        HistoricalEvent.objects.create(
            loan_id=open_loan.pk, actor_id=user.pk, action="transfer_accepted",
            details={"transfer_id": str(accepted.pk), "due_at": old_due.isoformat()},
        )
        completed_asset = HistoricalAsset.objects.create(
            equipment_type_id=type_.pk, inventory_number="MIG-DUE-2",
        )
        completed_loan = HistoricalLoan.objects.create(
            asset_id=completed_asset.pk, member_id=member.pk, issued_at=now,
            due_at=current_due, issued_by_id=user.pk, status="active",
        )
        completed = HistoricalTransfer.objects.create(
            loan_id=completed_loan.pk, from_member_id=member.pk, to_member_id=other.pk,
            status="approved", source="web", reported_by_id=user.pk,
            confirmed_by_id=user.pk, confirmed_at=now, decided_by_id=user.pk,
            decided_at=now, revision=0,
        )
        HistoricalEvent.objects.create(
            loan_id=completed_loan.pk, actor_id=user.pk, action="transfer_approved",
            details={"transfer_id": str(completed.pk), "due_at": old_due.isoformat()},
        )
        rejected_asset = HistoricalAsset.objects.create(
            equipment_type_id=type_.pk, inventory_number="MIG-DUE-3",
        )
        rejected_loan = HistoricalLoan.objects.create(
            asset_id=rejected_asset.pk, member_id=member.pk, issued_at=now,
            due_at=current_due, issued_by_id=user.pk, status="active",
        )
        rejected = HistoricalTransfer.objects.create(
            loan_id=rejected_loan.pk, from_member_id=member.pk, to_member_id=other.pk,
            status="rejected", source="web", reported_by_id=user.pk,
            decided_by_id=user.pk, decided_at=now, decision_reason="Test",
        )
        migrate(TRANSFERS)
        opened = LoanTransfer.objects.get(pk=accepted.pk)
        assert opened.status == "pending"
        assert opened.confirmed_by_id is None and opened.confirmed_at is None
        assert opened.confirmed_offline is False and opened.confirmation_note == ""
        assert opened.due_at == current_due and opened.revision == 1
        audit = EquipmentAudit.objects.get(
            loan_id=open_loan.pk, action="loan_transfer_due_changed",
        )
        assert audit.actor_id is None
        assert audit.details["automatic_migration"] is True
        assert audit.details["migration"] == "0006_b06_transfer_due_binding"
        assert audit.details["reported_by_id"] == str(user.pk)
        assert audit.details["confirmed_by_id"] == str(user.pk)
        assert audit.details["confirmed_at"] != ""
        historical = LoanTransfer.objects.get(pk=completed.pk)
        assert historical.due_at == old_due
        no_evidence = LoanTransfer.objects.get(pk=rejected.pk)
        assert no_evidence.due_at is None
    finally:
        migrate(*latest)


@pytest.mark.django_db(transaction=True)
def test_notice_member_backfill_preserves_done_evidence():
    assert connection.vendor == "postgresql"
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    target = ("equipment", "0004_b06_loan_transfers")
    try:
        migrate(target)
        user, member, other, loan = seed_loan()
        apps = MigrationExecutor(connection).loader.project_state(target).apps
        Notice = apps.get_model("equipment", "EquipmentNotice")
        Transfer = apps.get_model("equipment", "LoanTransfer")
        now = timezone.now()
        old_done = Notice.objects.create(
            loan_id=loan.pk, decision_id=None, decision_revision=0, kind="loan_due_soon",
            recipient_kind="member", reminder_due_at=loan.due_at,
            reminder_scheduled_for=loan.due_at - timedelta(hours=24),
            state="done", completed_by_id=user.pk, completed_at=now - timedelta(days=1),
            note="Altes Nachweis",
        )
        Notice.objects.filter(pk=old_done.pk).update(created_at=now - timedelta(days=2))
        Transfer.objects.create(
            loan_id=loan.pk, from_member_id=member.pk, to_member_id=other.pk,
            status="approved", source="phone", reported_by_id=user.pk,
            confirmed_by_id=user.pk, confirmed_at=now - timedelta(hours=2),
            decided_by_id=user.pk, decided_at=now - timedelta(hours=1),
            decision_reason="",
        )
        Loan.objects.filter(pk=loan.pk).update(member_id=other.pk)
        new_notice = Notice.objects.create(
            loan_id=loan.pk, decision_id=None, decision_revision=0, kind="loan_overdue",
            recipient_kind="member", reminder_due_at=loan.due_at,
            reminder_scheduled_for=loan.due_at, state="pending",
        )
        migrate(TRANSFERS)
        old = EquipmentNotice.objects.get(pk=old_done.pk)
        assert old.member_id == member.pk
        assert old.state == "done" and old.note == "Altes Nachweis"
        assert old.completed_by_id == user.pk
        fresh = EquipmentNotice.objects.get(pk=new_notice.pk)
        assert fresh.member_id == other.pk
    finally:
        migrate(*latest)
