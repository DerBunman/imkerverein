# Make CashLedgerLink fully immutable at ORM and database level.

from django.db import migrations

INVALID_RELEASED_LINK_SQL = """
SELECT l.id
  FROM cashbook_cashledgerlink l
  JOIN cashbook_cashentry e ON e.id = l.entry_id
 WHERE l.released_by_id IS NOT NULL
   AND NOT EXISTS (
       SELECT 1
         FROM cashbook_cashentry r
        WHERE r.id = l.released_by_id
          AND r.category = 'reversal'
          AND r.reversal_of_id = l.entry_id
          AND r.account_id = e.account_id
          AND r.amount_cents = e.amount_cents
          AND r.direction <> e.direction
          AND r.payment_id IS NULL
          AND r.refund_id IS NULL
   )
 LIMIT 1
"""


def validate_existing(apps, schema_editor):
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(INVALID_RELEASED_LINK_SQL)
        if cursor.fetchone() is not None:
            raise RuntimeError(
                "Cashbook migration aborted: invalid CashLedgerLink release reference.",
            )


def guard_reverse(apps, schema_editor):
    alias = schema_editor.connection.alias
    for name in (
        "CashAccount", "CashPeriodEvent", "CashReconciliation", "CashTransfer",
        "CashEntry", "CashAudit", "FinanceExportRun", "CashLedgerLink",
    ):
        if apps.get_model("cashbook", name).objects.using(alias).exists():
            raise RuntimeError("Rollback would remove cashbook ledger-link safeguards on populated data.")


CREATE_HARDENING = """
CREATE FUNCTION cashbook_guard_ledger_link() RETURNS trigger AS $$
DECLARE
    e record;
    r record;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Ledger-Verknüpfung ist unveränderlich.' USING ERRCODE = 'check_violation';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.released_by_id IS NOT NULL THEN
            RAISE EXCEPTION 'Neue Ledger-Verknüpfung darf nicht vorab freigegeben sein.'
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.entry_id IS DISTINCT FROM OLD.entry_id
       OR NEW.payment_id IS DISTINCT FROM OLD.payment_id
       OR NEW.refund_id IS DISTINCT FROM OLD.refund_id
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'Felder der Ledger-Verknüpfung sind unveränderlich.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF OLD.released_by_id IS NOT NULL OR NEW.released_by_id IS NULL THEN
        RAISE EXCEPTION 'Ledger-Freigabe ist unveränderlich.' USING ERRCODE = 'check_violation';
    END IF;
    SELECT * INTO e FROM cashbook_cashentry WHERE id = OLD.entry_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Kassenbeleg der Ledger-Verknüpfung fehlt.' USING ERRCODE = 'check_violation';
    END IF;
    SELECT * INTO r FROM cashbook_cashentry WHERE id = NEW.released_by_id;
    IF NOT FOUND
       OR r.category <> 'reversal'
       OR r.reversal_of_id IS DISTINCT FROM OLD.entry_id
       OR r.account_id IS DISTINCT FROM e.account_id
       OR r.amount_cents IS DISTINCT FROM e.amount_cents
       OR r.direction = e.direction
       OR r.payment_id IS NOT NULL
       OR r.refund_id IS NOT NULL THEN
        RAISE EXCEPTION 'Ledger-Freigabe muss das Storno des verknüpften Belegs sein.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER cashbook_ledger_link_immutable
BEFORE INSERT OR UPDATE OR DELETE ON cashbook_cashledgerlink
FOR EACH ROW EXECUTE FUNCTION cashbook_guard_ledger_link();
"""

REVERSE_HARDENING = """
DROP TRIGGER IF EXISTS cashbook_ledger_link_immutable ON cashbook_cashledgerlink;
DROP FUNCTION IF EXISTS cashbook_guard_ledger_link();
"""


class Migration(migrations.Migration):

    dependencies = [
        ("cashbook", "0003_cashbook_referential_hardening"),
    ]

    operations = [
        migrations.RunPython(validate_existing, migrations.RunPython.noop),
        migrations.RunSQL(CREATE_HARDENING, REVERSE_HARDENING),
        migrations.RunPython(migrations.RunPython.noop, guard_reverse),
    ]
