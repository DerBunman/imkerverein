import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("payments", "0005_manual_booking_decision"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name="PaymentMemberCorrection",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("reference", models.CharField(max_length=160, unique=True)),
                ("reason", models.CharField(max_length=300)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+",
                                            to=settings.AUTH_USER_MODEL)),
                ("payment", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                             related_name="member_corrections", to="payments.payment")),
                ("previous_member", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                                     related_name="+", to="members.member")),
                ("target_member", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                                   related_name="+", to="members.member")),
            ],
            options={"constraints": [
                models.CheckConstraint(condition=~models.Q(previous_member=models.F("target_member")),
                                       name="payments_correction_distinct_member"),
            ]},
        ),
    ]
