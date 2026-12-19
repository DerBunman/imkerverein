from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("notifications", "0003_restorequarantine")]

    operations = [
        # A fresh, empty installation can start. Upgrades with existing users
        # or queue history need review; never clear a previously set gate.
        # Do not silently drop the fence on downgrade.
        migrations.RunSQL("""
            INSERT INTO notifications_restorequarantine (id, active, set_at)
            SELECT 1, populated, CASE WHEN populated THEN CURRENT_TIMESTAMP END
              FROM (SELECT EXISTS (SELECT FROM accounts_user)
                        OR EXISTS (SELECT FROM notifications_outboxmessage) AS populated) state
            ON CONFLICT (id) DO UPDATE SET active = true, set_at = CURRENT_TIMESTAMP;

            CREATE FUNCTION notifications_check_mail_gate() RETURNS trigger
            LANGUAGE plpgsql AS $$
            BEGIN
                PERFORM id FROM notifications_restorequarantine
                    WHERE id = 1 AND NOT active FOR SHARE;
                IF NOT FOUND THEN
                    RAISE EXCEPTION 'Mail delivery suspended' USING ERRCODE = '23514';
                END IF;
                RETURN NEW;
            END;
            $$;

            CREATE TRIGGER notifications_mail_fence
                BEFORE INSERT OR UPDATE OF state ON notifications_outboxmessage
                FOR EACH ROW WHEN (NEW.state IN ('pending', 'sending'))
                EXECUTE FUNCTION notifications_check_mail_gate();
        """),
    ]
