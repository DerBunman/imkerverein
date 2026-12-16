from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("members", "0031_honorary_types")]
    operations = [
        migrations.RemoveConstraint(model_name="colonyreportingyear", name="members_colony_year_dates"),
        migrations.AddConstraint(
            model_name="colonyreportingyear",
            constraint=models.CheckConstraint(
                name="members_colony_year_dates",
                condition=models.Q(year__gte=1900, year__lte=9999)
                & models.Q(reference_date__year=models.F("year"))
                & models.Q(closes_on__gte=models.F("opens_on")),
            ),
        ),
    ]
