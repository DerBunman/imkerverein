"""Use existing membership types for new tariffs; retain old group rows as evidence."""
from django.db import migrations, models

SOURCE_NOTE = "Entwurf aus docs/data/fee-defaults-2027.json (Schema 1). Local fee 1200 cents confirmed by project owner on 2026-12-14; effective date of increase from 500 cents unknown. Ordinary/passive applicability carried forward from 2020 rules, verify current resolution; honorary local fee exemption confirmed by project owner on 2026-12-14; no association waiver implied. IVR values verified in 2026 schedule and reported unchanged for 2027 by Eschweiler Bienenfreunde. Verify official 2027 schedule, exact eligibility and deadlines before activation. Recipient denotes economic beneficiary; actual remittance channel must be configured. Null means unknown; no automatic zero. Quellen: local_owner: 2026-12-14; local_2020: https://drive.google.com/file/d/1II5z9dWY_-blXtvYv1uLO4GZfFaRJMPg/view; ivr_2026: https://www.bzv-siegburg.de/wp-content/uploads/2025/10/Richtlinien-fuer-Beitraege-und-Beitragsordnung-2026_IVR2304.pdf; ivr_2027_secondary: https://eschweiler-bienenfreunde.de/jahresbeitrag-2025-26-27.html"

GERMAN_NOTE = (
    "Vorläufige Beitragswerte für 2027, noch nicht beschlossen. "
    "Ortsvereinsbeitrag: 12 EUR; Ehrenmitglieder sind davon befreit. "
    "Gültigkeit des passiven Tarifs und Datum der Erhöhung von 5 EUR bitte bestätigen. "
    "Verbandswerte für ordentliche Mitglieder sind ein Vorschlag anhand des Vollmitgliedstarifs; "
    "abweichende Tarife, insbesondere für passive und Ehrenmitglieder, sind noch zu klären. "
    "Die aktuelle Verbandsordnung, Empfänger und Zahlungsfristen vor der Freigabe prüfen. "
    "Die Kreisrückvergütung ist bereits im IVR-Beitrag enthalten.\n\n"
    "Historische Vereinsbeitragsordnung: https://drive.google.com/file/d/1II5z9dWY_-blXtvYv1uLO4GZfFaRJMPg/view\n"
    "IVR-Beitragsordnung 2026: https://www.bzv-siegburg.de/wp-content/uploads/2025/10/"
    "Richtlinien-fuer-Beitraege-und-Beitragsordnung-2026_IVR2304.pdf\n"
    "Hinweis auf unveränderte Verbandswerte 2027: "
    "https://eschweiler-bienenfreunde.de/jahresbeitrag-2025-26-27.html"
)
COPY_FIELDS = ("item_id", "label", "recipient_id", "recipient_name", "purpose", "basis",
               "required", "option_group", "annual_cents", "per_colony_cents", "enabled")


def convert(apps, schema_editor):
    alias = schema_editor.connection.alias
    schedules = apps.get_model("fees", "FeeSchedule").objects.using(alias)
    rates = apps.get_model("fees", "FeeRate").objects.using(alias)
    ordinary = apps.get_model("members", "MembershipType").objects.using(alias).filter(key="ORDINARY").first()
    for schedule in schedules.filter(approved_at__isnull=True, matrix_mode=False).iterator():
        # Never change an approved schedule or overwrite a maintained type rate.
        # Only the untouched seed source receives the explicit FULL proposal.
        if schedule.year == 2027 and schedule.version == 1 and schedule.source_note == SOURCE_NOTE:
            schedule.source_note = GERMAN_NOTE
            if ordinary is not None:
                rows = rates.filter(schedule_id=schedule.pk, association_group__key="FULL", enabled=True)
                for row in rows.iterator():
                    defaults = {field: getattr(row, field) for field in COPY_FIELDS if field != "item_id"}
                    rates.get_or_create(
                        schedule_id=schedule.pk, item_id=row.item_id, membership_type_id=ordinary.pk,
                        association_group_id=None, defaults=defaults | {
                            "scope": "type", "source_note": "Vorschlag aus Vollmitgliedstarif: " + row.source_note[:430],
                        },
                    )
        schedule.matrix_mode = True
        schedule.generation += 1
        schedule.save(update_fields=["source_note", "matrix_mode", "generation"])


class Migration(migrations.Migration):
    dependencies = [("fees", "0002_seed_2027_draft")]
    operations = [
        migrations.AddField(model_name="feeschedule", name="matrix_mode", field=models.BooleanField(default=False)),
        # Keep maintained rate rows; reversing the schema is not a tariff rollback.
        migrations.RunPython(convert, migrations.RunPython.noop),
        migrations.AlterField(model_name="feeschedule", name="matrix_mode", field=models.BooleanField(default=True)),
    ]
