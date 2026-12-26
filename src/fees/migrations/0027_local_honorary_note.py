"""Clarify local honorary status in the draft 2027 tariff source note."""

from django.db import migrations

OLD_NOTE = (
    "Entwurf gemäß Vorsitzendenmitteilung und Projektauftraggeber vom 16.12.2026 "
    "sowie IVR-Beitragsordnung 2027, S. 1–2. Ehrenmitglieder mit Bienen erhalten "
    "vorläufig Vollmitgliedstarife ohne Ortsvereinsbeitrag; ohne Bienen "
    "vollständige Befreiung nur bei bestätigter IVR-Anerkennung. DIB-Ehrenstatus "
    "gesondert prüfen. Passive IVR-Mitglieder ohne Völker/Versicherungsschutz. "
    "Zusatzversicherungen freiwillig für ordentlich und Ehrenmitglied mit Bienen. "
    "Verband: Hauptmeldung 01.01.2027, Zahlung bis 31.03.2027 bei fristgerechter "
    "Meldung, Nachmeldungen bis 30.09.2027. Interne Fristen und formale "
    "Beschlussgrundlage noch festlegen."
)
NEW_NOTE = (
    "Entwurf gemäß Vorsitzendenmitteilung und Projektauftraggeber vom 16.12.2026 "
    "sowie IVR-Beitragsordnung 2027, S. 1–2. Die Ehrenmitgliedschaft ist rein lokal "
    "(kein IVR- oder DIB-Ehrenstatus): Ehrenmitglieder mit Bienen sind aktiv und "
    "erhalten vorläufig Vollmitgliedstarife ohne Ortsvereinsbeitrag; Ehrenmitglieder "
    "ohne Bienen sind passiv, der lokale Ortsbeitrag beträgt 0 EUR, die externen "
    "Verbandstarife sind vor Freigabe gesondert zu klären und die hinterlegten "
    "0-Cent-Ansätze begründen keine bestätigte Verbandsbefreiung. Passive "
    "IVR-Mitglieder ohne Völker/Versicherungsschutz. Zusatzversicherungen freiwillig "
    "für ordentlich und Ehrenmitglied mit Bienen. Verband: Hauptmeldung 01.01.2027, "
    "Zahlung bis 31.03.2027 bei fristgerechter Meldung, Nachmeldungen bis 30.09.2027. "
    "Interne Fristen und formale Beschlussgrundlage noch festlegen."
)


def update_note(apps, schema_editor):
    alias = schema_editor.connection.alias
    schedules = apps.get_model("fees", "FeeSchedule").objects.using(alias)
    schedules.filter(
        year=2027, version=1, approved_at__isnull=True, matrix_mode=True,
        source_note=OLD_NOTE,
    ).update(source_note=NEW_NOTE)


def restore_note(apps, schema_editor):
    alias = schema_editor.connection.alias
    schedules = apps.get_model("fees", "FeeSchedule").objects.using(alias)
    schedules.filter(
        year=2027, version=1, approved_at__isnull=True, matrix_mode=True,
        source_note=NEW_NOTE,
    ).update(source_note=OLD_NOTE)


class Migration(migrations.Migration):
    dependencies = [("fees", "0026_associationaudit_associationevidenceadjustment_and_more")]
    operations = [
        migrations.RunPython(update_note, restore_note),
    ]
