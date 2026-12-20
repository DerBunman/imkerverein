# Harden transfer old/new target checks and ledger link consistency.

from django.db import migrations

INVALID_TRANSFER_SQL = """
SELECT t.id
  FROM cashbook_cashtransfer t
 WHERE (SELECT COUNT(*) FROM cashbook_cashentry e WHERE e.transfer_id = t.id) <> 2
    OR (SELECT COUNT(*)
          FROM cashbook_cashentry e
         WHERE e.transfer_id = t.id
           AND e.category = 'transfer'
           AND e.amount_cents = t.amount_cents
           AND e.booking_date = t.booking_date
           AND e.direction = 'out'
           AND e.account_id = t.from_account_id) <> 1
    OR (SELECT COUNT(*)
          FROM cashbook_cashentry e
         WHERE e.transfer_id = t.id
           AND e.category = 'transfer'
           AND e.amount_cents = t.amount_cents
           AND e.booking_date = t.booking_date
           AND e.direction = 'in'
           AND e.account_id = t.to_account_id) <> 1
 LIMIT 1
"""

INVALID_LEDGER_SQL = """
SELECT e.id
  FROM cashbook_cashentry e
  LEFT JOIN cashbook_cashledgerlink l ON l.entry_id = e.id
 WHERE (
        (e.payment_id IS NOT NULL OR e.refund_id IS NOT NULL)
        AND (
            l.id IS NULL
            OR l.payment_id IS DISTINCT FROM e.payment_id
            OR l.refund_id IS DISTINCT FROM e.refund_id
        )
       )
    OR (
        e.payment_id IS NULL AND e.refund_id IS NULL AND l.id IS NOT NULL
       )
 LIMIT 1
"""


def validate_existing(apps, schema_editor):
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(INVALID_TRANSFER_SQL)
        if cursor.fetchone() is not None:
            raise RuntimeError(
                "Cashbook migration aborted: transfer without exactly two matching legs.",
            )
        cursor.execute(INVALID_LEDGER_SQL)
        if cursor.fetchone() is not None:
            raise RuntimeError(
                "Cashbook migration aborted: ledger entry and CashLedgerLink mismatch.",
            )


def guard_reverse(apps, schema_editor):
    alias = schema_editor.connection.alias
    for name in (
        "CashAccount", "CashPeriodEvent", "CashReconciliation", "CashTransfer",
        "CashEntry", "CashAudit", "FinanceExportRun", "CashLedgerLink",
    ):
        if apps.get_model("cashbook", name).objects.using(alias).exists():
            raise RuntimeError("Rollback would remove cashbook referential safeguards on populated data.")


CREATE_HARDENING = """
CREATE OR REPLACE FUNCTION cashbook_check_transfer_entry() RETURNS trigger AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        PERFORM cashbook_validate_transfer_pair(OLD.transfer_id);
    END IF;
    IF TG_OP IN ('INSERT', 'UPDATE') THEN
        PERFORM cashbook_validate_transfer_pair(NEW.transfer_id);
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION cashbook_check_transfer_row() RETURNS trigger AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        PERFORM cashbook_validate_transfer_pair(OLD.id);
    END IF;
    IF TG_OP IN ('INSERT', 'UPDATE') THEN
        PERFORM cashbook_validate_transfer_pair(NEW.id);
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION cashbook_validate_ledger_entry(check_id uuid) RETURNS void AS $$
DECLARE
    e record;
    l record;
BEGIN
    IF check_id IS NULL THEN
        RETURN;
    END IF;
    SELECT * INTO e FROM cashbook_cashentry WHERE id = check_id;
    IF NOT FOUND THEN
        RETURN;
    END IF;
    SELECT * INTO l FROM cashbook_cashledgerlink WHERE entry_id = check_id;
    IF e.payment_id IS NULL AND e.refund_id IS NULL THEN
        IF FOUND THEN
            RAISE EXCEPTION 'Kassenbeleg % ohne Ledger-Bezug darf keine Ledger-Verknüpfung haben.', check_id
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN;
    END IF;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Kassenbeleg % benötigt eine Ledger-Verknüpfung.', check_id
            USING ERRCODE = 'check_violation';
    END IF;
    IF l.payment_id IS DISTINCT FROM e.payment_id
       OR l.refund_id IS DISTINCT FROM e.refund_id THEN
        RAISE EXCEPTION 'Ledger-Verknüpfung von Kassenbeleg % passt nicht zum Beleg.', check_id
            USING ERRCODE = 'check_violation';
    END IF;
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION cashbook_check_ledger_entry() RETURNS trigger AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        PERFORM cashbook_validate_ledger_entry(OLD.id);
    END IF;
    IF TG_OP IN ('INSERT', 'UPDATE') THEN
        PERFORM cashbook_validate_ledger_entry(NEW.id);
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION cashbook_check_ledger_link() RETURNS trigger AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        PERFORM cashbook_validate_ledger_entry(OLD.entry_id);
    END IF;
    IF TG_OP IN ('INSERT', 'UPDATE') THEN
        PERFORM cashbook_validate_ledger_entry(NEW.entry_id);
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

CREATE CONSTRAINT TRIGGER cashbook_ledger_entry_consistency
AFTER INSERT OR UPDATE OR DELETE ON cashbook_cashentry
DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION cashbook_check_ledger_entry();

CREATE CONSTRAINT TRIGGER cashbook_ledger_link_consistency
AFTER INSERT OR UPDATE OR DELETE ON cashbook_cashledgerlink
DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION cashbook_check_ledger_link();
"""

REVERSE_HARDENING = """
DROP TRIGGER IF EXISTS cashbook_ledger_link_consistency ON cashbook_cashledgerlink;
DROP TRIGGER IF EXISTS cashbook_ledger_entry_consistency ON cashbook_cashentry;
DROP FUNCTION IF EXISTS cashbook_check_ledger_link();
DROP FUNCTION IF EXISTS cashbook_check_ledger_entry();
DROP FUNCTION IF EXISTS cashbook_validate_ledger_entry(uuid);

CREATE OR REPLACE FUNCTION cashbook_check_transfer_entry() RETURNS trigger AS $$
BEGIN
    PERFORM cashbook_validate_transfer_pair(COALESCE(NEW.transfer_id, OLD.transfer_id));
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION cashbook_check_transfer_row() RETURNS trigger AS $$
BEGIN
    PERFORM cashbook_validate_transfer_pair(COALESCE(NEW.id, OLD.id));
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
"""


class Migration(migrations.Migration):

    dependencies = [
        ("cashbook", "0002_cashbook_hardening"),
    ]

    operations = [
        migrations.RunPython(validate_existing, migrations.RunPython.noop),
        migrations.RunSQL(CREATE_HARDENING, REVERSE_HARDENING),
        migrations.RunPython(migrations.RunPython.noop, guard_reverse),
    ]
