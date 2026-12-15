from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("members", "0008_member_invitation")]
    operations = [
        migrations.AddField(model_name="applicationdecision", name="decision_date",
                            field=models.DateField(blank=True, null=True)),
        migrations.AddField(model_name="applicationdecision", name="resolution_reference",
                            field=models.CharField(blank=True, default="", max_length=200)),
    ]
