import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("fees", "0010_association_evidence"), migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [
        migrations.CreateModel(
            name="AnnualChangeRequest",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("proposed_count", models.PositiveIntegerField(blank=True, null=True)),
                ("proposed_items", models.JSONField(default=list)),
                ("proposed_cents", models.PositiveBigIntegerField()),
                ("reason", models.CharField(max_length=300)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("status", models.CharField(choices=[("pending", "In Prüfung"), ("approved", "Meldung freigegeben"),
                                                    ("rejected", "Abgelehnt")], default="pending", max_length=12)),
                ("decision_reason", models.CharField(blank=True, max_length=300)),
                ("decided_at", models.DateTimeField(blank=True, null=True)),
                ("assessment", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                                 related_name="change_requests", to="fees.annualassessment")),
                ("base_revision", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                                                    related_name="+", to="members.colonycountrevision")),
                ("base_selection", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                                                     to="fees.annualselection")),
                ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+",
                                            to=settings.AUTH_USER_MODEL)),
                ("decided_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                                                 related_name="+", to=settings.AUTH_USER_MODEL)),
                ("approved_revision", models.ForeignKey(blank=True, null=True,
                                                        on_delete=django.db.models.deletion.PROTECT,
                                                        related_name="+", to="members.colonycountrevision")),
            ],
            options={"constraints": [
                models.UniqueConstraint(fields=("assessment",), condition=models.Q(status="pending"),
                                        name="fees_one_pending_change"),
                models.CheckConstraint(condition=(
                    models.Q(status="pending", decided_by__isnull=True, decided_at__isnull=True,
                             decision_reason="", approved_revision__isnull=True)
                    | (models.Q(status="approved", decided_by__isnull=False, decided_at__isnull=False,
                                approved_revision__isnull=False) & ~models.Q(decision_reason=""))
                    | (models.Q(status="rejected", decided_by__isnull=False, decided_at__isnull=False,
                                approved_revision__isnull=True) & ~models.Q(decision_reason=""))
                ), name="fees_change_decision_consistent"),
            ]},
        ),
    ]
