"""Rehearse equipment.0003 reminder migration and reverse guard on PostgreSQL."""
from datetime import timedelta

import pytest
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from accounts.models import User
from equipment.models import (
    EquipmentAudit,
    EquipmentReminderSettings,
    EquipmentReminderSettingsAudit,
    EquipmentType,
    Loan,
)
from members.models import Member

PREVIOUS = ("equipment", "0002_equipment_loans")
REMINDERS = ("equipment", "0003_reminder_settings_and_intervals")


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


def seed_87_data():
    OldType, OldAsset, OldLoan, OldAudit, OldNotice = models_at(
        PREVIOUS, "EquipmentType", "EquipmentAsset", "Loan", "EquipmentAudit", "EquipmentNotice",
    )
    user = User.objects.create_user("reminder-migration@example.invalid")
    member = Member.objects.create(
        member_number="MIG-REMINDER-1", given_names="Demo", family_name="Biene",
    )
    type_ = OldType.objects.create(name="Erinnerungsgerät")
    asset = OldAsset.objects.create(equipment_type_id=type_.pk, inventory_number="MIG-REM-1")
    now = timezone.now()
    loan = OldLoan.objects.create(
        asset_id=asset.pk, member_id=member.pk, issued_at=now - timedelta(days=2),
        due_at=now - timedelta(hours=1), issued_by_id=user.pk, status="active",
    )
    audit = OldAudit.objects.create(
        loan_id=loan.pk, actor_id=user.pk, action="loan_issued",
        details={"revision": 0, "member_name": "Biene", "type_name": type_.name,
                 "inventory_number": asset.inventory_number},
    )
    notice = OldNotice.objects.create(
        loan_id=loan.pk, decision_id=None, decision_revision=0, kind="loan_overdue",
        recipient_kind="member",
    )
    return {"user": user, "member": member, "type": type_, "asset": asset,
            "loan": loan, "audit": audit, "notice": notice}


