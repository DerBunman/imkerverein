import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("fees", "0022_association_report_chain"),
    ]

    operations = [
        migrations.AddField(
            model_name="associationreport",
            name="original_reviewed",
            field=models.BooleanField(default=False),
        ),
        migrations.AddConstraint(
            model_name="associationreport",
            constraint=models.CheckConstraint(
                condition=models.Q(original_reviewed=False) | models.Q(kind="full"),
                name="fees_report_review_is_full",
            ),
        ),
        migrations.CreateModel(
            name="AssociationReportCoverage",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("anchor", models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT, related_name="legacy_coverage",
                    to="fees.associationreport",
                )),
                ("legacy_report", models.ForeignKey(
                    db_index=False, on_delete=django.db.models.deletion.PROTECT,
                    related_name="+", to="fees.associationreport",
                )),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(fields=("legacy_report",), name="fees_report_legacy_covered_once"),
                    models.CheckConstraint(
                        condition=~models.Q(anchor=models.F("legacy_report")), name="fees_report_coverage_not_self",
                    ),
                ],
            },
        ),
    ]
