import hashlib
import json
import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models
from django.utils import timezone


def _operative_digest(lines):
    payload = [
        {
            "campaign_product_id": str(line["campaign_product_id"]),
            "product_name": line["product_name"],
            "category_name": line["category_name"],
            "supplier_name": line["supplier_name"],
            "unit_name": line["unit_name"],
            "unit_abbreviation": line["unit_abbreviation"],
            "ordered_quantity": line["ordered_quantity"],
        }
        for line in sorted(
            lines,
            key=lambda value: (
                str(value["campaign_product_id"]), value["product_name"],
                value["category_name"], value["supplier_name"], value["unit_name"],
                value["unit_abbreviation"],
            ),
        )
    ]
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).digest()


def backfill_legacy_and_close_reason(apps, schema_editor):
    alias = schema_editor.connection.alias
    Order = apps.get_model("orders", "Order")
    OrderAudit = apps.get_model("orders", "OrderAudit")
    Supplier = apps.get_model("orders", "Supplier")
    OrderPickup = apps.get_model("fulfillment", "OrderPickup")
    Legacy = apps.get_model("fulfillment", "OrderPickupLegacy")
    OrderNotice = apps.get_model("fulfillment", "OrderNotice")
    SupplierOrder = apps.get_model("fulfillment", "SupplierOrder")
    SupplierOrderLine = apps.get_model("fulfillment", "SupplierOrderLine")

    supplier_rows = {supplier.pk: supplier for supplier in Supplier.objects.using(alias).all()}
    for order in SupplierOrder.objects.using(alias).iterator():
        lines = list(
            SupplierOrderLine.objects.using(alias).filter(supplier_order_id=order.pk).values(
                "campaign_product_id", "product_name", "category_name", "supplier_name",
                "unit_name", "unit_abbreviation", "ordered_quantity",
            )
        )
        SupplierOrder.objects.using(alias).filter(pk=order.pk).update(
            lines_digest=_operative_digest(lines),
        )
        supplier = supplier_rows.get(order.supplier_id) if order.supplier_id else None
        supplier_names = {line["supplier_name"] for line in lines}
        if order.supplier_id and (
            supplier is None or supplier.name != order.supplier_name
            or any(name != supplier.name for name in supplier_names)
        ):
            SupplierOrder.objects.using(alias).filter(pk=order.pk).update(supplier_id=None)

    picked_order_ids = OrderPickup.objects.using(alias).values_list("order_id", flat=True)
    legacy_ids = Order.objects.using(alias).filter(
        status="fulfilled", pickup_status="collected",
    ).exclude(pk__in=picked_order_ids).values_list("pk", flat=True)
    now = timezone.now()
    Legacy.objects.using(alias).bulk_create([
        Legacy(
            order_id=order_id, reason="pre_65_fulfilled",
            note="Abholung vor #65 dokumentiert; Mengen aus dem Bestellstatus übernommen.",
            marked_at=now,
        )
        for order_id in legacy_ids
    ])

    reasons = {}
    audits = OrderAudit.objects.using(alias).filter(
        action__in=("order_pickup_notice_handled", "order_pickup_notice_closed"),
    )
    for audit in audits.iterator():
        details = audit.details if isinstance(audit.details, dict) else {}
        notice_id = details.get("notice_id")
        if not isinstance(notice_id, str):
            continue
        reason = "manual" if audit.action == "order_pickup_notice_handled" else details.get("reason")
        if reason in {"manual", "order_cancelled", "pickup_completed"}:
            reasons[notice_id] = reason
    for notice_id, reason in reasons.items():
        OrderNotice.objects.using(alias).filter(
            pk=notice_id, state="done", close_reason="",
        ).update(close_reason=reason)


def guard_reverse(apps, schema_editor):
    alias = schema_editor.connection.alias
    for name in (
        "SupplierOrder", "SupplierOrderLine", "SupplierOrderCorrection",
        "SupplierOrderCorrectionLine", "GoodsReceipt", "GoodsReceiptLine",
        "OrderPickup", "OrderPickupLine", "OrderPickupLegacy", "OrderNotice",
        "FulfillmentAudit", "FulfillmentExportRun",
    ):
        if apps.get_model("fulfillment", name).objects.using(alias).exists():
            raise RuntimeError("Rollback would discard fulfillment data.")


