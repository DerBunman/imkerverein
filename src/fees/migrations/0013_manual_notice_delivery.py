import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("fees", "0012_notice_delivery_history"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name="ManualNoticeDelivery",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("method", models.CharField(choices=[("post", "Brief"), ("personal", "Persönliche Übergabe")],
                                            max_length=12)),
                ("occurred_on", models.DateField()),
                ("reason", models.CharField(max_length=300)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+",
                                            to=settings.AUTH_USER_MODEL)),
                ("notice", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                                               related_name="manual_delivery", to="fees.assessmentnotice")),
                ("decision", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                                                 related_name="manual_delivery", to="fees.annualchangerequest")),
            ],
            options={"constraints": [
                models.CheckConstraint(condition=(models.Q(notice__isnull=False, decision__isnull=True)
                                                  | models.Q(notice__isnull=True, decision__isnull=False)),
                                       name="fees_manual_delivery_one_target"),
                models.CheckConstraint(condition=models.Q(method__in=["post", "personal"]) & ~models.Q(reason=""),
                                       name="fees_manual_delivery_evidence"),
            ]},
        ),
    ]
