import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("payments", "0001_initial")]

    operations = [
        migrations.AlterField(
            model_name="payment",
            name="member",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                                    related_name="payments", to="members.member"),
        ),
        migrations.AddField(
            model_name="payment",
            name="donation_cents",
            field=models.PositiveBigIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="refund",
            name="donation_cents",
            field=models.PositiveBigIntegerField(default=0),
        ),
        migrations.AddConstraint(
            model_name="payment",
            constraint=models.CheckConstraint(condition=models.Q(donation_cents__lte=models.F("amount_cents")),
                                              name="payments_donation_within_receipt"),
        ),
        migrations.AddConstraint(
            model_name="payment",
            constraint=models.CheckConstraint(
                condition=models.Q(member__isnull=False) | models.Q(donation_cents=models.F("amount_cents"), method__in=["bank", "cash"]),
                name="payments_nonmember_donation_only",
            ),
        ),
        migrations.AddConstraint(
            model_name="payment",
            constraint=models.CheckConstraint(
                condition=~models.Q(method="capture") | models.Q(donation_cents=0),
                name="payments_capture_no_donation",
            ),
        ),
        migrations.AddConstraint(
            model_name="refund",
            constraint=models.CheckConstraint(condition=models.Q(donation_cents__lte=models.F("amount_cents")),
                                              name="payments_refund_donation_limit"),
        ),
    ]
