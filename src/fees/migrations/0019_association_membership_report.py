import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("fees", "0018_fee_reminder_event"),
        ("members", "0031_honorary_types"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="AssociationReport",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("reporting_date", models.DateField()),
                ("occurred_on", models.DateField()),
                ("recipient", models.CharField(max_length=180)),
                ("reference", models.CharField(max_length=160)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("campaign", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="members.colonyreportingyear")),
            ],
            options={"constraints": [models.UniqueConstraint(fields=("campaign", "recipient", "reference"),
                                                               name="fees_member_report_reference")]},
        ),
        migrations.CreateModel(
            name="AssociationReportRow",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("snapshot", models.JSONField()),
                ("member", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to="members.member")),
                ("report", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="rows", to="fees.associationreport")),
            ],
            options={"constraints": [models.UniqueConstraint(fields=("report", "member"),
                                                               name="fees_member_report_row_unique")]},
        ),
    ]
