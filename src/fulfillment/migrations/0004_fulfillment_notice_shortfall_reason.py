from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("fulfillment", "0003_orderpickuplegacy_ordernotice_close_reason_and_more"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="ordernotice", name="fulfillment_notice_close_reason",
        ),
        migrations.AddConstraint(
            model_name="ordernotice",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("close_reason__in", ("", "manual", "order_cancelled", "pickup_completed",
                                          "shortfall")),
                ),
                name="fulfillment_notice_close_reason",
            ),
        ),
    ]
