import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accounts", "0015_completed_login")]
    operations = [
        migrations.AddField(
            model_name="rolecontrol", name="member_base_role",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                                    related_name="+", to="accounts.role"),
        ),
        migrations.AddField(
            model_name="roleassignment", name="automatic_member_role",
            field=models.BooleanField(default=False, editable=False),
        ),
    ]
