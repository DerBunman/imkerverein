import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("payments", "0004_refund_evidence")]
    operations = [
        migrations.CreateModel(
            name="ManualBookingDecision",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("keep_credit", models.BooleanField(default=False)),
                ("duplicate_reason", models.CharField(blank=True, default="", max_length=300)),
                ("candidate_ids", models.JSONField(default=list)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("payment", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT,
                                                related_name="manual_decision", to="payments.payment")),
            ],
        ),
    ]
