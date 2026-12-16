from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("payments", "0002_manual_donations")]

    operations = [
        migrations.AddField(
            model_name="payment",
            name="received_on",
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="payment",
            name="external_reference",
            field=models.CharField(blank=True, default="", max_length=160),
        ),
        migrations.AddField(
            model_name="payment",
            name="donor_name",
            field=models.CharField(blank=True, default="", max_length=180),
        ),
        migrations.AddConstraint(
            model_name="payment",
            constraint=models.CheckConstraint(
                condition=models.Q(member__isnull=True) | models.Q(donor_name=""),
                name="payments_donor_without_member",
            ),
        ),
    ]
