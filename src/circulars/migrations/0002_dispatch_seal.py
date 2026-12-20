from django.db import migrations, models


def preserve_seal(apps, schema_editor):
    CircularDispatch = apps.get_model("circulars", "CircularDispatch")
    if CircularDispatch.objects.using(schema_editor.connection.alias).filter(
        sealed_at__isnull=False,
    ).exists():
        raise RuntimeError("Rollback would discard circular data seal.")


class Migration(migrations.Migration):

    dependencies = [
        ("circulars", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="circulardispatch",
            name="recipient_digest",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
        migrations.AddField(
            model_name="circulardispatch",
            name="sealed_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddConstraint(
            model_name="circulardispatch",
            constraint=models.CheckConstraint(
                condition=models.Q(("sealed_at__isnull", True))
                | ~models.Q(("recipient_digest", "")),
                name="circ_dispatch_seal_digest_nonempty",
            ),
        ),
        migrations.RunPython(migrations.RunPython.noop, preserve_seal),
    ]
