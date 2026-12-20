from django.db import migrations, models


def guard_submission_digest_reverse(apps, schema_editor):
    alias = schema_editor.connection.alias
    for name in (
        "Campaign", "CampaignProduct", "CampaignProductTier", "Product", "ProductCategory",
        "Unit", "Supplier", "Order", "OrderItem", "OrderAudit", "OrderExportRun",
    ):
        if apps.get_model("orders", name).objects.using(alias).exists():
            raise RuntimeError("Rollback would discard collective order data and submission digests.")


class Migration(migrations.Migration):

    dependencies = [
        ("orders", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="order",
            name="submission_digest",
            field=models.BinaryField(blank=True, max_length=32, null=True),
        ),
        migrations.RunPython(migrations.RunPython.noop, guard_submission_digest_reverse),
        migrations.RemoveConstraint(
            model_name="campaign",
            name="orders_campaign_due_config",
        ),
        migrations.AddConstraint(
            model_name="campaign",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("payment_due_days__isnull", True),
                        ("payment_due_mode", "fixed_date"),
                        ("payment_due_on__isnull", False),
                    ),
                    models.Q(
                        ("payment_due_days__gte", 1),
                        ("payment_due_days__isnull", False),
                        ("payment_due_days__lte", 3650),
                        ("payment_due_mode", "days_after_confirmation"),
                        ("payment_due_on__isnull", True),
                    ),
                    _connector="OR",
                ),
                name="orders_campaign_due_config",
            ),
        ),
        migrations.RemoveConstraint(
            model_name="campaignproduct",
            name="orders_campaign_product_final_price",
        ),
        migrations.AddConstraint(
            model_name="campaignproduct",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("final_total_quantity__isnull", True),
                        ("final_unit_price_cents__isnull", True),
                    ),
                    models.Q(
                        ("final_total_quantity__isnull", False),
                        ("final_unit_price_cents__gte", 1),
                        ("final_unit_price_cents__isnull", False),
                        ("final_unit_price_cents__lte", 1000000000000),
                    ),
                    _connector="OR",
                ),
                name="orders_campaign_product_final_price",
            ),
        ),
        migrations.RemoveConstraint(
            model_name="orderitem",
            name="orders_item_price_pair",
        ),
        migrations.AddConstraint(
            model_name="orderitem",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("line_total_cents__isnull", True),
                        ("unit_price_cents__isnull", True),
                    ),
                    models.Q(
                        ("line_total_cents__gte", 1),
                        ("line_total_cents__isnull", False),
                        ("line_total_cents__lte", 1000000000000),
                        ("unit_price_cents__gte", 1),
                        ("unit_price_cents__isnull", False),
                        ("unit_price_cents__lte", 1000000000000),
                    ),
                    _connector="OR",
                ),
                name="orders_item_price_pair",
            ),
        ),
    ]