def assert_settings_and_slot_constraints(seeded, loan, Notice, LoanAtReminders):
    loan = LoanAtReminders.objects.get(pk=loan.pk)
    with pytest.raises(IntegrityError), transaction.atomic():
        EquipmentReminderSettings.objects.create(
            pk=1, due_soon_hours=0, overdue_repeat_days=7, updated_by=seeded["user"],
        )
    with pytest.raises(IntegrityError), transaction.atomic():
        EquipmentReminderSettings.objects.create(
            pk=1, due_soon_hours=24, overdue_repeat_days=31, updated_by=seeded["user"],
        )
    settings_row = EquipmentReminderSettings.objects.create(
        pk=1, due_soon_hours=12, overdue_repeat_days=3, updated_by=seeded["user"],
    )
    audit = EquipmentReminderSettingsAudit.objects.create(
        actor=seeded["user"], revision=1, before={"due_soon_hours": 24},
        after={"due_soon_hours": 12}, changed_fields=["due_soon_hours"],
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        Notice.objects.create(
            loan=loan, decision=None, decision_revision=0, kind="loan_overdue",
            recipient_kind="member", reminder_due_at=loan.due_at,
            reminder_scheduled_for=loan.due_at,
        )
    second = Notice.objects.create(
        loan=loan, decision=None, decision_revision=0, kind="loan_overdue",
        recipient_kind="member", reminder_due_at=loan.due_at,
        reminder_scheduled_for=loan.due_at + timedelta(days=7),
    )
    due_soon = Notice.objects.create(
        loan=loan, decision=None, decision_revision=0, kind="loan_due_soon",
        recipient_kind="member", reminder_due_at=loan.due_at,
        reminder_scheduled_for=loan.due_at - timedelta(hours=24),
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        Notice.objects.create(
            loan=loan, decision=None, decision_revision=0, kind="loan_due_soon",
            recipient_kind="member", reminder_due_at=loan.due_at,
            reminder_scheduled_for=loan.due_at - timedelta(hours=24),
        )
    return settings_row, audit, second, due_soon


def assert_new_88_reminder_guard(seeded, Notice, LoanAtReminders, EventAtReminders):
    AssetAtReminders = models_at(REMINDERS, "EquipmentAsset")[0]
    asset = AssetAtReminders.objects.create(
        equipment_type_id=seeded["type"].pk, inventory_number="MIG-REM-2",
    )
    now = timezone.now()
    loan = LoanAtReminders.objects.create(
        asset_id=asset.pk, member_id=seeded["member"].pk,
        issued_at=now - timedelta(days=2), due_at=now - timedelta(hours=1),
        issued_by_id=seeded["user"].pk, status="active",
    )
    notice = Notice.objects.create(
        loan=loan, decision=None, decision_revision=0, kind="loan_overdue",
        recipient_kind="member", reminder_due_at=loan.due_at,
        reminder_scheduled_for=loan.due_at,
    )
    assert notice.legacy_reminder is False
    with pytest.raises(RuntimeError, match="#88 reminder"):
        migrate(PREVIOUS)
    assert applied_contains(REMINDERS)
    event = EventAtReminders.objects.create(
        loan=loan, actor=None, action="due_soon_reminder",
        details={"due_at": loan.due_at.isoformat(),
                 "scheduled_for": (loan.due_at - timedelta(hours=24)).isoformat()},
    )
    notice.delete()
    with pytest.raises(RuntimeError, match="#88 reminder"):
        migrate(PREVIOUS)
    assert applied_contains(REMINDERS)
    with connection.cursor() as cursor:
        cursor.execute("DELETE FROM equipment_loanevent WHERE id = %s", [str(event.pk)])
    return notice.pk


@pytest.mark.django_db(transaction=True)
def test_reminder_migration_backfills_constraints_and_guards_reverse():
    assert connection.vendor == "postgresql"
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    try:
        migrate(PREVIOUS)
        seeded = seed_87_data()
        migrate(REMINDERS)
        assert applied_contains(REMINDERS)
        assert {
            "equipment_equipmentremindersettings",
            "equipment_equipmentremindersettingsaudit",
            "equipment_equipmentexportrun",
        } <= set(connection.introspection.table_names())
        constraints = constraint_names()
        assert "equipment_notice_one_overdue_per_cycle" in constraints
        assert "equipment_notice_one_due_soon_per_cycle" in constraints
        assert "equipment_notice_reminder_fields_pair" in constraints
        assert "equipment_notice_one_overdue_per_loan" not in constraints
        Notice, LoanAtReminders, EventAtReminders = models_at(
            REMINDERS, "EquipmentNotice", "Loan", "LoanEvent",
        )
        notice = Notice.objects.get(pk=seeded["notice"].pk)
        loan = Loan.objects.get(pk=seeded["loan"].pk)
        assert notice.reminder_due_at == loan.due_at
        assert notice.reminder_scheduled_for == loan.due_at
        assert notice.legacy_reminder is True
        assert EquipmentType.objects.filter(pk=seeded["type"].pk).exists()
        assert EquipmentAudit.objects.filter(pk=seeded["audit"].pk).exists()
        settings_row, audit, second, due_soon = assert_settings_and_slot_constraints(
            seeded, loan, Notice, LoanAtReminders,
        )
        assert second.legacy_reminder is False and due_soon.legacy_reminder is False
        with pytest.raises(RuntimeError, match="reminder"):
            migrate(PREVIOUS)
        assert applied_contains(REMINDERS)
        assert EquipmentReminderSettings.objects.filter(pk=settings_row.pk).exists()
        due_soon.delete()
        second.delete()
        audit.delete()
        settings_row.delete()
        new_notice_id = assert_new_88_reminder_guard(
            seeded, Notice, LoanAtReminders, EventAtReminders,
        )
        migrate(PREVIOUS)
        assert not applied_contains(REMINDERS)
        assert "equipment_equipmentremindersettings" not in connection.introspection.table_names()
        OldNotice = models_at(PREVIOUS, "EquipmentNotice")[0]
        assert OldNotice.objects.get(pk=seeded["notice"].pk).loan_id == loan.pk
        migrate(REMINDERS)
        assert applied_contains(REMINDERS)
        NoteAtReminders = models_at(REMINDERS, "EquipmentNotice")[0]
        notice = NoteAtReminders.objects.get(pk=seeded["notice"].pk)
        assert notice.reminder_due_at == loan.due_at
        assert notice.reminder_scheduled_for == loan.due_at
        assert notice.legacy_reminder is True
        assert not NoteAtReminders.objects.filter(pk=new_notice_id).exists()
    finally:
        migrate(*latest)
