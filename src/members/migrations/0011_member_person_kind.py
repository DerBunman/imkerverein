from django.db import migrations, models

CHOICES = [
    ("unknown", "Ungeklärt"),
    ("adult", "Natürliche Person, volljährig"),
    ("minor", "Natürliche Person, minderjährig bei Aufnahme"),
    ("legal", "Juristische Person"),
]


class Migration(migrations.Migration):
    dependencies = [("members", "0010_member_lifecycle")]
    operations = [
        migrations.AddField(model_name="member", name="person_kind",
                            field=models.CharField(choices=CHOICES, default="unknown", max_length=12)),
        migrations.AddField(model_name="member", name="organization_name",
                            field=models.CharField(blank=True, default="", max_length=200)),
        migrations.AddField(model_name="membershipapplication", name="person_kind",
                            field=models.CharField(choices=CHOICES, default="unknown", max_length=12)),
        migrations.AddField(model_name="membershipapplication", name="organization_name",
                            field=models.CharField(blank=True, default="", max_length=200)),
        migrations.AddField(model_name="applicationdecision", name="representation_reference",
                            field=models.CharField(blank=True, default="", max_length=200)),
        migrations.AddConstraint(model_name="member", constraint=models.CheckConstraint(
            name="members_person_kind_valid", condition=models.Q(person_kind__in=["unknown", "adult", "minor", "legal"]))),
        migrations.AddConstraint(model_name="member", constraint=models.CheckConstraint(
            name="members_organization_pair", condition=(
                (models.Q(person_kind="legal") & ~models.Q(organization_name=""))
                | (~models.Q(person_kind="legal") & models.Q(organization_name=""))
            ))),
        migrations.AddConstraint(model_name="membershipapplication", constraint=models.CheckConstraint(
            name="members_app_person_kind_valid", condition=models.Q(person_kind__in=["unknown", "adult", "minor", "legal"]))),
        migrations.AddConstraint(model_name="membershipapplication", constraint=models.CheckConstraint(
            name="members_app_organization_pair", condition=(
                (models.Q(person_kind="legal") & ~models.Q(organization_name=""))
                | (~models.Q(person_kind="legal") & models.Q(organization_name=""))
            ))),
    ]
