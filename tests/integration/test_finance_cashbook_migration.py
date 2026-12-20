"""Rehearse the finance cash-book/export migration and permission guard on PostgreSQL."""
from uuid import uuid4

import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from accounts.models import DirectPermissionGrant, Role, RolePermission
from cashbook.models import (
    CashAccount,
    CashAudit,
    CashEntry,
    CashPeriodEvent,
    CashReconciliation,
    CashTransfer,
    FinanceExportRun,
)
from members.models import Member
from payments import ledger

CASHBOOK = ("cashbook", "0001_initial")
ACCOUNTS_OLD = ("accounts", "0026_circulars_send_permission")
ACCOUNTS_NEW = ("accounts", "0027_payments_export_permission")
CASHBOOK_TABLES = (
    "cashbook_cashaccount",
    "cashbook_cashperiodevent",
    "cashbook_cashreconciliation",
    "cashbook_cashtransfer",
    "cashbook_cashentry",
    "cashbook_cashledgerlink",
    "cashbook_cashaudit",
    "cashbook_financeexportrun",
)
EXPECTED_CONSTRAINTS = {
    "cashbook_account_name_ci_unique",
    "cashbook_account_kind_valid",
    "cashbook_ledger_link_exactly_one",
    "cashbook_ledger_link_active_payment",
    "cashbook_ledger_link_active_refund",
    "cashbook_entry_reversal_pair",
    "cashbook_entry_transfer_pair",
    "cashbook_entry_ledger_pair",
    "cashbook_entry_corrects_pair",
    "cashbook_transfer_accounts_distinct",
    "cashbook_period_event_consistent",
    "cashbook_period_event_reopen_link",
    "cashbook_recon_difference",
    "cashbook_export_format_valid",
}
EXISTING_RECEIVABLE_CENTS = 4321
EXPECTED_CASHBOOK_ACCOUNTS = 2


def migrate(*targets):
    MigrationExecutor(connection).migrate(list(targets))


def tables():
    return set(connection.introspection.table_names())


def constraint_names():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT conname FROM pg_constraint WHERE conrelid::regclass::text LIKE 'cashbook_%' "
            "UNION SELECT indexname FROM pg_indexes WHERE schemaname='public' "
            "AND tablename LIKE 'cashbook_%'",
        )
        return {row[0] for row in cursor.fetchall()}


def delete_cashbook_rows():
    with transaction.atomic(), connection.cursor() as cursor:
        for table in (
            "cashbook_cashledgerlink", "cashbook_cashaudit", "cashbook_financeexportrun",
            "cashbook_cashentry", "cashbook_cashtransfer", "cashbook_cashperiodevent",
            "cashbook_cashreconciliation", "cashbook_cashaccount",
        ):
            cursor.execute(f"DELETE FROM {table}")


def seed_unrelated_data():
    today = timezone.localdate()
    actor = get_user_model().objects.create_user("cashbook-migration@example.invalid")
    member = Member.objects.create(member_number="MIG-CASH-1", given_names="Demo", family_name="Kasse")
    receivable = ledger.issue_receivable(
        member=member, source="synthetic", reference="cashbook-migration-existing",
        amount_cents=EXISTING_RECEIVABLE_CENTS, description="Bestehende Forderung",
        due_on=today, actor=actor,
    )
    return actor, member, receivable


