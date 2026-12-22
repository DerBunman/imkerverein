from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("notifications", "0009_inapp_notification")]

    operations = [
        migrations.AlterField(
            model_name="notificationpreference",
            name="events_enabled",
            field=models.BooleanField(default=True),
        ),
        migrations.AlterField(
            model_name="notificationpreference",
            name="news_enabled",
            field=models.BooleanField(default=True),
        ),
    ]
