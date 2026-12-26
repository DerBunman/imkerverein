from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("equipment", "0006_b06_transfer_due_binding"),
    ]

    operations = [
        migrations.AddField(
            model_name="equipmentasset",
            name="public_location",
            field=models.CharField(blank=True, default="", max_length=200),
        ),
    ]
