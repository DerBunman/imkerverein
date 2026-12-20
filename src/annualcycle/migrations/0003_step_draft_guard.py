"""Guard annual plan steps/reminders against stale relations and status/reminder drift.

Upgrade note: this migration changed after the earlier local candidates
(2bd0ee6/a36e400/b8353ead) to guard reminder dates and INSERTs into
active/superseded versions. Local/test databases that already applied the
earlier version must be rebuilt; it is not merged.
"""
from django.db import migrations

CREATE_TRIGGER = """
CREATE FUNCTION annualcycle_guard_reminder_draft() RETURNS trigger AS $$
DECLARE
    old_state text;
    new_state text;
    step_version bigint;
    step_reminder date;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        SELECT state INTO old_state
        FROM annualcycle_annualcycleversion
        WHERE id = OLD.version_id
        FOR SHARE;
        IF old_state IS DISTINCT FROM 'draft' THEN
            RAISE EXCEPTION 'Erinnerungen aktiver oder abgelöster Jahresabläufe sind unveränderlich.'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    IF TG_OP <> 'DELETE' THEN
        SELECT state INTO new_state
        FROM annualcycle_annualcycleversion
        WHERE id = NEW.version_id
        FOR SHARE;
        IF new_state IS DISTINCT FROM 'draft' THEN
            RAISE EXCEPTION 'Nur Entwürfe des Jahresablaufs können Erinnerungen anlegen oder ändern.'
                USING ERRCODE = 'check_violation';
        END IF;
        SELECT s.version_id, s.reminder_on INTO step_version, step_reminder
        FROM annualcycle_annualcyclestep s
        WHERE s.id = NEW.step_id;
        IF step_version IS DISTINCT FROM NEW.version_id THEN
            RAISE EXCEPTION 'Erinnerung und Schritt müssen zur selben Jahresablauf-Version gehören.'
                USING ERRCODE = 'check_violation';
        END IF;
        IF step_reminder IS NULL OR NEW.remind_on IS DISTINCT FROM step_reminder THEN
            RAISE EXCEPTION 'Erinnerungsdatum muss zum Erinnerungsdatum des Schritts passen.'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER annualcycle_reminder_draft_guard
BEFORE INSERT OR UPDATE OR DELETE ON annualcycle_annualcyclereminder
FOR EACH ROW EXECUTE FUNCTION annualcycle_guard_reminder_draft();

CREATE FUNCTION annualcycle_guard_step_draft() RETURNS trigger AS $$
DECLARE
    old_state text;
    new_state text;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        SELECT state INTO old_state
        FROM annualcycle_annualcycleversion
        WHERE id = OLD.version_id
        FOR SHARE;
        IF old_state IS DISTINCT FROM 'draft' THEN
            RAISE EXCEPTION 'Nur Entwürfe des Jahresablaufs können geändert werden.'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    IF TG_OP <> 'DELETE' THEN
        SELECT state INTO new_state
        FROM annualcycle_annualcycleversion
        WHERE id = NEW.version_id
        FOR SHARE;
        IF new_state IS DISTINCT FROM 'draft' THEN
            RAISE EXCEPTION 'Nur Entwürfe des Jahresablaufs können geändert werden.'
                USING ERRCODE = 'check_violation';
        END IF;
        IF TG_OP = 'UPDATE' AND EXISTS (
            SELECT 1
            FROM annualcycle_annualcyclereminder r
            WHERE r.step_id = OLD.id
              AND (r.version_id IS DISTINCT FROM NEW.version_id
                   OR r.remind_on IS DISTINCT FROM NEW.reminder_on)
        ) THEN
            RAISE EXCEPTION 'Erinnerung und Schritt müssen konsistent bleiben.'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER annualcycle_step_draft_guard
BEFORE INSERT OR UPDATE OR DELETE ON annualcycle_annualcyclestep
FOR EACH ROW EXECUTE FUNCTION annualcycle_guard_step_draft();
"""

DROP_TRIGGER = """
DROP TRIGGER IF EXISTS annualcycle_reminder_draft_guard ON annualcycle_annualcyclereminder;
DROP FUNCTION IF EXISTS annualcycle_guard_reminder_draft();
DROP TRIGGER IF EXISTS annualcycle_step_draft_guard ON annualcycle_annualcyclestep;
DROP FUNCTION IF EXISTS annualcycle_guard_step_draft();
"""


class Migration(migrations.Migration):
    dependencies = [("annualcycle", "0002_reminder_version_consistency")]
    operations = [migrations.RunSQL(CREATE_TRIGGER, DROP_TRIGGER)]
