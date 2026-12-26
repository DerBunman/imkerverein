import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def guard_shortfall_reverse(apps, schema_editor):
    alias = schema_editor.connection.alias
    if apps.get_model("orders", "OrderShortfallCredit").objects.using(alias).exists() or (
        apps.get_model("orders", "Order").objects.using(alias).exists()
    ):
        raise RuntimeError("Rollback would discard collective order data and shortfall credits.")


class Migration(migrations.Migration):

    dependencies = [
        ("orders", "0004_order_binding_policy"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="OrderShortfallCredit",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("submission_id", models.UUIDField(unique=True)),
                ("reason", models.CharField(max_length=300)),
                ("positions", models.JSONField(default=list)),
                ("total_cents", models.PositiveBigIntegerField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "actor",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT, related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "adjustment",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="order_shortfall_credit", to="payments.receivableadjustment",
                    ),
                ),
                (
                    "order",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="shortfall_credits", to="orders.order",
                    ),
                ),
                (
                    "payment_receivable",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="order_shortfall_credits", to="payments.receivable",
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(("reason", ""), _negated=True),
                        name="orders_shortfall_reason_nonempty",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("total_cents__gte", 1), ("total_cents__lte", 1000000000000)),
                        name="orders_shortfall_total",
                    ),
                ],
                "indexes": [
                    models.Index(fields=["order", "created_at"], name="orders_shortfall_order_created"),
                ],
            },
        ),
        migrations.RunPython(migrations.RunPython.noop, guard_shortfall_reverse),
    ]
