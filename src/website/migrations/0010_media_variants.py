from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("website", "0009_news_validation")]

    operations = [
        migrations.AddField(
            model_name="mediaasset", name="variants",
            field=models.JSONField(default=dict, blank=True, editable=False),
        ),
        migrations.AddField(
            model_name="mediaasset", name="variant_size",
            field=models.PositiveIntegerField(default=0, editable=False),
        ),
    ]
