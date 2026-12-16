import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("members", "0025_colony_policy_and_reminders"),
        ("notifications", "0002_outbox"),
    ]
    operations = [
        migrations.CreateModel(
            name="ColonyReminderEvent",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("phase", models.CharField(choices=[("initial", "Anlage"), ("deadline", "Frist")], max_length=8)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("member", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                             related_name="+", to="members.member")),
                ("reporting_year", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                                     related_name="+", to="members.colonyreportingyear")),
                ("mail_event", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                                                 related_name="+", to="notifications.outboxmessage")),
            ],
            options={"constraints": [
                models.UniqueConstraint(fields=["member", "reporting_year", "phase"],
                                        name="members_colony_reminder_once"),
            ]},
        ),
    ]
