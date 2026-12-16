from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("payments", "0003_receipt_details")]
    operations = [
        migrations.AddField(
            model_name="refund", name="occurred_on", field=models.DateField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="refund", name="external_reference",
            field=models.CharField(blank=True, default="", max_length=160),
        ),
        migrations.AddConstraint(
            model_name="refund",
            constraint=models.UniqueConstraint(fields=("payment", "external_reference"),
                                               condition=~models.Q(external_reference=""),
                                               name="payments_refund_external_ref"),
        ),
    ]
