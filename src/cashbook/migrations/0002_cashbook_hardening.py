# Hardening #66-cash/#67: opening proof, period chain link, active ledger links,
# and transfer-pair database trigger.

import uuid

import django.db.models.deletion
from django.db import migrations, models


def backfill_hardening(apps, schema_editor):
    alias = schema_editor.connection.alias
    PeriodEvent = apps.get_model("cashbook", "CashPeriodEvent")
    Entry = apps.get_model("cashbook", "CashEntry")
    Link = apps.get_model("cashbook", "CashLedgerLink")
    for event in PeriodEvent.objects.using(alias).filter(kind="reopen", reopens__isnull=True).order_by(
        "account_id", "year", "pk",
    ):
        previous = PeriodEvent.objects.using(alias).filter(
            account_id=event.account_id, year=event.year, kind="close", pk__lt=event.pk,
        ).order_by("-pk").first()
        if previous is None:
            raise RuntimeError("Reopen event without a previous close event cannot be migrated.")
        PeriodEvent.objects.using(alias).filter(pk=event.pk).update(reopens_id=previous.pk)
    for entry in Entry.objects.using(alias).filter(
        models.Q(payment__isnull=False) | models.Q(refund__isnull=False),
    ).order_by("pk"):
        if Link.objects.using(alias).filter(entry_id=entry.pk).exists():
            continue
        reversal = Entry.objects.using(alias).filter(reversal_of_id=entry.pk).order_by("pk").first()
        Link.objects.using(alias).create(
            entry_id=entry.pk, payment_id=entry.payment_id, refund_id=entry.refund_id,
            released_by_id=reversal.pk if reversal is not None else None,
        )


def guard_reverse(apps, schema_editor):
    alias = schema_editor.connection.alias
    for name in (
        "CashAccount", "CashPeriodEvent", "CashReconciliation", "CashTransfer",
        "CashEntry", "CashAudit", "FinanceExportRun", "CashLedgerLink",
    ):
        if apps.get_model("cashbook", name).objects.using(alias).exists():
            raise RuntimeError("Rollback would discard cashbook, ledger links or finance export data.")


CREATE_TRIGGERS = """
CREATE FUNCTION cashbook_validate_transfer_pair(check_id uuid) RETURNS void AS $$
DECLARE
    t record;
    total integer;
    out_count integer;
    in_count integer;
BEGIN
    IF check_id IS NULL THEN
        RETURN;
    END IF;
    SELECT * INTO t FROM cashbook_cashtransfer WHERE id = check_id;
    IF NOT FOUND THEN
        RETURN;
    END IF;
    SELECT COUNT(*),
           COUNT(*) FILTER (
               WHERE e.category = 'transfer'
                 AND e.amount_cents = t.amount_cents
                 AND e.booking_date = t.booking_date
                 AND e.direction = 'out'
                 AND e.account_id = t.from_account_id
           ),
           COUNT(*) FILTER (
               WHERE e.category = 'transfer'
                 AND e.amount_cents = t.amount_cents
                 AND e.booking_date = t.booking_date
                 AND e.direction = 'in'
                 AND e.account_id = t.to_account_id
           )
      INTO total, out_count, in_count
      FROM cashbook_cashentry e
     WHERE e.transfer_id = t.id;
    IF total <> 2 OR out_count <> 1 OR in_count <> 1 THEN
        RAISE EXCEPTION 'Umbuchung % benötigt genau zwei passende Belege (Abgang Quellkonto, Zugang Zielkonto).',
            t.id USING ERRCODE = 'check_violation';
    END IF;
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION cashbook_check_transfer_entry() RETURNS trigger AS $$
BEGIN
    PERFORM cashbook_validate_transfer_pair(COALESCE(NEW.transfer_id, OLD.transfer_id));
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION cashbook_check_transfer_row() RETURNS trigger AS $$
BEGIN
    PERFORM cashbook_validate_transfer_pair(COALESCE(NEW.id, OLD.id));
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

CREATE CONSTRAINT TRIGGER cashbook_transfer_leg_pair_entry
AFTER INSERT OR UPDATE OR DELETE ON cashbook_cashentry
DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION cashbook_check_transfer_entry();

CREATE CONSTRAINT TRIGGER cashbook_transfer_leg_pair_transfer
AFTER INSERT OR UPDATE OR DELETE ON cashbook_cashtransfer
DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION cashbook_check_transfer_row();
"""

DROP_TRIGGERS = """
DROP TRIGGER IF EXISTS cashbook_transfer_leg_pair_entry ON cashbook_cashentry;
DROP TRIGGER IF EXISTS cashbook_transfer_leg_pair_transfer ON cashbook_cashtransfer;
DROP FUNCTION IF EXISTS cashbook_check_transfer_entry();
DROP FUNCTION IF EXISTS cashbook_check_transfer_row();
DROP FUNCTION IF EXISTS cashbook_validate_transfer_pair(uuid);
"""


class Migration(migrations.Migration):

    dependencies = [
        ("cashbook", "0001_initial"),
        ("payments", "0006_payment_member_correction"),
        ("accounts", "0027_payments_export_permission"),
    ]

    operations = [
        migrations.AddField(
            model_name="cashaccount",
            name="opening_reference",
            field=models.CharField(blank=True, default="", max_length=160),
        ),
        migrations.AddField(
            model_name="cashperiodevent",
            name="reopens",
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                related_name="reopenings", to="cashbook.cashperiodevent",
            ),
        ),
        migrations.CreateModel(
            name="CashLedgerLink",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("entry", models.OneToOneField(
                    on_delete=django.db.models.deletion.PROTECT, related_name="ledger_link",
                    to="cashbook.cashentry",
                )),
                ("payment", models.ForeignKey(
                    blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                    related_name="cashbook_links", to="payments.payment",
                )),
                ("refund", models.ForeignKey(
                    blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                    related_name="cashbook_links", to="payments.refund",
                )),
                ("released_by", models.OneToOneField(
                    blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                    related_name="released_ledger_link", to="cashbook.cashentry",
                )),
            ],
        ),
        migrations.RemoveConstraint(model_name="cashentry", name="cashbook_entry_payment_unique"),
        migrations.RemoveConstraint(model_name="cashentry", name="cashbook_entry_refund_unique"),
        migrations.RunPython(backfill_hardening, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="cashledgerlink",
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(payment__isnull=False, refund__isnull=True)
                    | models.Q(payment__isnull=True, refund__isnull=False)
                ),
                name="cashbook_ledger_link_exactly_one",
            ),
        ),
        migrations.AddConstraint(
            model_name="cashledgerlink",
            constraint=models.UniqueConstraint(
                condition=models.Q(payment__isnull=False, released_by__isnull=True),
                fields=("payment",), name="cashbook_ledger_link_active_payment",
            ),
        ),
        migrations.AddConstraint(
            model_name="cashledgerlink",
            constraint=models.UniqueConstraint(
                condition=models.Q(refund__isnull=False, released_by__isnull=True),
                fields=("refund",), name="cashbook_ledger_link_active_refund",
            ),
        ),
        migrations.AddConstraint(
            model_name="cashperiodevent",
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(kind="close", reopens__isnull=True)
                    | models.Q(kind="reopen", reopens__isnull=False)
                ),
                name="cashbook_period_event_reopen_link",
            ),
        ),
        migrations.RunSQL(CREATE_TRIGGERS, DROP_TRIGGERS),
        migrations.RunPython(migrations.RunPython.noop, guard_reverse),
    ]
