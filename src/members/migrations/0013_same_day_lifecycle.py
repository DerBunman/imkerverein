from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("members", "0012_statutory_type_class")]
    operations = [
        migrations.AddField(model_name="membership", name="superseded",
                            field=models.BooleanField(default=False, editable=False)),
        migrations.AddField(model_name="membershipstatusperiod", name="superseded",
                            field=models.BooleanField(default=False, editable=False)),
        migrations.RemoveConstraint(model_name="membership", name="members_membership_interval"),
        migrations.RemoveConstraint(model_name="membershipstatusperiod", name="members_status_interval"),
        migrations.AddConstraint(model_name="membership", constraint=models.CheckConstraint(
            name="members_membership_interval", condition=(
                models.Q(superseded=False) & (models.Q(valid_until__isnull=True) | models.Q(valid_until__gt=models.F("valid_from")))
                | models.Q(superseded=True, valid_until__isnull=False, valid_until=models.F("valid_from"))
            ))),
        migrations.AddConstraint(model_name="membershipstatusperiod", constraint=models.CheckConstraint(
            name="members_status_interval", condition=(
                models.Q(superseded=False) & (models.Q(valid_until__isnull=True) | models.Q(valid_until__gt=models.F("valid_from")))
                | models.Q(superseded=True, valid_until__isnull=False, valid_until=models.F("valid_from"))
            ))),
    ]
