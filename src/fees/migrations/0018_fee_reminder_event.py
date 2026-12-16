import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("fees", "0017_fee_payment_policy"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name="FeeReminderEvent",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("phase", models.CharField(choices=[("before", "Vor Fälligkeit"), ("after", "Nach Fälligkeit")],
                                           max_length=8)),
                ("mail_event", models.UUIDField(blank=True, null=True)),
                ("mail_state", models.CharField(blank=True, default="", max_length=16)),
                ("mail_state_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("manual_at", models.DateTimeField(blank=True, null=True)),
                ("manual_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                                                related_name="+", to=settings.AUTH_USER_MODEL)),
                ("manual_reason", models.CharField(blank=True, default="", max_length=300)),
                ("receivable", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                                related_name="fee_reminders", to="payments.receivable")),
            ],
            options={"constraints": [
                models.UniqueConstraint(fields=["receivable", "phase"], name="fees_reminder_phase_unique"),
                models.CheckConstraint(condition=models.Q(phase__in=["before", "after"]),
                                       name="fees_reminder_phase_known"),
                models.CheckConstraint(condition=(
                    models.Q(manual_at__isnull=True, manual_by__isnull=True, manual_reason="")
                    | (models.Q(manual_at__isnull=False, manual_by__isnull=False) & ~models.Q(manual_reason=""))
                ), name="fees_reminder_manual_consistent"),
            ]},
        ),
    ]
