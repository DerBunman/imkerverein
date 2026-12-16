from django.db import migrations, models


def seed_reporting_defaults(apps, schema_editor):
    kinds = apps.get_model("members", "MembershipType").objects.using(schema_editor.connection.alias)
    for key, required in (("ORDINARY", True), ("PASSIVE", False), ("HONORARY", True)):
        kinds.filter(key=key, colony_reporting_default__isnull=True).update(colony_reporting_default=required)


class Migration(migrations.Migration):
    dependencies = [("members", "0024_colony_reporting")]
    operations = [
        migrations.AddField(
            model_name="membershiptype", name="colony_reporting_default",
            field=models.BooleanField(blank=True, null=True),
        ),
        migrations.RunPython(seed_reporting_defaults, migrations.RunPython.noop),
        migrations.AddField(
            model_name="colonyreportingyear", name="notify_on_creation",
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name="colonyreportingyear", name="reminder_days",
            field=models.PositiveSmallIntegerField(default=7),
        ),
        migrations.AddConstraint(
            model_name="colonyreportingyear",
            constraint=models.CheckConstraint(name="members_colony_reminder_days",
                                              condition=models.Q(reminder_days__lte=30)),
        ),
    ]
