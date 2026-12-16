import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("members", "0023_profile_request_withdrawal"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name="ColonyReportingYear",
            fields=[
                ("year", models.PositiveSmallIntegerField(primary_key=True, serialize=False)),
                ("reference_date", models.DateField()),
                ("opens_on", models.DateField()),
                ("closes_on", models.DateField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("recorded_by", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                                 related_name="+", to=settings.AUTH_USER_MODEL)),
            ],
            options={"constraints": [
                models.CheckConstraint(name="members_colony_year_dates", condition=(
                    models.Q(year__gte=1900, year__lte=9999)
                    & models.Q(reference_date__year=models.F("year"))
                    & models.Q(opens_on__gte=models.F("reference_date"), closes_on__gte=models.F("opens_on"))
                )),
            ]},
        ),
        migrations.CreateModel(
            name="ColonyCount",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("member", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                             related_name="colony_counts", to="members.member")),
                ("reporting_year", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                                     related_name="reports", to="members.colonyreportingyear")),
            ],
            options={"constraints": [
                models.UniqueConstraint(fields=["member", "reporting_year"], name="members_colony_one_year"),
            ]},
        ),
        migrations.CreateModel(
            name="ColonyCountRevision",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("number", models.PositiveIntegerField()),
                ("count", models.PositiveIntegerField()),
                ("reference_date", models.DateField()),
                ("reported_at", models.DateTimeField(auto_now_add=True)),
                ("reason", models.CharField(blank=True, max_length=300)),
                ("author", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                             related_name="+", to=settings.AUTH_USER_MODEL)),
                ("report", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                             related_name="revisions", to="members.colonycount")),
            ],
            options={"constraints": [
                models.UniqueConstraint(fields=["report", "number"], name="members_colony_revision_unique"),
                models.CheckConstraint(name="members_colony_revision_number", condition=models.Q(number__gte=1)),
                models.CheckConstraint(name="members_colony_revision_reason", condition=(
                    models.Q(number=1) | ~models.Q(reason="")
                )),
            ]},
        ),
        migrations.AddField(
            model_name="colonycount",
            name="current_revision",
            field=models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                                       related_name="+", to="members.colonycountrevision"),
        ),
    ]
