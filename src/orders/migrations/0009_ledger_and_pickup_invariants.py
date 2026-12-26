from django.db import migrations

CREATE_SQL = """
DROP TRIGGER IF EXISTS orders_amendment_consistency_guard ON orders_orderamendment;
DROP TRIGGER IF EXISTS orders_correction_amendment_consistency_guard ON orders_orderitemcorrection;
DROP TRIGGER IF EXISTS orders_shortfall_consistency_guard ON orders_ordershortfallcredit;
DROP FUNCTION IF EXISTS orders_trigger_amendment_consistency();
DROP FUNCTION IF EXISTS orders_guard_amendment_consistency(uuid);
DROP FUNCTION IF EXISTS orders_guard_shortfall_consistency();

CREATE FUNCTION orders_guard_amendment_consistency(p_amendment uuid) RETURNS void AS $$
DECLARE
    v_order_id uuid;
    v_delta bigint;
    v_adjustment_id bigint;
    v_order_receivable bigint;
    v_adjustment_receivable bigint;
    v_adjustment_delta bigint;
    v_sum bigint;
BEGIN
    SELECT o.order_id, o.delta_cents, o.adjustment_id, ord.payment_receivable_id
      INTO v_order_id, v_delta, v_adjustment_id, v_order_receivable
      FROM orders_orderamendment o
      JOIN orders_order ord ON ord.id = o.order_id
     WHERE o.id = p_amendment;
    IF NOT FOUND THEN
        RETURN;
    END IF;
    SELECT COALESCE(SUM(amount_delta_cents), 0) INTO v_sum
      FROM orders_orderitemcorrection
     WHERE amendment_id = p_amendment;
    IF v_sum <> v_delta THEN
        RAISE EXCEPTION 'Amendment-Gesamtdelta entspricht nicht der Summe der Positionsdeltas.'
          USING ERRCODE = 'check_violation';
    END IF;
    IF v_delta <> 0 AND v_adjustment_id IS NULL THEN
        RAISE EXCEPTION 'Amendment mit Delta ungleich 0 erfordert eine Forderungskorrektur.'
          USING ERRCODE = 'check_violation';
    END IF;
    IF v_adjustment_id IS NOT NULL THEN
        SELECT receivable_id, delta_cents
          INTO v_adjustment_receivable, v_adjustment_delta
          FROM payments_receivableadjustment
         WHERE id = v_adjustment_id;
        IF v_adjustment_receivable IS NULL OR v_order_receivable IS NULL
           OR v_adjustment_receivable <> v_order_receivable THEN
            RAISE EXCEPTION 'Verknüpfte Forderungskorrektur gehört nicht zur selben Bestellung.'
              USING ERRCODE = 'check_violation';
        END IF;
        IF v_adjustment_delta <> v_delta THEN
            RAISE EXCEPTION 'Betrag der Forderungskorrektur muss dem Amendment-Delta entsprechen.'
              USING ERRCODE = 'check_violation';
        END IF;
    END IF;
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION orders_trigger_amendment_consistency() RETURNS trigger AS $$
BEGIN
    IF TG_TABLE_NAME = 'orders_orderamendment' THEN
        PERFORM orders_guard_amendment_consistency(NEW.id);
    ELSIF TG_OP = 'DELETE' THEN
        PERFORM orders_guard_amendment_consistency(OLD.amendment_id);
    ELSE
        PERFORM orders_guard_amendment_consistency(NEW.amendment_id);
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

CREATE CONSTRAINT TRIGGER orders_amendment_consistency_guard
AFTER INSERT OR UPDATE ON orders_orderamendment
DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION orders_trigger_amendment_consistency();

CREATE CONSTRAINT TRIGGER orders_correction_amendment_consistency_guard
AFTER INSERT OR UPDATE OR DELETE ON orders_orderitemcorrection
DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION orders_trigger_amendment_consistency();

CREATE FUNCTION orders_guard_shortfall_consistency() RETURNS trigger AS $$
DECLARE
    v_order_payable bigint;
    v_adjustment_receivable bigint;
    v_adjustment_delta bigint;
BEGIN
    SELECT payment_receivable_id INTO v_order_payable
      FROM orders_order WHERE id = NEW.order_id;
    IF v_order_payable IS NULL OR v_order_payable <> NEW.payment_receivable_id THEN
        RAISE EXCEPTION 'Gutschrift-Forderung gehört nicht zur selben Bestellung.'
          USING ERRCODE = 'check_violation';
    END IF;
    SELECT receivable_id, delta_cents
      INTO v_adjustment_receivable, v_adjustment_delta
      FROM payments_receivableadjustment WHERE id = NEW.adjustment_id;
    IF v_adjustment_receivable IS NULL
       OR v_adjustment_receivable <> NEW.payment_receivable_id THEN
        RAISE EXCEPTION 'Verknüpfte Forderungskorrektur gehört nicht zur selben Bestellung.'
          USING ERRCODE = 'check_violation';
    END IF;
    IF v_adjustment_delta <> -NEW.total_cents THEN
        RAISE EXCEPTION 'Betrag der Forderungskorrektur muss der Gutschrift entsprechen.'
          USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER orders_shortfall_consistency_guard
BEFORE INSERT ON orders_ordershortfallcredit
FOR EACH ROW EXECUTE FUNCTION orders_guard_shortfall_consistency();
"""

