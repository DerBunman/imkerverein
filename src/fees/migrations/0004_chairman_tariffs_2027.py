"""Apply the chairman's six-item tariff to the initial unapproved 2027 draft."""
from django.db import migrations
from django.db.models import F

TYPE_KEYS = ("ORDINARY", "PASSIVE", "HONORARY")
TARIFFS = {
    "LOCAL_CLUB": (1200, 1200, 0),
    "IVR": (2750, 2550, 2750),
    "DIB": (358, 0, 0),
    "LEGAL_PROTECTION": (220, 0, 0),
    "IGV": (150, 150, 150),
    "DIB_ADVERTISING": (26, 26, 26),
}
LEGACY_KEYS = (
    "KIV_EXTRA",
    "IGV_EXTRA_200",
    "IGV_EXTRA_450",
    "VOLUNTARY_SUPPLEMENT_2000",
    "VOLUNTARY_SUPPLEMENT_3000",
    "VOLUNTARY_SUPPLEMENT_4000",
    "VOLUNTARY_SUPPLEMENT_6000",
    "VOLUNTARY_SUPPLEMENT_8000",
)
OLD_NOTE = "Vorläufige Beitragswerte für 2027, noch nicht beschlossen. Ortsvereinsbeitrag: 12 EUR; Ehrenmitglieder sind davon befreit. Gültigkeit des passiven Tarifs und Datum der Erhöhung von 5 EUR bitte bestätigen. Verbandswerte für ordentliche Mitglieder sind ein Vorschlag anhand des Vollmitgliedstarifs; abweichende Tarife, insbesondere für passive und Ehrenmitglieder, sind noch zu klären. Die aktuelle Verbandsordnung, Empfänger und Zahlungsfristen vor der Freigabe prüfen. Die Kreisrückvergütung ist bereits im IVR-Beitrag enthalten.\n\nHistorische Vereinsbeitragsordnung: https://drive.google.com/file/d/1II5z9dWY_-blXtvYv1uLO4GZfFaRJMPg/view\nIVR-Beitragsordnung 2026: https://www.bzv-siegburg.de/wp-content/uploads/2025/10/Richtlinien-fuer-Beitraege-und-Beitragsordnung-2026_IVR2304.pdf\nHinweis auf unveränderte Verbandswerte 2027: https://eschweiler-bienenfreunde.de/jahresbeitrag-2025-26-27.html"
SOURCE_NOTE = "Beitragsstruktur laut Mitteilung des Vorsitzenden Michael Fuchs vom 16.12.2026. Sechs Beitragsarten; keine weiteren Standardabgaben oder Zusatzversicherungen. IVR für Ehrenmitglieder zum Regelsatz; Völkerabgaben je tatsächlich vorhandenem Volk (Auslegung der Mitteilung, bei Bedarf bestätigen). Stichtag, Fälligkeit, Nachmeldefrist und formale Beschlussgrundlage noch eintragen. Entwurf, keine Freigabe."
RATE_NOTE = "Mitteilung des Vorsitzenden vom 16.12.2026; siehe Quellen des Jahrestarifs."


def archive_unused_items(items, rates):
    used = rates.filter(scope="type", enabled=True).values("item_id")
    return items.filter(key__in=LEGACY_KEYS, generation=0, is_active=True).exclude(
        pk__in=used,
    ).update(is_active=False, generation=F("generation") + 1)


def seed_type_rates(schedule, rates, items, kinds):
    changed = False
    for item in items.filter(key__in=TARIFFS, is_active=True, generation=0).select_related("recipient"):
        basis = "per_colony" if item.key in {"IGV", "DIB_ADVERTISING"} else "annual"
        if item.basis != basis:
            continue
        for key, cents in zip(TYPE_KEYS, TARIFFS[item.key], strict=True):
            kind = kinds.get(key)
            if kind is None:
                continue
            rate, created = rates.get_or_create(
                schedule_id=schedule.pk, item_id=item.pk, membership_type_id=kind,
                association_group_id=None, defaults={
                    "label": item.name, "recipient_id": item.recipient_id, "recipient_name": item.recipient.name,
                    "purpose": item.purpose, "basis": basis, "scope": "type", "required": item.required,
                    "option_group": item.option_group, "enabled": True, "source_note": RATE_NOTE,
                    "annual_cents": cents if basis == "annual" else None,
                    "per_colony_cents": cents if basis == "per_colony" else None,
                },
            )
            changed |= created
            # Existing amounts and manually maintained evidence are not overwritten.
            expected = (cents, None) if basis == "annual" else (None, cents)
            if (not created and rate.enabled and (rate.annual_cents, rate.per_colony_cents) == expected
                    and (rate.source_note.startswith("Vorschlag aus Vollmitgliedstarif: ")
                         or rate.source_note.startswith("local_owner; "))):
                rate.source_note = RATE_NOTE
                rate.save(update_fields=["source_note"])
                changed = True
    return changed


def apply_tariffs(apps, schema_editor):
    alias = schema_editor.connection.alias
    items = apps.get_model("fees", "FeeItem").objects.using(alias)
    rates = apps.get_model("fees", "FeeRate").objects.using(alias)
    schedules = apps.get_model("fees", "FeeSchedule").objects.using(alias)
    kinds = dict(apps.get_model("members", "MembershipType").objects.using(alias).filter(
        key__in=TYPE_KEYS,
    ).values_list("key", "pk"))
    archive_unused_items(items, rates)
    schedule = schedules.filter(year=2027, version=1, approved_at__isnull=True, matrix_mode=True).first()
    if schedule is None:
        return
    changed = seed_type_rates(schedule, rates, items, kinds)
    if schedule.source_note == OLD_NOTE:
        schedule.source_note = SOURCE_NOTE
        changed = True
    if changed:
        schedule.generation += 1
        schedule.save(update_fields=["source_note", "generation"])


class Migration(migrations.Migration):
    dependencies = [("fees", "0003_membership_type_matrix")]
    # Do not undo tariff data or administrator changes on seed rollback.
    operations = [migrations.RunPython(apply_tariffs, migrations.RunPython.noop)]
