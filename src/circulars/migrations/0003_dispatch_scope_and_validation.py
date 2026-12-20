from django.db import migrations, models


def preserve_scope_data(apps, schema_editor):
    CircularDispatch = apps.get_model("circulars", "CircularDispatch")
    if CircularDispatch.objects.using(schema_editor.connection.alias).filter(
        sealed_at__isnull=False,
    ).exists():
        raise RuntimeError("Rollback would discard circular data scope validation.")


class Migration(migrations.Migration):

    dependencies = [
        ("circulars", "0002_dispatch_seal"),
    ]

    operations = [
        migrations.AddField(
            model_name="circulardispatch",
            name="recipient_scope_digest",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
        migrations.AddField(
            model_name="circulardispatch",
            name="validation_checked_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.RunPython(migrations.RunPython.noop, preserve_scope_data),
    ]
