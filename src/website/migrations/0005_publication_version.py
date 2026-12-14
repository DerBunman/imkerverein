from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("website", "0004_optional_media_alt")]
    operations = [
        migrations.AddField(
            model_name="document", name="publication_version",
            field=models.PositiveBigIntegerField(default=0),
        ),
    ]
