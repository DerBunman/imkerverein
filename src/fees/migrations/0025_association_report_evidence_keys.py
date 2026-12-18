from django.db import migrations, models
from django.db.models import Q


class Migration(migrations.Migration):
    dependencies = [
        ("fees", "0024_association_report_snapshot_evidence"),
    ]

    operations = [
        migrations.AddField(
            model_name="associationreport",
            name="snapshot_digest_version",
            field=models.PositiveSmallIntegerField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="associationreport",
            name="snapshot_key_id",
            field=models.CharField(blank=True, editable=False, max_length=16, null=True),
        ),
        migrations.AddField(
            model_name="associationreport",
            name="snapshot_evidence_status",
            field=models.CharField(
                choices=[("legacy", "Ungeprüfter Altbestand"), ("verified", "Integritätsnachweis geprüft")],
                default="legacy", max_length=12,
            ),
        ),
        migrations.AddConstraint(
            model_name="associationreport",
            constraint=models.CheckConstraint(
                condition=(
                    Q(snapshot_evidence_status="legacy", snapshot_count__isnull=True,
                      snapshot_digest__isnull=True, snapshot_digest_version__isnull=True,
                      snapshot_key_id__isnull=True)
                    | Q(
                        snapshot_evidence_status="verified",
                        kind__in=["full", "partial"],
                        snapshot_count__isnull=False,
                        snapshot_digest__isnull=False,
                        snapshot_digest_version__isnull=False,
                        snapshot_digest_version=2,
                        snapshot_key_id__isnull=False,
                    )
                ),
                name="fees_report_snapshot_evidence_consistent",
            ),
        ),
    ]
