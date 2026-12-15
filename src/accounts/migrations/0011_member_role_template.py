from django.db import migrations


def seed_member_template(apps, schema_editor):
    role = apps.get_model("accounts", "Role")
    roles = role.objects.using(schema_editor.connection.alias)
    if roles.filter(template_key="MEMBER").exists() or roles.filter(name__iexact="Mitglied").exists():
        return
    roles.create(
        name="Mitglied",
        template_key="MEMBER",
        office_hint="",
        description="Grundrolle für Vereinsmitglieder – Berechtigungen ausdrücklich festlegen.",
    )


class Migration(migrations.Migration):
    dependencies = [("accounts", "0010_internal_download_read_permission")]
    # Preserve user-maintained permissions and assignments on rollback.
    operations = [migrations.RunPython(seed_member_template, migrations.RunPython.noop)]
