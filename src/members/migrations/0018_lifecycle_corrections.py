from django.db import migrations, models


KINDS = [
    ("resign", "Austritt"), ("exclude", "Ausschluss"), ("death", "Tod"),
    ("dissolve", "Auflösung juristischer Person"), ("type_change", "Typwechsel"),
    ("rejoin", "Wiederaufnahme"), ("archive", "Archivierung"), ("appeal", "Berufung"),
    ("death_correct", "Todesfall korrigiert"), ("resign_correct", "Kündigungseintrag korrigiert"),
    ("event_correct", "Mitgliedschaftsvorgang korrigiert"),
]
CORRECTIONS = ["death_correct", "resign_correct", "event_correct"]
RELATED = ["appeal", *CORRECTIONS]


class Migration(migrations.Migration):
    dependencies = [("members", "0017_resignation_correction")]
    operations = [
        migrations.RemoveConstraint(model_name="memberlifecycleevent", name="members_lifecycle_kind_valid"),
        migrations.RemoveConstraint(model_name="memberlifecycleevent", name="members_lifecycle_appeal_pair"),
        migrations.RemoveConstraint(model_name="memberlifecycleevent", name="members_death_correction_once"),
        migrations.RemoveConstraint(model_name="memberlifecycleevent", name="members_resign_correction_once"),
        migrations.AlterField(model_name="memberlifecycleevent", name="kind",
                              field=models.CharField(max_length=16, choices=KINDS)),
        migrations.AddConstraint(model_name="memberlifecycleevent", constraint=models.CheckConstraint(
            name="members_lifecycle_kind_valid", condition=models.Q(kind__in=[key for key, _ in KINDS]))),
        migrations.AddConstraint(model_name="memberlifecycleevent", constraint=models.CheckConstraint(
            name="members_lifecycle_appeal_pair", condition=(
                models.Q(kind__in=RELATED, related_event__isnull=False)
                | (~models.Q(kind__in=RELATED) & models.Q(related_event__isnull=True))
            ))),
        migrations.AddConstraint(model_name="memberlifecycleevent", constraint=models.UniqueConstraint(
            fields=["related_event"], condition=models.Q(kind__in=CORRECTIONS), name="members_event_correction_once",
        )),
    ]
