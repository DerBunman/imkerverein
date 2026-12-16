"""Offer optional insurance without enrolling members."""
from django.db import migrations

OPTIONS = (
    ("IGV_EXTRA_200", "IGV-Zusatz Option 1", 200, "IGV_EXTRA", "Je Volk, besetzte Beute und Ernte 150 EUR; je Ableger 50 EUR; Inventar/Vorräte 175 EUR."),
    ("IGV_EXTRA_450", "IGV-Zusatz Option 2", 450, "IGV_EXTRA", "Je Volk, besetzte Beute und Ernte 200 EUR; je Ableger 50 EUR; Inventar/Vorräte 175 EUR."),
    ("VOLUNTARY_SUPPLEMENT_2000", "Ergänzungsversicherung Stufe I", 2000, "VOLUNTARY_SUPPLEMENT", "Schadenssumme bis 5.000 EUR."),
    ("VOLUNTARY_SUPPLEMENT_3000", "Ergänzungsversicherung Stufe II", 3000, "VOLUNTARY_SUPPLEMENT", "Schadenssumme bis 10.000 EUR."),
    ("VOLUNTARY_SUPPLEMENT_4000", "Ergänzungsversicherung Stufe III", 4000, "VOLUNTARY_SUPPLEMENT", "Schadenssumme bis 20.000 EUR."),
    ("VOLUNTARY_SUPPLEMENT_6000", "Ergänzungsversicherung Stufe IV", 6000, "VOLUNTARY_SUPPLEMENT", "Schadenssumme bis 30.000 EUR."),
    ("VOLUNTARY_SUPPLEMENT_8000", "Ergänzungsversicherung Stufe V", 8000, "VOLUNTARY_SUPPLEMENT", "Schadenssumme bis 40.000 EUR."),
)
OLD_NOTE = "Beitragsstruktur laut Mitteilung des Vorsitzenden Michael Fuchs vom 16.12.2026. Sechs Beitragsarten; keine weiteren Standardabgaben oder Zusatzversicherungen. IVR für Ehrenmitglieder zum Regelsatz; Völkerabgaben je tatsächlich vorhandenem Volk (Auslegung der Mitteilung, bei Bedarf bestätigen). Stichtag, Fälligkeit, Nachmeldefrist und formale Beschlussgrundlage noch eintragen. Entwurf, keine Freigabe."
SOURCE_NOTE = "Grundbeiträge laut Vorsitzendenmitteilung vom 16.12.2026; freiwillige Versicherungen laut IVR-Beitragsordnung 2027, S. 1–2 (Richtlinien-fuer-Beitraege-und-Beitragsordnung-2027_IVR2304.pdf). Verbandsmeldestichtag 01.01.2027, Verbandszahlung bis 31.03.2027 bei fristgerechter Meldung, Nachmeldungen bis 30.09.2027. Interne Fristen und formale Freigabe separat festlegen. Passive IVR-Mitglieder ohne Versicherungsschutz. Ehren-IVR-Einstufung und Rechtsschutzabweichung vor Freigabe klären. Keine automatische Versicherungswahl."
RATE_NOTE = "IVR-Beitragsordnung 2027, S. 1–2; freiwillige Auswahl."


def restore_option(item, name, purpose, group):
    # Only restore unchanged templates archived by 0004.
    if item.generation != 1 or item.is_active or item.required or item.option_group != group:
        return False
    item.name, item.purpose, item.is_active = name, purpose, True
    item.generation += 1
    item.save(update_fields=["name", "purpose", "is_active", "generation"])
    return True


def seed_options(apps, schema_editor):
    alias = schema_editor.connection.alias
    items = apps.get_model("fees", "FeeItem").objects.using(alias)
    rates = apps.get_model("fees", "FeeRate").objects.using(alias)
    schedules = apps.get_model("fees", "FeeSchedule").objects.using(alias)
    kinds = dict(apps.get_model("members", "MembershipType").objects.using(alias).filter(
        key__in=("ORDINARY", "HONORARY"),
    ).values_list("key", "pk"))
    schedule = schedules.filter(year=2027, version=1, approved_at__isnull=True, matrix_mode=True).first()
    if schedule is None:
        return
    changed = False
    for key, name, cents, group, purpose in OPTIONS:
        item = items.filter(key=key).select_related("recipient").first()
        if item is None or not restore_option(item, name, purpose, group):
            continue
        changed = True
        for kind, kind_id in kinds.items():
            rates.get_or_create(
                schedule_id=schedule.pk, item_id=item.pk, membership_type_id=kind_id,
                association_group_id=None, defaults={
                    "label": item.name, "recipient_id": item.recipient_id, "recipient_name": item.recipient.name,
                    "purpose": item.purpose, "basis": "annual", "scope": "type", "required": False,
                    "option_group": group, "enabled": kind == "ORDINARY", "annual_cents": cents,
                    "per_colony_cents": None, "source_note": RATE_NOTE,
                },
            )
    if schedule.source_note == OLD_NOTE:
        schedule.source_note = SOURCE_NOTE
        changed = True
    if changed:
        schedule.generation += 1
        schedule.save(update_fields=["source_note", "generation"])


class Migration(migrations.Migration):
    dependencies = [("fees", "0004_chairman_tariffs_2027")]
    # Preserve optional tariff rows and maintained settings on seed rollback.
    operations = [migrations.RunPython(seed_options, migrations.RunPython.noop)]