RESTORE_0008_SQL = """
DROP TRIGGER IF EXISTS orders_amendment_consistency_guard ON orders_orderamendment;
DROP TRIGGER IF EXISTS orders_correction_amendment_consistency_guard ON orders_orderitemcorrection;
DROP TRIGGER IF EXISTS orders_shortfall_consistency_guard ON orders_ordershortfallcredit;
DROP FUNCTION IF EXISTS orders_trigger_amendment_consistency();
DROP FUNCTION IF EXISTS orders_guard_amendment_consistency(uuid);
DROP FUNCTION IF EXISTS orders_guard_shortfall_consistency();

CREATE FUNCTION orders_guard_amendment_consistency(p_amendment uuid) RETURNS void AS $$
DECLARE
    v_order_id uuid;
    v_delta bigint;
    v_adjustment_id bigint;
    v_order_receivable bigint;
    v_adjustment_receivable bigint;
    v_sum bigint;
BEGIN
    SELECT o.order_id, o.delta_cents, o.adjustment_id, ord.payment_receivable_id
      INTO v_order_id, v_delta, v_adjustment_id, v_order_receivable
      FROM orders_orderamendment o
      JOIN orders_order ord ON ord.id = o.order_id
     WHERE o.id = p_amendment;
    IF NOT FOUND THEN
        RETURN;
    END IF;
    SELECT COALESCE(SUM(amount_delta_cents), 0) INTO v_sum
      FROM orders_orderitemcorrection
     WHERE amendment_id = p_amendment;
    IF v_sum <> v_delta THEN
        RAISE EXCEPTION 'Amendment-Gesamtdelta entspricht nicht der Summe der Positionsdeltas.'
          USING ERRCODE = 'check_violation';
    END IF;
    IF v_adjustment_id IS NOT NULL THEN
        SELECT receivable_id INTO v_adjustment_receivable
          FROM payments_receivableadjustment WHERE id = v_adjustment_id;
        IF v_adjustment_receivable IS NULL OR v_order_receivable IS NULL
           OR v_adjustment_receivable <> v_order_receivable THEN
            RAISE EXCEPTION 'Verknüpfte Forderungskorrektur gehört nicht zur selben Bestellung.'
              USING ERRCODE = 'check_violation';
        END IF;
    END IF;
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION orders_trigger_amendment_consistency() RETURNS trigger AS $$
BEGIN
    IF TG_TABLE_NAME = 'orders_orderamendment' THEN
        PERFORM orders_guard_amendment_consistency(NEW.id);
    ELSIF TG_OP = 'DELETE' THEN
        PERFORM orders_guard_amendment_consistency(OLD.amendment_id);
    ELSE
        PERFORM orders_guard_amendment_consistency(NEW.amendment_id);
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

CREATE CONSTRAINT TRIGGER orders_amendment_consistency_guard
AFTER INSERT OR UPDATE ON orders_orderamendment
DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION orders_trigger_amendment_consistency();

CREATE CONSTRAINT TRIGGER orders_correction_amendment_consistency_guard
AFTER INSERT OR UPDATE OR DELETE ON orders_orderitemcorrection
DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION orders_trigger_amendment_consistency();
"""


def apply_sql(apps, schema_editor):
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(CREATE_SQL)


def restore_sql(apps, schema_editor):
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(RESTORE_0008_SQL)


def guard_reverse(apps, schema_editor):
    alias = schema_editor.connection.alias
    if apps.get_model("orders", "Order").objects.using(alias).exists():
        raise RuntimeError("Rollback would discard collective order data and ledger invariants.")


class Migration(migrations.Migration):

    dependencies = [
        ("orders", "0008_order_amendment_consistency"),
    ]

    operations = [
        migrations.RunPython(apply_sql, restore_sql),
        migrations.RunPython(migrations.RunPython.noop, guard_reverse),
    ]
