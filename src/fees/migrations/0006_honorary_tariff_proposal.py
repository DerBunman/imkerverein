"""Seed the four-type tariff proposal, preserving maintained amounts."""

from django.db import migrations

OLD_NOTE = "Grundbeiträge laut Vorsitzendenmitteilung vom 16.12.2026; freiwillige Versicherungen laut IVR-Beitragsordnung 2027, S. 1–2 (Richtlinien-fuer-Beitraege-und-Beitragsordnung-2027_IVR2304.pdf). Verbandsmeldestichtag 01.01.2027, Verbandszahlung bis 31.03.2027 bei fristgerechter Meldung, Nachmeldungen bis 30.09.2027. Interne Fristen und formale Freigabe separat festlegen. Passive IVR-Mitglieder ohne Versicherungsschutz. Ehren-IVR-Einstufung und Rechtsschutzabweichung vor Freigabe klären. Keine automatische Versicherungswahl."
OLD_RATE_NOTE = "Mitteilung des Vorsitzenden vom 16.12.2026; siehe Quellen des Jahrestarifs."
OLD_OPTION_NOTE = "IVR-Beitragsordnung 2027, S. 1–2; freiwillige Auswahl."
SOURCE_NOTE = "Entwurf gemäß Vorsitzendenmitteilung und Projektauftraggeber vom 16.12.2026 sowie IVR-Beitragsordnung 2027, S. 1–2. Ehrenmitglieder mit Bienen erhalten vorläufig Vollmitgliedstarife ohne Ortsvereinsbeitrag; ohne Bienen vollständige Befreiung nur bei bestätigter IVR-Anerkennung. DIB-Ehrenstatus gesondert prüfen. Passive IVR-Mitglieder ohne Völker/Versicherungsschutz. Zusatzversicherungen freiwillig für ordentlich und Ehrenmitglied mit Bienen. Verband: Hauptmeldung 01.01.2027, Zahlung bis 31.03.2027 bei fristgerechter Meldung, Nachmeldungen bis 30.09.2027. Interne Fristen und formale Beschlussgrundlage noch festlegen."
RATE_NOTE = "Tarifvorschlag nach Auftraggeberpräzisierung 16.12.2026 und IVR-Ordnung 2027; Verbandseinstufung vor Freigabe bestätigen."
CORE_KEYS = ("LOCAL_CLUB", "IVR", "DIB", "LEGAL_PROTECTION", "IGV", "DIB_ADVERTISING")
OPTION_KEYS = (
    "IGV_EXTRA_200", "IGV_EXTRA_450", "VOLUNTARY_SUPPLEMENT_2000",
    "VOLUNTARY_SUPPLEMENT_3000", "VOLUNTARY_SUPPLEMENT_4000",
    "VOLUNTARY_SUPPLEMENT_6000", "VOLUNTARY_SUPPLEMENT_8000",
)


def update_unchanged_core(rates):
    changed = rates.filter(
        membership_type__key="HONORARY", item__key="DIB",
        scope="type", enabled=True, annual_cents=0, source_note=OLD_RATE_NOTE,
    ).update(annual_cents=358, source_note=RATE_NOTE)
    changed += rates.filter(
        membership_type__key="HONORARY", item__key="LEGAL_PROTECTION",
        scope="type", enabled=True, annual_cents=0, source_note=OLD_RATE_NOTE,
    ).update(annual_cents=220, source_note=RATE_NOTE)
    for key, old in (("IGV", 150), ("DIB_ADVERTISING", 26)):
        changed += rates.filter(
            membership_type__key="PASSIVE", item__key=key,
            scope="type", enabled=True, per_colony_cents=old, source_note=OLD_RATE_NOTE,
        ).update(per_colony_cents=0, source_note=RATE_NOTE)
    return changed


def seed_zero_rates(schedule, items, rates, kind):
    changed = 0
    if kind is None:
        return changed
    for item in items.filter(key__in=CORE_KEYS, is_active=True, required=True).select_related("recipient"):
        if item.basis not in {"annual", "per_colony"}:
            continue
        _, created = rates.get_or_create(
            schedule_id=schedule.pk, item_id=item.pk, membership_type_id=kind.pk,
            association_group_id=None, defaults={
                "label": item.name, "recipient_id": item.recipient_id, "recipient_name": item.recipient.name,
                "purpose": item.purpose, "basis": item.basis, "scope": "type", "required": True,
                "option_group": "", "enabled": True, "source_note": RATE_NOTE,
                "annual_cents": 0 if item.basis == "annual" else None,
                "per_colony_cents": 0 if item.basis == "per_colony" else None,
            },
        )
        changed += created
    return changed


def apply_proposal(apps, schema_editor):
    alias = schema_editor.connection.alias
    items = apps.get_model("fees", "FeeItem").objects.using(alias)
    rates = apps.get_model("fees", "FeeRate").objects.using(alias)
    schedules = apps.get_model("fees", "FeeSchedule").objects.using(alias)
    kinds = apps.get_model("members", "MembershipType").objects.using(alias)
    schedule = schedules.filter(year=2027, version=1, approved_at__isnull=True, matrix_mode=True).first()
    if schedule is None:
        return
    own_rates = rates.filter(schedule_id=schedule.pk)
    changed = update_unchanged_core(own_rates)
    changed += own_rates.filter(
        scope="type", membership_type__key="HONORARY", item__key__in=OPTION_KEYS,
        item__is_active=True, required=False, enabled=False, source_note=OLD_OPTION_NOTE,
    ).update(enabled=True, source_note=RATE_NOTE)
    kind = kinds.filter(
        key="HONORARY_NO_BEES", name="Ehrenmitglied ohne Bienen", statutory_class="honorary",
        colony_reporting_default=False,
    ).first()
    changed += seed_zero_rates(schedule, items, rates, kind)
    if schedule.source_note == OLD_NOTE:
        schedule.source_note = SOURCE_NOTE
        changed += 1
    if changed:
        schedule.generation += 1
        schedule.save(update_fields=["source_note", "generation"])


class Migration(migrations.Migration):
    dependencies = [
        ("fees", "0005_ivr_optional_insurance_2027"),
        ("members", "0031_honorary_types"),
    ]
    # Preserve maintained amounts and evidence on seed rollback.
    operations = [migrations.RunPython(apply_proposal, migrations.RunPython.noop)]
