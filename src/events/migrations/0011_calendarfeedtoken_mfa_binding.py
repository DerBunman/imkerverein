from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("events", "0010_calendarfeedaudit_operation_id")]

    operations = [
        migrations.AddField(
            model_name="calendarfeedtoken",
            name="mfa_epoch",
            field=models.PositiveBigIntegerField(editable=False, null=True),
        ),
        migrations.AddField(
            model_name="calendarfeedtoken",
            name="mfa_device_id_at_issue",
            field=models.PositiveBigIntegerField(editable=False, null=True),
        ),
    ]
