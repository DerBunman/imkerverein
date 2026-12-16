"""Frozen draft inputs from docs/data/fee-defaults-2027.json; no live activation."""
from django.db import migrations

RECIPIENTS = (
    ("LOCAL", "Imkerverein Brohltal"),
    ("IVR", "Imkerverband Rheinland"),
    ("DIB", "Deutscher Imkerbund"),
    ("INSURANCE", "Versicherung via IVR"),
    ("DISTRICT", "Kreisimkerverband Ahrweiler"),
)
GROUPS = (
    ("FULL", "Vollmitglied"),
    ("YOUTH", "Jugendmitglied"),
    ("HONORARY_IVR_APPROVED_NO_COLONIES", "IVR-Ehrenmitglied ohne Völker (anerkannt)"),
    ("HONORARY_DIB_WITH_COLONIES", "DIB-Ehrenmitglied mit Völkern"),
    ("PASSIVE_IVR", "Passives IVR-Mitglied"),
    ("SUPPORTER", "Fördergruppe (ungeklärt)"),
)
ITEMS = (
    ("LOCAL_CLUB", "Ortsvereinsbeitrag", "LOCAL", "annual", "type", True, "", True),
    ("IVR", "IVR-Mitgliedsbeitrag", "IVR", "annual", "group", True, "", True),
    ("DIB", "DIB-Mitgliedsbeitrag", "DIB", "annual", "group", True, "", True),
    ("LEGAL_PROTECTION", "Rechtsschutzversicherung", "INSURANCE", "annual", "group", True, "", True),
    ("IGV", "Imkerglobalversicherung", "INSURANCE", "per_colony", "group", True, "", True),
    ("DIB_ADVERTISING", "DIB-Werbebeitrag", "DIB", "per_colony", "group", True, "", True),
    ("KIV_EXTRA", "Zusätzlicher Kreisverbandsbeitrag Ahrweiler (falls beschlossen)", "DISTRICT", "annual", "group", False, "", False),
    ("IGV_EXTRA_200", "IGV-Zusatz – 2,00 EUR", "INSURANCE", "annual", "group", False, "IGV_EXTRA", True),
    ("IGV_EXTRA_450", "IGV-Zusatz – 4,50 EUR", "INSURANCE", "annual", "group", False, "IGV_EXTRA", True),
    ("VOLUNTARY_SUPPLEMENT_2000", "Freiwillige Ergänzungsversicherung – 20,00 EUR", "INSURANCE", "annual", "group", False, "VOLUNTARY_SUPPLEMENT", True),
    ("VOLUNTARY_SUPPLEMENT_3000", "Freiwillige Ergänzungsversicherung – 30,00 EUR", "INSURANCE", "annual", "group", False, "VOLUNTARY_SUPPLEMENT", True),
    ("VOLUNTARY_SUPPLEMENT_4000", "Freiwillige Ergänzungsversicherung – 40,00 EUR", "INSURANCE", "annual", "group", False, "VOLUNTARY_SUPPLEMENT", True),
    ("VOLUNTARY_SUPPLEMENT_6000", "Freiwillige Ergänzungsversicherung – 60,00 EUR", "INSURANCE", "annual", "group", False, "VOLUNTARY_SUPPLEMENT", True),
    ("VOLUNTARY_SUPPLEMENT_8000", "Freiwillige Ergänzungsversicherung – 80,00 EUR", "INSURANCE", "annual", "group", False, "VOLUNTARY_SUPPLEMENT", True),
)
RATES = (
    ("LOCAL_CLUB", "ORDINARY", None, 1200, None, True, "local_owner; local_2020 nur historischer Hinweis. Passiver Tarif und Wirksamkeit offen."),
    ("LOCAL_CLUB", "PASSIVE", None, 1200, None, True, "local_owner; local_2020 nur historischer Hinweis. Passiver Tarif und Wirksamkeit offen."),
    ("LOCAL_CLUB", "HONORARY", None, 0, None, True, "local_owner; local_2020 nur historischer Hinweis. Passiver Tarif und Wirksamkeit offen."),
    ("IVR", None, "FULL", 2750, None, True, "ivr_2026; ivr_2027_secondary; aktuelle Ordnung und Anwendbarkeit offen."),
    ("DIB", None, "FULL", 358, None, True, "ivr_2026; ivr_2027_secondary; aktuelle Ordnung und Anwendbarkeit offen."),
    ("LEGAL_PROTECTION", None, "FULL", 220, None, True, "ivr_2026; ivr_2027_secondary; aktuelle Ordnung und Anwendbarkeit offen."),
    ("IGV", None, "FULL", None, 150, True, "ivr_2026; ivr_2027_secondary; aktuelle Ordnung und Anwendbarkeit offen."),
    ("DIB_ADVERTISING", None, "FULL", None, 26, True, "ivr_2026; ivr_2027_secondary; aktuelle Ordnung und Anwendbarkeit offen."),
    ("IVR", None, "YOUTH", 780, None, True, "ivr_2026; ivr_2027_secondary; aktuelle Ordnung und Anwendbarkeit offen."),
    ("DIB", None, "YOUTH", 0, None, True, "ivr_2026; ivr_2027_secondary; aktuelle Ordnung und Anwendbarkeit offen."),
    ("LEGAL_PROTECTION", None, "YOUTH", 220, None, True, "ivr_2026; ivr_2027_secondary; aktuelle Ordnung und Anwendbarkeit offen."),
    ("IGV", None, "YOUTH", None, 150, True, "ivr_2026; ivr_2027_secondary; aktuelle Ordnung und Anwendbarkeit offen."),
    ("DIB_ADVERTISING", None, "YOUTH", None, 26, True, "ivr_2026; ivr_2027_secondary; aktuelle Ordnung und Anwendbarkeit offen."),
    ("IVR", None, "HONORARY_IVR_APPROVED_NO_COLONIES", 0, None, True, "ivr_2026; ivr_2027_secondary; aktuelle Ordnung und Anwendbarkeit offen."),
    ("DIB", None, "HONORARY_IVR_APPROVED_NO_COLONIES", 0, None, True, "ivr_2026; ivr_2027_secondary; aktuelle Ordnung und Anwendbarkeit offen."),
    ("LEGAL_PROTECTION", None, "HONORARY_IVR_APPROVED_NO_COLONIES", 0, None, True, "ivr_2026; ivr_2027_secondary; aktuelle Ordnung und Anwendbarkeit offen."),
    ("IGV", None, "HONORARY_IVR_APPROVED_NO_COLONIES", None, 0, True, "ivr_2026; ivr_2027_secondary; aktuelle Ordnung und Anwendbarkeit offen."),
    ("DIB_ADVERTISING", None, "HONORARY_IVR_APPROVED_NO_COLONIES", None, 0, True, "ivr_2026; ivr_2027_secondary; aktuelle Ordnung und Anwendbarkeit offen."),
    ("IVR", None, "HONORARY_DIB_WITH_COLONIES", 2750, None, True, "ivr_2026; ivr_2027_secondary; aktuelle Ordnung und Anwendbarkeit offen."),
    ("DIB", None, "HONORARY_DIB_WITH_COLONIES", 0, None, True, "ivr_2026; ivr_2027_secondary; aktuelle Ordnung und Anwendbarkeit offen."),
    ("LEGAL_PROTECTION", None, "HONORARY_DIB_WITH_COLONIES", 220, None, True, "ivr_2026; ivr_2027_secondary; aktuelle Ordnung und Anwendbarkeit offen."),
    ("IGV", None, "HONORARY_DIB_WITH_COLONIES", None, 150, True, "ivr_2026; ivr_2027_secondary; aktuelle Ordnung und Anwendbarkeit offen."),
    ("DIB_ADVERTISING", None, "HONORARY_DIB_WITH_COLONIES", None, 26, True, "ivr_2026; ivr_2027_secondary; aktuelle Ordnung und Anwendbarkeit offen."),
    ("IVR", None, "PASSIVE_IVR", 2550, None, True, "ivr_2026; ivr_2027_secondary; aktuelle Ordnung und Anwendbarkeit offen."),
    ("DIB", None, "PASSIVE_IVR", 0, None, True, "ivr_2026; ivr_2027_secondary; aktuelle Ordnung und Anwendbarkeit offen."),
    ("LEGAL_PROTECTION", None, "PASSIVE_IVR", 0, None, True, "ivr_2026; ivr_2027_secondary; aktuelle Ordnung und Anwendbarkeit offen."),
    ("IGV", None, "PASSIVE_IVR", None, 0, True, "ivr_2026; ivr_2027_secondary; aktuelle Ordnung und Anwendbarkeit offen."),
    ("DIB_ADVERTISING", None, "PASSIVE_IVR", None, 0, True, "ivr_2026; ivr_2027_secondary; aktuelle Ordnung und Anwendbarkeit offen."),
    ("IVR", None, "SUPPORTER", None, None, True, "ivr_2026; ivr_2027_secondary; aktuelle Ordnung und Anwendbarkeit offen."),
    ("DIB", None, "SUPPORTER", None, None, True, "ivr_2026; ivr_2027_secondary; aktuelle Ordnung und Anwendbarkeit offen."),
    ("LEGAL_PROTECTION", None, "SUPPORTER", None, None, True, "ivr_2026; ivr_2027_secondary; aktuelle Ordnung und Anwendbarkeit offen."),
    ("IGV", None, "SUPPORTER", None, None, True, "ivr_2026; ivr_2027_secondary; aktuelle Ordnung und Anwendbarkeit offen."),
    ("DIB_ADVERTISING", None, "SUPPORTER", None, None, True, "ivr_2026; ivr_2027_secondary; aktuelle Ordnung und Anwendbarkeit offen."),
    ("KIV_EXTRA", None, None, None, None, False, "Zusätzlicher Beitrag nur nach Beschluss. 2,10 EUR Kreisrückvergütung bereits in IVR enthalten."),
    ("IGV_EXTRA_200", None, None, 200, None, False, "Tarifentwurf; berechtigte Verbandsgruppen und Wahlbedingungen offen."),
    ("IGV_EXTRA_450", None, None, 450, None, False, "Tarifentwurf; berechtigte Verbandsgruppen und Wahlbedingungen offen."),
    ("VOLUNTARY_SUPPLEMENT_2000", None, None, 2000, None, False, "Tarifentwurf; berechtigte Verbandsgruppen und Wahlbedingungen offen."),
    ("VOLUNTARY_SUPPLEMENT_3000", None, None, 3000, None, False, "Tarifentwurf; berechtigte Verbandsgruppen und Wahlbedingungen offen."),
    ("VOLUNTARY_SUPPLEMENT_4000", None, None, 4000, None, False, "Tarifentwurf; berechtigte Verbandsgruppen und Wahlbedingungen offen."),
    ("VOLUNTARY_SUPPLEMENT_6000", None, None, 6000, None, False, "Tarifentwurf; berechtigte Verbandsgruppen und Wahlbedingungen offen."),
    ("VOLUNTARY_SUPPLEMENT_8000", None, None, 8000, None, False, "Tarifentwurf; berechtigte Verbandsgruppen und Wahlbedingungen offen."),
)
SOURCE_NOTE = "Entwurf aus docs/data/fee-defaults-2027.json (Schema 1). Local fee 1200 cents confirmed by project owner on 2026-12-14; effective date of increase from 500 cents unknown. Ordinary/passive applicability carried forward from 2020 rules, verify current resolution; honorary local fee exemption confirmed by project owner on 2026-12-14; no association waiver implied. IVR values verified in 2026 schedule and reported unchanged for 2027 by Eschweiler Bienenfreunde. Verify official 2027 schedule, exact eligibility and deadlines before activation. Recipient denotes economic beneficiary; actual remittance channel must be configured. Null means unknown; no automatic zero. Quellen: local_owner: 2026-12-14; local_2020: https://drive.google.com/file/d/1II5z9dWY_-blXtvYv1uLO4GZfFaRJMPg/view; ivr_2026: https://www.bzv-siegburg.de/wp-content/uploads/2025/10/Richtlinien-fuer-Beitraege-und-Beitragsordnung-2026_IVR2304.pdf; ivr_2027_secondary: https://eschweiler-bienenfreunde.de/jahresbeitrag-2025-26-27.html"


