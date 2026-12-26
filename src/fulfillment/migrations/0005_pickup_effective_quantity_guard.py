from django.db import migrations

CREATE_SQL = """
DROP TRIGGER IF EXISTS fulfillment_orderpickupline_guard ON fulfillment_orderpickupline;
DROP FUNCTION IF EXISTS fulfillment_guard_orderpickupline();

CREATE FUNCTION fulfillment_guard_orderpickupline() RETURNS trigger AS $$
DECLARE
    v_pickup_order uuid;
    v_pickup_kind varchar;
    v_item_order uuid;
    v_ordered integer;
    v_campaign_product uuid;
    v_corrections bigint := 0;
    v_effective bigint;
    v_baseline bigint := 0;
    v_total bigint;
    v_picked bigint;
    v_credited bigint := 0;
    v_allowed bigint;
BEGIN
    SELECT order_id, kind INTO v_pickup_order, v_pickup_kind
      FROM fulfillment_orderpickup WHERE id = NEW.pickup_id;
    SELECT order_id, quantity, campaign_product_id
      INTO v_item_order, v_ordered, v_campaign_product
      FROM orders_orderitem WHERE id = NEW.order_item_id FOR UPDATE;
    IF v_pickup_order IS NULL OR v_item_order IS NULL OR v_pickup_order <> v_item_order THEN
        RAISE EXCEPTION 'Abholposition gehört nicht zur Bestellung.' USING ERRCODE = 'check_violation';
    END IF;
    SELECT COALESCE(SUM(quantity_delta), 0) INTO v_corrections
      FROM orders_orderitemcorrection WHERE order_item_id = NEW.order_item_id;
    v_effective := v_ordered + v_corrections;
    IF EXISTS (SELECT 1 FROM fulfillment_orderpickuplegacy WHERE order_id = v_pickup_order) THEN
        v_baseline := v_effective;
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
    SELECT COALESCE(SUM((p->>'quantity')::bigint), 0) INTO v_credited
      FROM orders_ordershortfallcredit c
      CROSS JOIN LATERAL jsonb_array_elements(
        CASE WHEN jsonb_typeof(c.positions) = 'array' THEN c.positions ELSE '[]'::jsonb END
      ) p
     WHERE c.order_id = v_pickup_order
       AND p->>'campaign_product_id' = v_campaign_product::text
       AND (p->>'quantity') ~ '^[0-9]+$';
    v_allowed := GREATEST(v_effective - v_credited, 0);
    IF v_effective <= 0 AND v_picked > 0 THEN
        RAISE EXCEPTION 'Abholmenge betrifft eine entfernte oder reduzierte Position.'
          USING ERRCODE = 'check_violation';
    END IF;
    IF (v_credited > 0 OR v_pickup_kind = 'handover') AND v_picked > v_allowed THEN
        RAISE EXCEPTION 'Abholmenge überschreitet die wirksame bestellte Menge nach Korrekturen und Gutschriften.'
          USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER fulfillment_orderpickupline_guard
BEFORE INSERT ON fulfillment_orderpickupline
FOR EACH ROW EXECUTE FUNCTION fulfillment_guard_orderpickupline();
"""

RESTORE_SQL = """
DROP TRIGGER IF EXISTS fulfillment_orderpickupline_guard ON fulfillment_orderpickupline;
DROP FUNCTION IF EXISTS fulfillment_guard_orderpickupline();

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


def apply_sql(apps, schema_editor):
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(CREATE_SQL)


def restore_sql(apps, schema_editor):
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(RESTORE_SQL)


def guard_reverse(apps, schema_editor):
    alias = schema_editor.connection.alias
    if apps.get_model("fulfillment", "OrderPickup").objects.using(alias).exists():
        raise RuntimeError("Rollback would discard pickup evidence and effective-quantity invariants.")


class Migration(migrations.Migration):

    dependencies = [
        ("fulfillment", "0004_fulfillment_notice_shortfall_reason"),
        ("orders", "0006_order_item_corrections"),
    ]

    operations = [
        migrations.RunPython(apply_sql, restore_sql),
        migrations.RunPython(migrations.RunPython.noop, guard_reverse),
    ]
