from django.db import migrations, models


def guard_reverse(apps, schema_editor):
    """Refuse to drop the suspension flag while any member still has it set.

    Dropping the column would silently lose an active B03 rights-suspension
    state. Reversing is allowed only when no member has ``rights_suspended=True``.
    """
    alias = schema_editor.connection.alias
    schema_editor.execute("LOCK TABLE members_member IN ACCESS EXCLUSIVE MODE")
    Member = apps.get_model("members", "Member")
    if Member.objects.using(alias).filter(rights_suspended=True).exists():
        raise RuntimeError(
            "Rückmigration von members.0036 ist nicht unterstützt: mindestens ein Mitglied hat "
            "rights_suspended=True. Das Ruhen-Flag würde still verloren gehen. Bitte das "
            "Ruhen der Mitgliedsrechte zuerst fachlich klären und aufheben."
        )


class Migration(migrations.Migration):
    dependencies = [("members", "0035_local_honorary_description")]
    operations = [
        migrations.AddField(
            model_name="member",
            name="rights_suspended",
            field=models.BooleanField(default=False),
        ),
        migrations.RunPython(migrations.RunPython.noop, guard_reverse),
    ]
