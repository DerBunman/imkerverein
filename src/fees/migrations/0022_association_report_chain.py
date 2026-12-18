import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("fees", "0021_annualchangerequest_submission_id_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="associationreport",
            name="kind",
            field=models.CharField(
                choices=[("unknown", "Unbekannt"), ("full", "Vollmeldung"), ("partial", "Teilmeldung")],
                default="unknown",
                max_length=8,
            ),
        ),
        migrations.AddField(
            model_name="associationreport",
            name="predecessor",
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                related_name="successors", to="fees.associationreport",
            ),
        ),
        migrations.AddConstraint(
            model_name="associationreport",
            constraint=models.CheckConstraint(
                condition=models.Q(kind__in=["unknown", "full", "partial"]),
                name="fees_report_kind_valid",
            ),
        ),
        migrations.AddConstraint(
            model_name="associationreport",
            constraint=models.CheckConstraint(
                condition=~models.Q(kind="partial") | models.Q(predecessor__isnull=False),
                name="fees_report_partial_has_base",
            ),
        ),
        migrations.AddConstraint(
            model_name="associationreport",
            constraint=models.UniqueConstraint(
                fields=("predecessor",), condition=models.Q(predecessor__isnull=False),
                name="fees_report_single_successor",
            ),
        ),
        migrations.AddConstraint(
            model_name="associationreport",
            constraint=models.UniqueConstraint(
                fields=("campaign", "recipient"),
                condition=models.Q(kind="full", predecessor__isnull=True),
                name="fees_report_single_full_root",
            ),
        ),
    ]
