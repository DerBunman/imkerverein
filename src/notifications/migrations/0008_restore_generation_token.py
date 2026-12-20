import uuid

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("notifications", "0007_restore_generation"),
    ]

    operations = [
        migrations.AddField(
            model_name="restorequarantine",
            name="generation_token",
            field=models.UUIDField(default=uuid.uuid4, editable=False),
        ),
    ]
