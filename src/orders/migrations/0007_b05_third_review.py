from django.db import migrations, models
from django.db.models import F, Q

MAX_CENTS = 10**12
MAX_QUANTITY = 1_000_000


def replace_correction_trigger(apps, schema_editor):
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("DROP TRIGGER IF EXISTS orders_orderitemcorrection_guard ON orders_orderitemcorrection;")
        cursor.execute("DROP FUNCTION IF EXISTS orders_guard_orderitemcorrection();")
        cursor.execute("""
            CREATE FUNCTION orders_guard_orderitemcorrection() RETURNS trigger AS $$
            DECLARE
                v_item_order uuid;
                v_amendment_order uuid;
                v_ordered integer;
                v_price bigint;
                v_total bigint;
                v_current bigint;
                v_effective bigint;
            BEGIN
                SELECT order_id, quantity, unit_price_cents
                  INTO v_item_order, v_ordered, v_price
                  FROM orders_orderitem WHERE id = NEW.order_item_id FOR UPDATE;
                IF v_item_order IS NULL THEN
                    RAISE EXCEPTION 'Bestellposition fehlt.' USING ERRCODE = 'check_violation';
                END IF;
                SELECT order_id INTO v_amendment_order
                  FROM orders_orderamendment WHERE id = NEW.amendment_id;
                IF v_amendment_order IS NULL THEN
                    RAISE EXCEPTION 'Bestellkorrektur fehlt.' USING ERRCODE = 'check_violation';
                END IF;
                IF v_amendment_order <> v_item_order THEN
                    RAISE EXCEPTION 'Korrektur und Bestellposition gehören nicht zur selben Bestellung.'
                      USING ERRCODE = 'check_violation';
                END IF;
                IF v_price IS NULL OR NEW.unit_price_cents <> v_price THEN
                    RAISE EXCEPTION 'Einzelpreis muss dem unveränderlichen Positions-Snapshot entsprechen.'
                      USING ERRCODE = 'check_violation';
                END IF;
                IF NEW.amount_delta_cents <> NEW.quantity_delta * NEW.unit_price_cents THEN
                    RAISE EXCEPTION 'Betragsdeltas müssen dem Einzelpreis-Snapshot entsprechen.'
                      USING ERRCODE = 'check_violation';
                END IF;
                SELECT COALESCE(SUM(quantity_delta), 0) INTO v_total
                  FROM orders_orderitemcorrection WHERE order_item_id = NEW.order_item_id;
                v_current := v_ordered + v_total;
                IF NEW.before_quantity <> v_current THEN
                    RAISE EXCEPTION 'Vorher-Menge muss dem aktuellen wirksamen Bestand entsprechen.'
                      USING ERRCODE = 'check_violation';
                END IF;
                v_effective := v_current + NEW.quantity_delta;
                IF NEW.after_quantity <> v_effective THEN
                    RAISE EXCEPTION 'Nachher-Menge ist inkonsistent.'
                      USING ERRCODE = 'check_violation';
                END IF;
                IF v_effective < 0 THEN
                    RAISE EXCEPTION 'Wirksame Bestellmenge darf nicht negativ werden.'
                      USING ERRCODE = 'check_violation';
                END IF;
                IF v_effective > 1000000 THEN
                    RAISE EXCEPTION 'Wirksame Bestellmenge überschreitet die zulässige Höchstmenge.'
                      USING ERRCODE = 'check_violation';
                END IF;
                RETURN NEW;
            END;
            $$ LANGUAGE plpgsql;
            CREATE TRIGGER orders_orderitemcorrection_guard
            BEFORE INSERT ON orders_orderitemcorrection
            FOR EACH ROW EXECUTE FUNCTION orders_guard_orderitemcorrection();
        """)


def restore_old_trigger(apps, schema_editor):
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("DROP TRIGGER IF EXISTS orders_orderitemcorrection_guard ON orders_orderitemcorrection;")
        cursor.execute("DROP FUNCTION IF EXISTS orders_guard_orderitemcorrection();")
        cursor.execute("""
            CREATE FUNCTION orders_guard_orderitemcorrection() RETURNS trigger AS $$
            DECLARE
                v_ordered integer;
                v_total bigint;
                v_effective bigint;
            BEGIN
                SELECT quantity INTO v_ordered
                  FROM orders_orderitem WHERE id = NEW.order_item_id FOR UPDATE;
                IF v_ordered IS NULL THEN
                    RAISE EXCEPTION 'Bestellposition fehlt.' USING ERRCODE = 'check_violation';
                END IF;
                SELECT COALESCE(SUM(quantity_delta), 0) INTO v_total
                  FROM orders_orderitemcorrection WHERE order_item_id = NEW.order_item_id;
                v_effective := v_ordered + v_total + NEW.quantity_delta;
                IF v_effective < 1 THEN
                    RAISE EXCEPTION 'Wirksame Bestellmenge darf nicht unter 1 fallen.'
                      USING ERRCODE = 'check_violation';
                END IF;
                IF v_effective > 1000000 THEN
                    RAISE EXCEPTION 'Wirksame Bestellmenge überschreitet die zulässige Höchstmenge.'
                      USING ERRCODE = 'check_violation';
                END IF;
                RETURN NEW;
            END;
            $$ LANGUAGE plpgsql;
            CREATE TRIGGER orders_orderitemcorrection_guard
            BEFORE INSERT ON orders_orderitemcorrection
            FOR EACH ROW EXECUTE FUNCTION orders_guard_orderitemcorrection();
        """)


