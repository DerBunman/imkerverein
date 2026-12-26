import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def create_correction_trigger(apps, schema_editor):
    with schema_editor.connection.cursor() as cursor:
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


def drop_correction_trigger(apps, schema_editor):
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("DROP TRIGGER IF EXISTS orders_orderitemcorrection_guard ON orders_orderitemcorrection;")
        cursor.execute("DROP FUNCTION IF EXISTS orders_guard_orderitemcorrection();")


def guard_correction_reverse(apps, schema_editor):
    alias = schema_editor.connection.alias
    if (
        apps.get_model("orders", "OrderAmendment").objects.using(alias).exists()
        or apps.get_model("orders", "OrderItemCorrection").objects.using(alias).exists()
        or apps.get_model("orders", "Order").objects.using(alias).exists()
    ):
        raise RuntimeError("Rollback would discard collective order data and amendments.")


class Migration(migrations.Migration):

    dependencies = [
        ("orders", "0005_order_shortfall_credit"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="OrderAmendment",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("source", models.CharField(choices=[("member", "Mitglied"), ("verwaltung", "Verwaltung")], max_length=12)),
                ("reason", models.CharField(max_length=300)),
                ("total_before_cents", models.PositiveBigIntegerField()),
                ("total_after_cents", models.PositiveBigIntegerField()),
                ("delta_cents", models.BigIntegerField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "actor",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT, related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "adjustment",
                    models.ForeignKey(
                        blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                        related_name="order_amendments", to="payments.receivableadjustment",
                    ),
                ),
                (
                    "order",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="amendments", to="orders.order",
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(("reason", ""), _negated=True),
                        name="orders_amendment_reason_nonempty",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("source__in", ("member", "verwaltung"))),
                        name="orders_amendment_source_valid",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            ("total_before_cents__gte", 1), ("total_before_cents__lte", 1000000000000),
                            ("total_after_cents__gte", 1), ("total_after_cents__lte", 1000000000000),
                        ),
                        name="orders_amendment_totals",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            ("delta_cents__gte", -1000000000000),
                            ("delta_cents__lte", 1000000000000),
                        ),
                        name="orders_amendment_delta_range",
                    ),
                ],
                "indexes": [
                    models.Index(fields=["order", "created_at"], name="orders_amendment_order_created"),
                ],
            },
        ),
        migrations.CreateModel(
            name="OrderItemCorrection",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("quantity_delta", models.IntegerField()),
                ("before_quantity", models.PositiveIntegerField()),
                ("after_quantity", models.PositiveIntegerField()),
                ("unit_price_cents", models.PositiveBigIntegerField()),
                ("amount_delta_cents", models.BigIntegerField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "amendment",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="item_corrections", to="orders.orderamendment",
                    ),
                ),
                (
                    "order_item",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="corrections", to="orders.orderitem",
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(("quantity_delta", 0), _negated=True),
                            ("quantity_delta__gte", -1000000),
                            ("quantity_delta__lte", 1000000),
                        ),
                        name="orders_item_correction_quantity_delta",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            ("before_quantity__gte", 1), ("before_quantity__lte", 1000000),
                            ("after_quantity__gte", 1), ("after_quantity__lte", 1000000),
                        ),
                        name="orders_item_correction_quantities",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("after_quantity", models.F("before_quantity") + models.F("quantity_delta"))),
                        name="orders_item_correction_pair",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("unit_price_cents__gte", 1), ("unit_price_cents__lte", 1000000000000)),
                        name="orders_item_correction_price",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(("amount_delta_cents", 0), _negated=True),
                            ("amount_delta_cents__gte", -1000000000000),
                            ("amount_delta_cents__lte", 1000000000000),
                        ),
                        name="orders_item_correction_amount",
                    ),
                ],
                "indexes": [
                    models.Index(fields=["order_item", "created_at"], name="orders_item_corr_item_created"),
                    models.Index(fields=["amendment"], name="orders_item_corr_amendment"),
                ],
            },
        ),
        migrations.RunPython(create_correction_trigger, drop_correction_trigger),
        migrations.RunPython(migrations.RunPython.noop, guard_correction_reverse),
    ]
