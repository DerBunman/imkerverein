from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("website", "0003_media_assets")]
    operations = [
        migrations.AlterField(model_name="mediaasset", name="alt", field=models.CharField(blank=True, max_length=240)),
    ]
