from django.db import migrations, models


def preserve_validation_state(apps, schema_editor):
    CircularDispatch = apps.get_model("circulars", "CircularDispatch")
    if CircularDispatch.objects.using(schema_editor.connection.alias).filter(
        sealed_at__isnull=False,
    ).exists():
        raise RuntimeError("Rollback would discard circular data validation state.")


class Migration(migrations.Migration):

    dependencies = [
        ("circulars", "0003_dispatch_scope_and_validation"),
    ]

    operations = [
        migrations.AddField(
            model_name="circulardispatch",
            name="scope_checked_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="circulardispatch",
            name="validation_error",
            field=models.CharField(blank=True, default="", max_length=32),
        ),
        migrations.RunPython(migrations.RunPython.noop, preserve_validation_state),
    ]
