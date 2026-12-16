import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("fees", "0016_delivery_revocation"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name="FeePaymentPolicy",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("valid_from", models.DateField(db_index=True)),
                ("recipient", models.CharField(blank=True, max_length=180)),
                ("iban", models.CharField(blank=True, max_length=34)),
                ("before_days", models.PositiveSmallIntegerField(blank=True, null=True)),
                ("after_days", models.PositiveSmallIntegerField(blank=True, null=True)),
                ("reason", models.CharField(max_length=300)),
                ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+",
                                            to=settings.AUTH_USER_MODEL)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={"constraints": [
                models.CheckConstraint(condition=(
                    models.Q(recipient="", iban="") | (~models.Q(recipient="") & ~models.Q(iban=""))
                ), name="fees_payment_policy_bank_pair"),
                models.CheckConstraint(condition=(
                    models.Q(before_days__isnull=True) | models.Q(before_days__gte=1, before_days__lte=30)
                ), name="fees_payment_policy_before_range"),
                models.CheckConstraint(condition=(
                    models.Q(after_days__isnull=True) | models.Q(after_days__gte=1, after_days__lte=90)
                ), name="fees_payment_policy_after_range"),
                models.CheckConstraint(condition=~models.Q(reason=""), name="fees_payment_policy_reason"),
            ]},
        ),
    ]
