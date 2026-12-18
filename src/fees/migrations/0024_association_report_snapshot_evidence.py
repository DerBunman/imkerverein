from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("fees", "0023_association_report_coverage"),
    ]

    operations = [
        migrations.AddField(
            model_name="associationreport",
            name="snapshot_count",
            field=models.PositiveIntegerField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="associationreport",
            name="snapshot_digest",
            field=models.CharField(blank=True, editable=False, max_length=64, null=True),
        ),
    ]
