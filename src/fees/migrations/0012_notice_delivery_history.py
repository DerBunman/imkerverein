from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("fees", "0011_annual_change_request")]
    operations = [
        migrations.AddField(
            model_name="annualchangerequest", name="mail_event", field=models.UUIDField(blank=True, null=True),
        ),
        *[
            operation
            for name in ("assessmentnotice", "annualchangerequest")
            for operation in (
                migrations.AddField(
                    model_name=name, name="mail_state",
                    field=models.CharField(blank=True, default="", max_length=16),
                ),
                migrations.AddField(
                    model_name=name, name="mail_state_at", field=models.DateTimeField(blank=True, null=True),
                ),
            )
        ],
    ]
