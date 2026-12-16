from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("members", "0022_profile_change_request"),
    ]
    operations = [
        migrations.RemoveConstraint(
            model_name="profilechangerequest",
            name="members_profile_decision_pair",
        ),
        migrations.AlterField(
            model_name="profilechangerequest",
            name="outcome",
            field=models.CharField(choices=[
                ("pending", "Offen"), ("approved", "Genehmigt"), ("rejected", "Abgelehnt"),
                ("withdrawn", "Zurückgezogen"),
            ], default="pending", max_length=9),
        ),
        migrations.AddConstraint(
            model_name="profilechangerequest",
            constraint=models.CheckConstraint(name="members_profile_decision_pair", condition=(
                models.Q(outcome="pending", decided_by__isnull=True, decided_at__isnull=True, decision_reason="")
                | (models.Q(outcome__in=["approved", "rejected", "withdrawn"], decided_by__isnull=False,
                            decided_at__isnull=False) & ~models.Q(decision_reason=""))
            )),
        ),
    ]
