from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("members", "0005_membership_application")]
    operations = [
        migrations.AlterField(
            model_name="membershipapplication", name="requested_type",
            field=models.ForeignKey("members.membershiptype", on_delete=models.PROTECT,
                                    related_name="applications", null=True, blank=True, editable=False),
        ),
    ]
