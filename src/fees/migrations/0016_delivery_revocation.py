import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("fees", "0015_required_document"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.AddField(
            model_name="manualnoticedelivery", name="revoked_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="manualnoticedelivery", name="revoked_by",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                                    related_name="+", to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name="manualnoticedelivery", name="revocation_reason",
            field=models.CharField(blank=True, default="", max_length=300),
        ),
        migrations.AlterField(
            model_name="manualnoticedelivery", name="notice",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                                    related_name="manual_deliveries", to="fees.assessmentnotice"),
        ),
        migrations.AlterField(
            model_name="manualnoticedelivery", name="decision",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                                    related_name="manual_deliveries", to="fees.annualchangerequest"),
        ),
        migrations.AddConstraint(
            model_name="manualnoticedelivery",
            constraint=models.UniqueConstraint(fields=["notice"], condition=models.Q(revoked_at__isnull=True),
                                               name="fees_active_notice_delivery"),
        ),
        migrations.AddConstraint(
            model_name="manualnoticedelivery",
            constraint=models.UniqueConstraint(fields=["decision"], condition=models.Q(revoked_at__isnull=True),
                                               name="fees_active_decision_delivery"),
        ),
        migrations.AddConstraint(
            model_name="manualnoticedelivery",
            constraint=models.CheckConstraint(condition=(
                models.Q(revoked_at__isnull=True, revoked_by__isnull=True, revocation_reason="")
                | (models.Q(revoked_at__isnull=False, revoked_by__isnull=False) & ~models.Q(revocation_reason=""))
            ), name="fees_delivery_revocation_consistent"),
        ),
    ]
