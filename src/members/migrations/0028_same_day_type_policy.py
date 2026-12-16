from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("members", "0027_colony_year_change")]
    operations = [
        migrations.AddField(model_name="membershiptypeversion", name="superseded",
                            field=models.BooleanField(default=False, editable=False)),
        migrations.RemoveConstraint(model_name="membershiptypeversion", name="members_type_version_interval"),
        migrations.AddConstraint(model_name="membershiptypeversion", constraint=models.CheckConstraint(name="members_type_version_interval", condition=(
                models.Q(superseded=False) & (
                    models.Q(valid_from__isnull=True, valid_until__isnull=True)
                    | (models.Q(valid_from__isnull=False) & (
                        models.Q(valid_until__isnull=True) | models.Q(valid_until__gt=models.F("valid_from"))
                    ))
                ) | models.Q(superseded=True, approved_at__isnull=False, valid_from__isnull=False,
                             valid_until__isnull=False, valid_until=models.F("valid_from"))
            ))),
    ]
