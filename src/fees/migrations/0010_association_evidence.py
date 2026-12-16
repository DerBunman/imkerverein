import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("fees", "0009_assessment_notice"), migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [
        migrations.CreateModel(
            name="AssociationEvidence",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("kind", models.CharField(choices=[("report", "Meldung"), ("remittance", "Abführung")], max_length=12)),
                ("recipient", models.CharField(max_length=180)),
                ("reference", models.CharField(max_length=160)),
                ("occurred_on", models.DateField()),
                ("amount_cents", models.PositiveBigIntegerField(blank=True, null=True)),
                ("snapshot", models.JSONField(default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("campaign", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="members.colonyreportingyear")),
            ],
            options={"constraints": [
                models.UniqueConstraint(fields=("campaign", "kind", "recipient", "reference"),
                                        name="fees_association_evidence_unique"),
                models.CheckConstraint(condition=(
                    models.Q(kind="report", amount_cents__isnull=True)
                    | models.Q(kind="remittance", amount_cents__gt=0, amount_cents__isnull=False)
                ), name="fees_association_evidence_amount"),
            ]},
        ),
    ]