def seed_cashbook(actor):
    today = timezone.localdate()
    with transaction.atomic():
        bank = CashAccount.objects.create(
            name="Migrationsbank", kind="bank", opening_on=today, opening_cents=1000,
            opening_reference="Migrationsnachweis", submission_id=uuid4(), created_by=actor,
        )
        cash = CashAccount.objects.create(
            name="Migrationskasse", kind="cash", opening_on=today, opening_cents=100,
            opening_reference="Migrationsnachweis", submission_id=uuid4(), created_by=actor,
        )
        transfer = CashTransfer.objects.create(
            from_account=bank, to_account=cash, booking_date=today, amount_cents=50,
            purpose="Migration", submission_id=uuid4(), actor=actor,
        )
        entry = CashEntry.objects.create(
            account=bank, booking_date=today, amount_cents=100, direction="in", category="income",
            voucher_number=f"KB-{today.year}-000001", purpose="Migration",
            submission_id=uuid4(), actor=actor,
        )
        CashEntry.objects.create(
            account=bank, booking_date=today, amount_cents=50, direction="out", category="transfer",
            voucher_number=f"KB-{today.year}-000002", purpose="Migration", transfer=transfer,
            submission_id=uuid4(), actor=actor,
        )
        CashEntry.objects.create(
            account=cash, booking_date=today, amount_cents=50, direction="in", category="transfer",
            voucher_number=f"KB-{today.year}-000003", purpose="Migration", transfer=transfer,
            submission_id=uuid4(), actor=actor,
        )
        CashPeriodEvent.objects.create(
            account=bank, year=today.year, kind="close", balance_cents=1050,
            submission_id=uuid4(), actor=actor,
        )
        CashReconciliation.objects.create(
            account=bank, as_of_date=today, book_balance_cents=1050,
            actual_balance_cents=1000, difference_cents=-50, note="Migration",
            submission_id=uuid4(), actor=actor,
        )
        CashAudit.objects.create(actor=actor, account=bank, entry=entry, action="entry_create")
        FinanceExportRun.objects.create(
            actor=actor, file_format="csv", year=today.year, row_count=3,
            sections=[{"name": "Zahlung", "rows": 1}], filtered=True,
        )


@pytest.mark.django_db(transaction=True)
def test_cashbook_migration_preserves_data_and_guards_reverse():
    assert connection.vendor == "postgresql"
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    try:
        actor, member, receivable = seed_unrelated_data()
        migrate(("cashbook", None))
        assert not any(name.startswith("cashbook_") for name in tables())
        assert Member.objects.filter(pk=member.pk).exists()
        assert receivable.__class__.objects.filter(
            pk=receivable.pk, amount_cents=EXISTING_RECEIVABLE_CENTS,
        ).exists()
        migrate(*latest)
        assert set(CASHBOOK_TABLES) <= tables()
        assert constraint_names() >= EXPECTED_CONSTRAINTS
        assert Member.objects.filter(pk=member.pk).exists()
        assert receivable.__class__.objects.filter(
            pk=receivable.pk, amount_cents=EXISTING_RECEIVABLE_CENTS,
        ).exists()
        seed_cashbook(actor)
        with pytest.raises(RuntimeError, match="cashbook"):
            migrate(("cashbook", None))
        assert set(CASHBOOK_TABLES) <= tables()
        assert CashAccount.objects.count() == EXPECTED_CASHBOOK_ACCOUNTS
        assert FinanceExportRun.objects.count() == 1
        delete_cashbook_rows()
        migrate(("cashbook", None))
        assert not any(name.startswith("cashbook_") for name in tables())
        assert Member.objects.filter(pk=member.pk).exists()
        assert receivable.__class__.objects.filter(
            pk=receivable.pk, amount_cents=EXISTING_RECEIVABLE_CENTS,
        ).exists()
        migrate(*latest)
        assert set(CASHBOOK_TABLES) <= tables()
    finally:
        migrate(*latest)


