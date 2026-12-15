from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("website", "0008_page_archive_actions")]
    operations = [
        migrations.AddField(
            model_name="revision", name="news_validation",
            field=models.CharField(max_length=67, blank=True, default="", editable=False),
        ),
    ]
