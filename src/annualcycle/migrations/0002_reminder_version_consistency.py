"""Ensure a reminder always belongs to the same annual plan version as its step."""
from django.db import migrations

CREATE_TRIGGER = """
CREATE FUNCTION annualcycle_guard_reminder_version() RETURNS trigger AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM annualcycle_annualcyclestep s
        WHERE s.id = NEW.step_id
          AND s.version_id = NEW.version_id
    ) THEN
        RAISE EXCEPTION 'Erinnerung und Schritt müssen zur selben Jahresablauf-Version gehören.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER annualcycle_reminder_version_consistency
BEFORE INSERT OR UPDATE ON annualcycle_annualcyclereminder
FOR EACH ROW EXECUTE FUNCTION annualcycle_guard_reminder_version();
"""

DROP_TRIGGER = """
DROP TRIGGER IF EXISTS annualcycle_reminder_version_consistency
ON annualcycle_annualcyclereminder;
DROP FUNCTION IF EXISTS annualcycle_guard_reminder_version();
"""


class Migration(migrations.Migration):
    dependencies = [("annualcycle", "0001_initial")]
    operations = [migrations.RunSQL(CREATE_TRIGGER, DROP_TRIGGER)]