@pytest.mark.django_db(transaction=True)
def test_export_permission_migration_preserves_grants_and_guards_reverse():
    assert connection.vendor == "postgresql"
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    try:
        actor = get_user_model().objects.create_user("export-migration@example.invalid")
        read_grant = DirectPermissionGrant.objects.create(user=actor, permission="payments.read")
        export_grant = DirectPermissionGrant.objects.create(user=actor, permission="payments.export")
        role = Role.objects.create(name="Export role migration")
        role_export = RolePermission.objects.create(role=role, permission="payments.export")
        migrate(("cashbook", None))
        with pytest.raises(RuntimeError, match="finance export"):
            migrate(ACCOUNTS_OLD)
        assert DirectPermissionGrant.objects.filter(pk=export_grant.pk).exists()
        assert RolePermission.objects.filter(pk=role_export.pk).exists()
        export_grant.delete()
        with pytest.raises(RuntimeError, match="finance export"):
            migrate(ACCOUNTS_OLD)
        assert RolePermission.objects.filter(pk=role_export.pk).exists()
        role_export.delete()
        migrate(ACCOUNTS_OLD)
        assert DirectPermissionGrant.objects.filter(pk=read_grant.pk, permission="payments.read").exists()
        with pytest.raises(IntegrityError), transaction.atomic():
            DirectPermissionGrant.objects.create(user=actor, permission="payments.export")
        migrate(ACCOUNTS_NEW)
        assert DirectPermissionGrant.objects.filter(pk=read_grant.pk, permission="payments.read").exists()
        recreated = DirectPermissionGrant.objects.create(user=actor, permission="payments.export")
        assert recreated.pk
        RolePermission.objects.create(role=role, permission="payments.export")
        migrate(*latest)
    finally:
        migrate(*latest)


@pytest.mark.django_db(transaction=True)
def test_cashbook_upgrade_rejects_legacy_single_leg_transfer():
    assert connection.vendor == "postgresql"
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    actor = get_user_model().objects.create_user("cashbook-invalid-upgrade@example.invalid")
    today = timezone.localdate()
    now = timezone.now()
    account_a, account_b = uuid4(), uuid4()
    transfer_id = uuid4()
    try:
        migrate(("cashbook", "0001_initial"))
        with transaction.atomic(), connection.cursor() as cursor:
            for account_id, name in ((account_a, "Altquelle"), (account_b, "Altziel")):
                cursor.execute(
                    """INSERT INTO cashbook_cashaccount
                       (id, name, kind, description, opening_on, opening_cents, is_active,
                        revision, submission_id, created_at, updated_at, created_by_id)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    [account_id, name, "bank", "", today, 1000, True, 0, uuid4(), now, now, actor.pk],
                )
            cursor.execute(
                """INSERT INTO cashbook_cashtransfer
                   (id, booking_date, amount_cents, reference, purpose, reason, submission_id,
                    created_at, actor_id, from_account_id, to_account_id, reversal_of_id)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                [transfer_id, today, 100, "", "Alt-Einzelbein", "", uuid4(), now,
                 actor.pk, account_a, account_b, None],
            )
            cursor.execute(
                """INSERT INTO cashbook_cashentry
                   (id, booking_date, amount_cents, direction, category, voucher_number,
                    reference, purpose, counterparty, reason, submission_id, created_at,
                    account_id, actor_id, corrects_id, payment_id, refund_id,
                    reversal_of_id, transfer_id)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                           %s, %s, %s, %s, %s)""",
                [uuid4(), today, 100, "out", "transfer", "KB-LEGACY-000001", "", "Alt-Einzelbein",
                 "", "", uuid4(), now, account_a, actor.pk, None, None, None, None, transfer_id],
            )
        with pytest.raises(RuntimeError, match="transfer"):
            migrate(*latest)
        migrate(("cashbook", "0002_cashbook_hardening"))
        delete_cashbook_rows()
    finally:
        if "cashbook_cashaccount" in tables():
            if "cashbook_cashledgerlink" in tables():
                delete_cashbook_rows()
            else:
                with transaction.atomic(), connection.cursor() as cursor:
                    for table in (
                        "cashbook_cashentry", "cashbook_cashtransfer",
                        "cashbook_cashperiodevent", "cashbook_cashreconciliation",
                        "cashbook_cashaudit", "cashbook_financeexportrun",
                        "cashbook_cashaccount",
                    ):
                        cursor.execute(f"DELETE FROM {table}")
        migrate(*latest)