def seed(apps, schema_editor):
    alias = schema_editor.connection.alias
    recipients = apps.get_model("fees", "FeeRecipient").objects.using(alias)
    groups = apps.get_model("fees", "AssociationFeeGroup").objects.using(alias)
    items = apps.get_model("fees", "FeeItem").objects.using(alias)
    schedules = apps.get_model("fees", "FeeSchedule").objects.using(alias)
    rates = apps.get_model("fees", "FeeRate").objects.using(alias)
    types = apps.get_model("members", "MembershipType").objects.using(alias)
    schedule, created = schedules.get_or_create(year=2027, version=1, defaults={"source_note": SOURCE_NOTE})
    if not created:
        return
    recipient_map = {key: recipients.get_or_create(key=key, defaults={"name": name})[0]
                     for key, name in RECIPIENTS}
    group_map = {key: groups.get_or_create(key=key, defaults={"name": name})[0] for key, name in GROUPS}
    item_map = {}
    for key, name, recipient, basis, scope, required, option_group, active in ITEMS:
        item_map[key] = items.get_or_create(key=key, defaults={
            "name": name, "recipient": recipient_map[recipient], "basis": basis, "scope": scope,
            "required": required, "option_group": option_group, "is_active": active,
        })[0]
    type_map = {kind.key: kind for kind in types.filter(key__in=["ORDINARY", "PASSIVE", "HONORARY"])}
    for key, kind, group, annual, colony, enabled, note in RATES:
        if kind and kind not in type_map:
            # Missing seed identity must not be silently mapped to a custom type.
            continue
        item = item_map[key]
        rates.create(schedule=schedule, item=item, membership_type=type_map.get(kind),
                     association_group=group_map.get(group), annual_cents=annual,
                     per_colony_cents=colony, enabled=enabled, source_note=note,
                     label=item.name, recipient_id=item.recipient_id, recipient_name=item.recipient.name,
                     purpose=item.purpose, basis=item.basis, scope=item.scope, required=item.required, option_group=item.option_group)


class Migration(migrations.Migration):
    dependencies = [("fees", "0001_initial")]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
