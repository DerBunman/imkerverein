"""Clarify that honorary membership is a local club status, not IVR/DIB honorary."""

from django.db import migrations

OLD_NO_BEES = (
    "Ehrenmitglied ohne eigene Bienenvölker. Vollständige Verbandsbefreiung "
    "nur bei bestätigter entsprechender Einstufung durch den IVR."
)
NEW_WITH_BEES = (
    "Ehrenmitglied des Imkervereins Brohltal mit eigenen Bienenvölkern. "
    "Rein lokale Ehrenmitgliedschaft; kein IVR- oder DIB-Ehrenstatus."
)
NEW_NO_BEES = (
    "Ehrenmitglied des Imkervereins Brohltal ohne eigene Bienenvölker. "
    "Rein lokale Ehrenmitgliedschaft; kein IVR- oder DIB-Ehrenstatus. "
    "Externe Verbandstarife sind vor Freigabe gesondert zu klären."
)


def update_descriptions(apps, schema_editor):
    alias = schema_editor.connection.alias
    kinds = apps.get_model("members", "MembershipType").objects.using(alias)
    # Only replace the exact seeded description or an empty one; keep any
    # administrator-maintained text untouched.
    kinds.filter(key="HONORARY_NO_BEES", description=OLD_NO_BEES).update(description=NEW_NO_BEES)
    kinds.filter(key="HONORARY", description="").update(description=NEW_WITH_BEES)


def restore_descriptions(apps, schema_editor):
    alias = schema_editor.connection.alias
    kinds = apps.get_model("members", "MembershipType").objects.using(alias)
    kinds.filter(key="HONORARY_NO_BEES", description=NEW_NO_BEES).update(description=OLD_NO_BEES)
    kinds.filter(key="HONORARY", description=NEW_WITH_BEES).update(description="")


class Migration(migrations.Migration):
    dependencies = [("members", "0034_sequential_member_numbers")]
    operations = [
        migrations.RunPython(update_descriptions, restore_descriptions),
    ]
