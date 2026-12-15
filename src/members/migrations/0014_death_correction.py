from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("members", "0013_same_day_lifecycle")]
    operations = [
        migrations.RemoveConstraint(model_name="memberlifecycleevent", name="members_lifecycle_kind_valid"),
        migrations.RemoveConstraint(model_name="memberlifecycleevent", name="members_lifecycle_appeal_pair"),
        migrations.AlterField(
            model_name="memberlifecycleevent", name="kind",
            field=models.CharField(max_length=16, choices=[
                ("resign", "Austritt"), ("exclude", "Ausschluss"), ("death", "Tod"),
                ("dissolve", "Auflösung juristischer Person"), ("type_change", "Typwechsel"),
                ("rejoin", "Wiederaufnahme"), ("archive", "Archivierung"), ("appeal", "Berufung"),
                ("death_correct", "Todesfall korrigiert"),
            ]),
        ),
        migrations.AddConstraint(model_name="memberlifecycleevent", constraint=models.CheckConstraint(
            name="members_lifecycle_kind_valid", condition=models.Q(kind__in=[
                "resign", "exclude", "death", "dissolve", "type_change", "rejoin", "archive", "appeal",
                "death_correct",
            ]))),
        migrations.AddConstraint(model_name="memberlifecycleevent", constraint=models.CheckConstraint(
            name="members_lifecycle_appeal_pair", condition=(
                models.Q(kind__in=["appeal", "death_correct"], related_event__isnull=False)
                | (~models.Q(kind__in=["appeal", "death_correct"]) & models.Q(related_event__isnull=True))
            ))),
        migrations.AddConstraint(model_name="memberlifecycleevent", constraint=models.UniqueConstraint(
            fields=["related_event"], condition=models.Q(kind="death_correct"), name="members_death_correction_once",
        )),
    ]
