from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accounts", "0006_role_administration")]

    operations = [
        migrations.AddField(
            model_name="role",
            name="archived_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddConstraint(
            model_name="role",
            constraint=models.CheckConstraint(
                condition=models.Q(archived_at__isnull=True) | models.Q(is_active=False),
                name="accounts_archived_role_inactive",
            ),
        ),
    ]
