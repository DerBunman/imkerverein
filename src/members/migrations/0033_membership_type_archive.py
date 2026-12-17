from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("members", "0032_annual_reporting_window")]
    operations = [
        migrations.AddField(
            model_name="membershiptype", name="archived_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddConstraint(
            model_name="membershiptype",
            constraint=models.CheckConstraint(
                name="members_archived_type_inactive",
                condition=models.Q(archived_at__isnull=True) | models.Q(is_active=False),
            ),
        ),
    ]