CREATE_TRIGGERS = """
CREATE FUNCTION fulfillment_guard_goodsreceiptline() RETURNS trigger AS $$
DECLARE
    v_kind varchar;
    v_receipt_order uuid;
    v_line_order uuid;
    v_total bigint;
BEGIN
    SELECT kind, supplier_order_id INTO v_kind, v_receipt_order
      FROM fulfillment_goodsreceipt WHERE id = NEW.receipt_id;
    IF v_kind IS NULL THEN
        RAISE EXCEPTION 'Wareneingangsbeleg fehlt.' USING ERRCODE = 'foreign_key_violation';
    END IF;
    IF NEW.kind <> v_kind THEN
        RAISE EXCEPTION 'Belegart der Wareneingangsposition muss zur Belegart passen.'
          USING ERRCODE = 'check_violation';
    END IF;
    SELECT supplier_order_id INTO v_line_order
      FROM fulfillment_supplierorderline WHERE id = NEW.supplier_order_line_id FOR UPDATE;
    IF v_line_order IS NULL OR v_line_order <> v_receipt_order THEN
        RAISE EXCEPTION 'Wareneingangsposition gehört nicht zum Lieferbeleg.'
          USING ERRCODE = 'check_violation';
    END IF;
    SELECT COALESCE(SUM(quantity_delta), 0) INTO v_total
      FROM fulfillment_goodsreceiptline WHERE supplier_order_line_id = NEW.supplier_order_line_id;
    IF v_total + NEW.quantity_delta < 0 THEN
        RAISE EXCEPTION 'Wareneingangsmenge darf nicht negativ werden.'
          USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER fulfillment_goodsreceiptline_guard
BEFORE INSERT ON fulfillment_goodsreceiptline
FOR EACH ROW EXECUTE FUNCTION fulfillment_guard_goodsreceiptline();

CREATE FUNCTION fulfillment_guard_supplierordercorrectionline() RETURNS trigger AS $$
DECLARE
    v_correction_order uuid;
    v_line_order uuid;
    v_ordered integer;
    v_total bigint;
    v_effective bigint;
BEGIN
    SELECT supplier_order_id INTO v_correction_order
      FROM fulfillment_supplierordercorrection WHERE id = NEW.correction_id;
    SELECT supplier_order_id, ordered_quantity INTO v_line_order, v_ordered
      FROM fulfillment_supplierorderline WHERE id = NEW.supplier_order_line_id FOR UPDATE;
    IF v_correction_order IS NULL OR v_line_order IS NULL
       OR v_correction_order <> v_line_order THEN
        RAISE EXCEPTION 'Bestellkorrekturposition gehört nicht zur Lieferantenbestellung.'
          USING ERRCODE = 'check_violation';
    END IF;
    SELECT COALESCE(SUM(quantity_delta), 0) INTO v_total
      FROM fulfillment_supplierordercorrectionline
     WHERE supplier_order_line_id = NEW.supplier_order_line_id;
    v_effective := v_ordered + v_total + NEW.quantity_delta;
    IF v_effective < 0 THEN
        RAISE EXCEPTION 'Bestellmenge darf nicht negativ werden.' USING ERRCODE = 'check_violation';
    END IF;
    IF v_effective > 1000000 THEN
        RAISE EXCEPTION 'Bestellmenge überschreitet die zulässige Höchstmenge.'
          USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER fulfillment_supplierordercorrectionline_guard
BEFORE INSERT ON fulfillment_supplierordercorrectionline
FOR EACH ROW EXECUTE FUNCTION fulfillment_guard_supplierordercorrectionline();

CREATE FUNCTION fulfillment_guard_orderpickupline() RETURNS trigger AS $$
DECLARE
    v_pickup_order uuid;
    v_item_order uuid;
    v_ordered integer;
    v_baseline bigint := 0;
    v_total bigint;
    v_picked bigint;
BEGIN
    SELECT order_id INTO v_pickup_order
      FROM fulfillment_orderpickup WHERE id = NEW.pickup_id;
    SELECT order_id, quantity INTO v_item_order, v_ordered
      FROM orders_orderitem WHERE id = NEW.order_item_id FOR UPDATE;
    IF v_pickup_order IS NULL OR v_item_order IS NULL OR v_pickup_order <> v_item_order THEN
        RAISE EXCEPTION 'Abholposition gehört nicht zur Bestellung.' USING ERRCODE = 'check_violation';
    END IF;
    IF EXISTS (SELECT 1 FROM fulfillment_orderpickuplegacy WHERE order_id = v_pickup_order) THEN
        v_baseline := v_ordered;
    END IF;
    SELECT COALESCE(SUM(quantity_delta), 0) INTO v_total
      FROM fulfillment_orderpickupline WHERE order_item_id = NEW.order_item_id;
    v_picked := v_total + v_baseline + NEW.quantity_delta;
    IF v_picked < 0 THEN
        RAISE EXCEPTION 'Abholmenge darf nicht negativ werden.' USING ERRCODE = 'check_violation';
    END IF;
    IF v_picked > 1000000 THEN
        RAISE EXCEPTION 'Abholmenge überschreitet die zulässige Höchstmenge.'
          USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER fulfillment_orderpickupline_guard
BEFORE INSERT ON fulfillment_orderpickupline
FOR EACH ROW EXECUTE FUNCTION fulfillment_guard_orderpickupline();
"""

