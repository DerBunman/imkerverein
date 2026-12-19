from django.db import migrations


def block_reverse_to_0015(apps, schema_editor):
    """Stop the backward chain before the first calendar schema object is removed.

    Reversing to events.0013 would otherwise first remove the history function
    and deferred_at in separate transactions and only fail at the 0014 guard.
    """
    schema_editor.execute("LOCK TABLE events_event, events_eventreminder IN ACCESS EXCLUSIVE MODE")
    alias = schema_editor.connection.alias
    if not any(apps.get_model("events", model).objects.using(alias).exists()
               for model in ("Event", "EventReminder")):
        return
    raise RuntimeError(
        "Rückmigration hinter events.0016 ist mit vorhandenen Kalenderdaten "
        "gesperrt. Die Historienfunktion wird bis zu einer geprüften Migration "
        "benötigt; es wurden keine Schemaobjekte dieser Migration abgebaut."
    )


class Migration(migrations.Migration):
    dependencies = [("events", "0015_eventnoticebatchitem_deferred")]

    operations = [
        migrations.RunSQL(
            # STABLE is essential: the function reads the snapshot of the
            # statement returning the protected rows, including on later pages.
            """
            CREATE FUNCTION events_history_scope(event_key uuid, current_scope text, revision integer)
            RETURNS text LANGUAGE plpgsql STABLE STRICT AS $$
            DECLARE
                entry record;
                previous text;
                required_scope text := 'public';
                delta jsonb;
                changes jsonb;
                versions integer := 0;
            BEGIN
                -- Calendar writes are serialized under RoleControl. Audit IDs,
                -- unlike wall-clock timestamps, also order simultaneous entries.
                FOR entry IN
                    SELECT action, details FROM events_eventaudit
                    WHERE event_id = event_key ORDER BY id
                LOOP
                    IF jsonb_typeof(entry.details) IS DISTINCT FROM 'object' THEN
                        RETURN NULL;
                    END IF;
                    IF entry.action = 'created' THEN
                        IF previous IS NOT NULL OR entry.details ? 'unchanged_audience'
                           OR entry.details ? 'changes' THEN RETURN NULL; END IF;
                        previous := entry.details->>'audience';
                    ELSIF previous IS NULL THEN
                        RETURN NULL;
                    ELSIF entry.action IN ('series_changed', 'series_title_changed') THEN
                        versions := versions + 1;
                        changes := entry.details->'changes';
                        IF jsonb_typeof(changes) IS DISTINCT FROM 'object' OR changes = '{}'
                           OR entry.details ? 'audience'
                           OR (entry.details ? 'unchanged_audience' AND (
                               changes ? 'audience'
                               OR entry.details->>'unchanged_audience' IS DISTINCT FROM previous
                           )) THEN
                            RETURN NULL;
                        END IF;
                        IF entry.action = 'series_title_changed' THEN
                            IF NOT changes ? 'title' OR changes - 'title' <> '{}' THEN
                                RETURN NULL;
                            END IF;
                        ELSIF changes ? 'audience' THEN
                            delta := changes->'audience';
                            IF jsonb_typeof(delta) IS DISTINCT FROM 'object'
                               OR delta->>'before' IS DISTINCT FROM previous
                               OR delta->>'after' IS NOT DISTINCT FROM previous THEN
                                RETURN NULL;
                            END IF;
                            previous := delta->>'after';
                        ELSIF entry.details->>'unchanged_audience' IS DISTINCT FROM previous THEN
                            -- Legacy general changes without positive evidence
                            -- cannot distinguish a missing delta from no change.
                            RETURN NULL;
                        END IF;
                    ELSIF entry.details ? 'audience' OR entry.details ? 'unchanged_audience'
                          OR entry.details->'changes' ? 'audience' THEN
                        RETURN NULL;
                    END IF;
                    IF previous IS NULL OR previous NOT IN ('public', 'member', 'board') THEN
                        RETURN NULL;
                    END IF;
                    IF previous = 'board' OR (previous = 'member' AND required_scope = 'public') THEN
                        required_scope := previous;
                    END IF;
                END LOOP;
                IF previous IS DISTINCT FROM current_scope OR versions <> revision THEN
                    RETURN NULL;
                END IF;
                RETURN required_scope;
            END;
            $$;
            """,
            "DROP FUNCTION events_history_scope(uuid, text, integer)",
        ),
        # Reverse order runs this guard before DROP FUNCTION above; the guard
        # therefore also stops the following 0015/0014 rollback chain.
        migrations.RunPython(migrations.RunPython.noop, block_reverse_to_0015),
    ]
