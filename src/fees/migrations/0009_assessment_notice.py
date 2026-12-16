import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("fees", "0008_annual_corrections")]
    operations = [
        migrations.CreateModel(
            name="AssessmentNotice",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("revision", models.PositiveBigIntegerField(default=0)),
                ("mail_event", models.UUIDField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("assessment", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                                 related_name="notices", to="fees.annualassessment")),
            ],
            options={"constraints": [
                models.UniqueConstraint(fields=("assessment", "revision"), name="fees_notice_revision_unique"),
            ]},
        ),
    ]
