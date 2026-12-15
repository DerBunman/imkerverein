from django.db import migrations, models


def classify_known_types(apps, schema_editor):
    types = apps.get_model("members", "MembershipType").objects.using(schema_editor.connection.alias)
    for key, category in (("ORDINARY", "ordinary"), ("PASSIVE", "passive"), ("HONORARY", "honorary")):
        types.filter(key=key, statutory_class="unclassified").update(statutory_class=category)


class Migration(migrations.Migration):
    dependencies = [("members", "0011_member_person_kind")]
    operations = [
        migrations.AddField(model_name="membershiptype", name="statutory_class",
            field=models.CharField(max_length=16, default="unclassified", choices=[
                ("unclassified", "Nicht zugeordnet"), ("ordinary", "Ordentliche Mitgliedschaft"),
                ("passive", "Fördernde Mitgliedschaft"), ("honorary", "Ehrenmitgliedschaft"),
            ])),
        migrations.AddConstraint(model_name="membershiptype", constraint=models.CheckConstraint(
            name="members_type_statutory_class", condition=models.Q(
                statutory_class__in=["unclassified", "ordinary", "passive", "honorary"]))),
        migrations.RunPython(classify_known_types, migrations.RunPython.noop),
    ]