DROP_TRIGGERS = """
DROP TRIGGER IF EXISTS fulfillment_orderpickupline_guard ON fulfillment_orderpickupline;
DROP FUNCTION IF EXISTS fulfillment_guard_orderpickupline();
DROP TRIGGER IF EXISTS fulfillment_supplierordercorrectionline_guard
    ON fulfillment_supplierordercorrectionline;
DROP FUNCTION IF EXISTS fulfillment_guard_supplierordercorrectionline();
DROP TRIGGER IF EXISTS fulfillment_goodsreceiptline_guard ON fulfillment_goodsreceiptline;
DROP FUNCTION IF EXISTS fulfillment_guard_goodsreceiptline();
"""


class Migration(migrations.Migration):

    dependencies = [
        ("fulfillment", "0002_goodsreceiptline_kind_constraints"),
        ("orders", "0002_submission_digest_constraints"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="OrderPickupLegacy",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("reason", models.CharField(default="pre_65_fulfilled", max_length=64)),
                ("note", models.CharField(default="Abholung vor #65 dokumentiert; Mengen aus dem Bestellstatus übernommen.", max_length=300)),
                ("marked_at", models.DateTimeField(auto_now_add=True)),
            ],
        ),
        migrations.AddField(
            model_name="ordernotice",
            name="close_reason",
            field=models.CharField(blank=True, default="", max_length=24),
        ),
        migrations.AddConstraint(
            model_name="ordernotice",
            constraint=models.CheckConstraint(
                condition=models.Q(("close_reason__in", ("", "manual", "order_cancelled", "pickup_completed"))),
                name="fulfillment_notice_close_reason",
            ),
        ),
        migrations.AddField(
            model_name="orderpickuplegacy",
            name="order",
            field=models.OneToOneField(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="legacy_pickup", to="orders.order",
            ),
        ),
        migrations.AddConstraint(
            model_name="orderpickuplegacy",
            constraint=models.CheckConstraint(
                condition=models.Q(("reason", ""), _negated=True),
                name="fulfillment_legacy_pickup_reason",
            ),
        ),
        migrations.AddConstraint(
            model_name="orderpickuplegacy",
            constraint=models.CheckConstraint(
                condition=models.Q(("note", ""), _negated=True),
                name="fulfillment_legacy_pickup_note",
            ),
        ),
        migrations.RunPython(backfill_legacy_and_close_reason, migrations.RunPython.noop),
        migrations.RunSQL(CREATE_TRIGGERS, DROP_TRIGGERS),
        migrations.RunPython(migrations.RunPython.noop, guard_reverse),
    ]
