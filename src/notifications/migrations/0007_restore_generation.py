from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("notifications", "0006_remove_circulars_preference"),
    ]

    operations = [
        migrations.AddField(
            model_name="restorequarantine",
            name="generation",
            field=models.PositiveIntegerField(default=0),
        ),
    ]
