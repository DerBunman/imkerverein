import django.db.models.deletion
from django.conf import settings
from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import DateRangeField, RangeOperators
from django.db import migrations, models
from django.db.models.functions import Lower


def seed_offices(apps, schema_editor):
    offices = apps.get_model("members", "ClubOffice").objects.using(schema_editor.connection.alias)
    for key, name, kind in (
        ("CHAIR", "1. Vorsitzender", "board"),
        ("DEPUTY_CHAIR", "2. Vorsitzender", "board"),
        ("TREASURER", "Kassierer", "board"),
        ("SECRETARY", "Schriftführer", "board"),
        ("AUDITOR_1", "Rechnungsprüfer 1", "auditor"),
        ("AUDITOR_2", "Rechnungsprüfer 2", "auditor"),
    ):
        offices.get_or_create(key=key, defaults={"name": name, "kind": kind})


class Migration(migrations.Migration):
    dependencies = [
        ("members", "0020_invitation_mail_event"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name="ClubOffice",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("key", models.CharField(editable=False, max_length=40, unique=True)),
                ("name", models.CharField(max_length=120, unique=True)),
                ("kind", models.CharField(max_length=12, choices=[
                    ("board", "Vorstandsamt"), ("auditor", "Rechnungsprüfung"), ("function", "Vereinsfunktion"),
                ])),
                ("multiple_holders", models.BooleanField(default=False)),
            ],
            options={"constraints": [
                models.UniqueConstraint(Lower("name"), name="members_office_name_ci"),
                models.CheckConstraint(name="members_office_kind", condition=models.Q(
                    kind__in=["board", "auditor", "function"],
                )),
                models.CheckConstraint(name="members_office_single_statutory", condition=(
                    models.Q(kind="function") | models.Q(multiple_holders=False)
                )),
                models.CheckConstraint(name="members_office_nonblank",
                                       condition=~models.Q(name="") & ~models.Q(key="")),
            ]},
        ),
        migrations.CreateModel(
            name="OfficeAssignment",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("valid_from", models.DateField()),
                ("valid_until", models.DateField(blank=True, null=True)),
                ("resolution_reference", models.CharField(max_length=200)),
                ("end_reference", models.CharField(blank=True, max_length=200)),
                ("voided_at", models.DateTimeField(blank=True, null=True)),
                ("void_reference", models.CharField(blank=True, max_length=200)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("member", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                             related_name="office_assignments", to="members.member")),
                ("office", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                             related_name="assignments", to="members.cluboffice")),
                ("recorded_by", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                                  related_name="+", to=settings.AUTH_USER_MODEL)),
            ],
            options={"constraints": [
                models.CheckConstraint(name="members_office_assignment_interval", condition=(
                    models.Q(valid_until__isnull=True, end_reference="")
                    | (models.Q(valid_until__isnull=False, valid_until__gt=models.F("valid_from"))
                   & ~models.Q(end_reference=""))
                )),
                models.CheckConstraint(name="members_office_assignment_reference",
                                       condition=~models.Q(resolution_reference="")),
                models.CheckConstraint(name="members_office_assignment_void", condition=(
                    models.Q(voided_at__isnull=True, void_reference="")
                    | (models.Q(voided_at__isnull=False) & ~models.Q(void_reference=""))
                )),
                ExclusionConstraint(name="members_office_member_no_overlap", expressions=[
                    ("office", RangeOperators.EQUAL), ("member", RangeOperators.EQUAL),
                    (models.Func("valid_from", "valid_until", models.Value("[)"),
                                 function="DATERANGE", output_field=DateRangeField()), RangeOperators.OVERLAPS),
                ], condition=models.Q(voided_at__isnull=True)),
            ]},
        ),
        migrations.RunPython(seed_offices, migrations.RunPython.noop),
    ]
