from django.db import migrations


def seed_types(apps, schema_editor):
    alias = schema_editor.connection.alias
    types = apps.get_model("members", "MembershipType").objects.using(alias)
    versions = apps.get_model("members", "MembershipTypeVersion").objects.using(alias)
    for key, name, exempt in (
        ("ORDINARY", "Ordentliches Mitglied", False),
        ("PASSIVE", "Passives Mitglied", False),
        ("HONORARY", "Ehrenmitglied", True),
    ):
        if types.filter(key=key).exists() or types.filter(name__iexact=name).exists():
            continue
        kind = types.create(key=key, name=name)
        versions.create(membership_type=kind, local_fee_exempt=exempt)


class Migration(migrations.Migration):
    dependencies = [("members", "0001_initial")]
    # Preserve administrator-maintained types and versions on a seed rollback.
    operations = [migrations.RunPython(seed_types, migrations.RunPython.noop)]
