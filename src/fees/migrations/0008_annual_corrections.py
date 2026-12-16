import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("fees", "0007_annual_assessments"),
        ("accounts", "0023_fee_adjust_permission"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name="AnnualCorrection",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("lines", models.JSONField(default=list)),
                ("previous_cents", models.PositiveBigIntegerField()),
                ("amount_cents", models.PositiveBigIntegerField()),
                ("delta_cents", models.BigIntegerField()),
                ("reason", models.CharField(max_length=300)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("assessment", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="corrections", to="fees.annualassessment")),
                ("colony_revision", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="members.colonycountrevision")),
                ("selection", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to="fees.annualselection")),
                ("receivable", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to="payments.receivable")),
                ("adjustment", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to="payments.receivableadjustment")),
            ],
            options={"constraints": [
                models.UniqueConstraint(fields=("assessment", "colony_revision"), name="fees_correction_revision_unique"),
                models.CheckConstraint(condition=models.Q(amount_cents=models.F("previous_cents") + models.F("delta_cents")),
                                       name="fees_correction_amount_delta"),
                models.CheckConstraint(condition=~models.Q(reason=""), name="fees_correction_reason"),
            ]},
        ),
    ]
