import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("fees", "0006_honorary_tariff_proposal"),
        ("members", "0032_annual_reporting_window"),
        ("payments", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name="AnnualSelection",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("number", models.PositiveIntegerField()),
                ("items", models.JSONField(default=list)),
                ("reason", models.CharField(blank=True, max_length=300)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("member", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="annual_selections", to="members.member")),
                ("campaign", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="members.colonyreportingyear")),
                ("schedule", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="fees.feeschedule")),
                ("type_version", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="members.membershiptypeversion")),
                ("colony_revision", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to="members.colonycountrevision")),
            ],
            options={"constraints": [
                models.UniqueConstraint(fields=("member", "campaign", "number"), name="fees_selection_revision_unique"),
                models.CheckConstraint(condition=models.Q(number__gte=1), name="fees_selection_revision_positive"),
            ]},
        ),
        migrations.CreateModel(
            name="AnnualAssessment",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("lines", models.JSONField(default=list)),
                ("amount_cents", models.PositiveBigIntegerField()),
                ("due_on", models.DateField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("member", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="annual_assessments", to="members.member")),
                ("campaign", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="members.colonyreportingyear")),
                ("schedule", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="fees.feeschedule")),
                ("type_version", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="members.membershiptypeversion")),
                ("colony_revision", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to="members.colonycountrevision")),
                ("selection", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to="fees.annualselection")),
                ("receivable", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to="payments.receivable")),
            ],
            options={"constraints": [
                models.UniqueConstraint(fields=("member", "campaign"), name="fees_assessment_one_year"),
                models.CheckConstraint(condition=(
                    models.Q(amount_cents=0, receivable__isnull=True)
                    | models.Q(amount_cents__gt=0, receivable__isnull=False)
                ), name="fees_assessment_receivable_positive"),
            ]},
        ),
    ]
