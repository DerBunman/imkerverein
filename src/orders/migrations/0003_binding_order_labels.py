from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("orders", "0002_submission_digest_constraints"),
    ]

    operations = [
        migrations.AlterField(
            model_name="campaign",
            name="price_mode",
            field=models.CharField(
                choices=[
                    ("fixed", "Fixpreis (sofort verbindlich)"),
                    ("variable", "Variables Preismodell (verbindlich, Preis nach Bestellschluss)"),
                ],
                default="fixed", max_length=12,
            ),
        ),
        migrations.AlterField(
            model_name="order",
            name="status",
            field=models.CharField(
                choices=[
                    ("reserved", "Verbindlich bestellt (Preis ausstehend)"),
                    ("confirmed", "Bestätigt"),
                    ("fulfilled", "Abgeholt"),
                    ("cancelled", "Storniert"),
                ],
                default="reserved", max_length=12,
            ),
        ),
    ]