def backfill_legacy_shortfalls(apps, schema_editor):
    model = apps.get_model("orders", "OrderShortfallCredit")
    alias = schema_editor.connection.alias
    # Existing credits predate the explicit final-delivery proof requirement.
    # Mark them as legacy without inventing historical evidence.
    model.objects.using(alias).update(
        legacy_without_evidence=True,
        final_short_delivery_confirmed=False,
        short_delivery_reference="",
    )


def guard_reverse(apps, schema_editor):
    alias = schema_editor.connection.alias
    if apps.get_model("orders", "Order").objects.using(alias).exists():
        raise RuntimeError("Rollback would discard collective order data and third-review invariants.")


class Migration(migrations.Migration):

    dependencies = [
        ("orders", "0006_order_item_corrections"),
    ]

    operations = [
        migrations.AlterField(
            model_name="order",
            name="pickup_status",
            field=models.CharField(
                choices=[("not_ready", "Noch nicht bereit"), ("ready", "Abholbereit"),
                         ("collected", "Abgeholt"), ("shortfall", "Fehlmenge ausgeglichen")],
                default="not_ready", max_length=12,
            ),
        ),
        migrations.RemoveConstraint(model_name="order", name="orders_order_pickup_valid"),
        migrations.RemoveConstraint(model_name="order", name="orders_order_confirmation_pair"),
        migrations.AddConstraint(
            model_name="order",
            constraint=models.CheckConstraint(
                condition=Q(pickup_status__in=("not_ready", "ready", "collected", "shortfall")),
                name="orders_order_pickup_valid",
            ),
        ),
        migrations.AddConstraint(
            model_name="order",
            constraint=models.CheckConstraint(
                condition=(
                    Q(status="reserved", pickup_status="not_ready", confirmed_at__isnull=True,
                      confirmed_by__isnull=True, total_cents__isnull=True, due_on__isnull=True,
                      payment_receivable__isnull=True, fulfilled_at__isnull=True,
                      fulfilled_by__isnull=True)
                    | Q(status="confirmed", pickup_status__in=("not_ready", "ready"),
                        confirmed_at__isnull=False, confirmed_by__isnull=False, total_cents__isnull=False,
                        total_cents__gte=1, due_on__isnull=False, payment_receivable__isnull=False,
                        fulfilled_at__isnull=True, fulfilled_by__isnull=True)
                    | Q(status="fulfilled", pickup_status__in=("collected", "shortfall"),
                        confirmed_at__isnull=False,
                        confirmed_by__isnull=False, total_cents__isnull=False, total_cents__gte=1,
                        due_on__isnull=False, payment_receivable__isnull=False,
                        fulfilled_at__isnull=False, fulfilled_by__isnull=False)
                    | Q(status="cancelled")
                ),
                name="orders_order_confirmation_pair",
            ),
        ),
        migrations.RemoveConstraint(model_name="orderitem", name="orders_item_quantity"),
        migrations.RemoveConstraint(model_name="orderitem", name="orders_item_price_pair"),
        migrations.AddConstraint(
            model_name="orderitem",
            constraint=models.CheckConstraint(
                condition=Q(quantity__gte=0, quantity__lte=MAX_QUANTITY),
                name="orders_item_quantity",
            ),
        ),
        migrations.AddConstraint(
            model_name="orderitem",
            constraint=models.CheckConstraint(
                condition=(
                    Q(unit_price_cents__isnull=True, line_total_cents__isnull=True)
                    | Q(unit_price_cents__isnull=False, unit_price_cents__gte=1,
                        unit_price_cents__lte=MAX_CENTS, line_total_cents__isnull=False,
                        line_total_cents__gte=0, line_total_cents__lte=MAX_CENTS)
                ),
                name="orders_item_price_pair",
            ),
        ),
        migrations.RemoveConstraint(model_name="orderitemcorrection", name="orders_item_correction_quantities"),
        migrations.AddConstraint(
            model_name="orderitemcorrection",
            constraint=models.CheckConstraint(
                condition=Q(before_quantity__gte=0, before_quantity__lte=MAX_QUANTITY)
                & Q(after_quantity__gte=0, after_quantity__lte=MAX_QUANTITY),
                name="orders_item_correction_quantities",
            ),
        ),
        migrations.AddConstraint(
            model_name="orderitemcorrection",
            constraint=models.CheckConstraint(
                condition=Q(amount_delta_cents=F("quantity_delta") * F("unit_price_cents")),
                name="orders_item_correction_amount_match",
            ),
        ),
        migrations.AddConstraint(
            model_name="orderamendment",
            constraint=models.CheckConstraint(
                condition=Q(delta_cents=F("total_after_cents") - F("total_before_cents")),
                name="orders_amendment_delta_pair",
            ),
        ),
        migrations.AddField(
            model_name="ordershortfallcredit",
            name="short_delivery_reference",
            field=models.CharField(blank=True, default="", max_length=160),
        ),
        migrations.AddField(
            model_name="ordershortfallcredit",
            name="final_short_delivery_confirmed",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="ordershortfallcredit",
            name="legacy_without_evidence",
            field=models.BooleanField(default=False),
        ),
        migrations.RunPython(backfill_legacy_shortfalls, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="ordershortfallcredit",
            constraint=models.CheckConstraint(
                condition=(
                    Q(legacy_without_evidence=True,
                      final_short_delivery_confirmed=False, short_delivery_reference="")
                    | (Q(legacy_without_evidence=False,
                         final_short_delivery_confirmed=True)
                       & ~Q(short_delivery_reference=""))
                ),
                name="orders_shortfall_final_delivery_proof",
            ),
        ),
        migrations.RunPython(replace_correction_trigger, restore_old_trigger),
        migrations.RunPython(migrations.RunPython.noop, guard_reverse),
    ]
