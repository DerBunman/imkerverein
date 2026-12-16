"""Add a configurable non-beekeeping honorary type without moving memberships."""

from django.db import migrations

NAME = "Ehrenmitglied ohne Bienen"
DESCRIPTION = (
    "Ehrenmitglied ohne eigene Bienenvölker. Vollständige Verbandsbefreiung "
    "nur bei bestätigter entsprechender Einstufung durch den IVR."
)


def seed_honorary_types(apps, schema_editor):
    alias = schema_editor.connection.alias
    kinds = apps.get_model("members", "MembershipType").objects.using(alias)
    versions = apps.get_model("members", "MembershipTypeVersion").objects.using(alias)
    if not kinds.filter(name__iexact="Ehrenmitglied mit Bienen").exists():
        kinds.filter(key="HONORARY", name="Ehrenmitglied", statutory_class="honorary").update(
            name="Ehrenmitglied mit Bienen",
        )
    if kinds.filter(key="HONORARY_NO_BEES").exists() or kinds.filter(name__iexact=NAME).exists():
        return
    kind = kinds.create(
        key="HONORARY_NO_BEES", name=NAME, description=DESCRIPTION,
        statutory_class="honorary", colony_reporting_default=False,
    )
    versions.create(membership_type=kind, local_fee_exempt=True, colony_reporting_required=False)


class Migration(migrations.Migration):
    dependencies = [("members", "0030_public_profile")]
    # Preserve existing types and membership references on seed rollback.
    operations = [migrations.RunPython(seed_honorary_types, migrations.RunPython.noop)]
