from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accounts", "0014_member_applications_permission")]
    operations = [
        migrations.AddField(
            model_name="user", name="completed_login_at",
            field=models.DateTimeField(null=True, blank=True, editable=False),
        ),
    ]
