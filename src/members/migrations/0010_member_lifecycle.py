import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("members", "0009_application_resolution")]
    operations = [
        migrations.RemoveConstraint(model_name="membershipstatusperiod", name="members_status_valid"),
        migrations.AlterField(
            model_name="membershipstatusperiod", name="status",
            field=models.CharField(max_length=16, choices=[
                ("pending", "Offen"), ("active", "Aktiv"), ("suspended", "Gesperrt"),
                ("ended", "Ausgetreten"), ("deceased", "Verstorben"),
                ("excluded", "Ausgeschlossen"), ("dissolved", "Aufgelöst"),
            ]),
        ),
        migrations.AddConstraint(
            model_name="membershipstatusperiod",
            constraint=models.CheckConstraint(name="members_status_valid", condition=models.Q(
                status__in=["pending", "active", "suspended", "ended", "deceased", "excluded", "dissolved"])),
        ),
        migrations.CreateModel(
            name="MemberLifecycleEvent",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("kind", models.CharField(max_length=16, choices=[
                    ("resign", "Austritt"), ("exclude", "Ausschluss"), ("death", "Tod"),
                    ("dissolve", "Auflösung juristischer Person"), ("type_change", "Typwechsel"),
                    ("rejoin", "Wiederaufnahme"), ("archive", "Archivierung"), ("appeal", "Berufung"),
                ])),
                ("effective_date", models.DateField()),
                ("notice_date", models.DateField(blank=True, null=True)),
                ("reference", models.CharField(max_length=200)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("processed_at", models.DateTimeField(blank=True, null=True)),
                ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                            related_name="+", to=settings.AUTH_USER_MODEL)),
                ("member", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                             related_name="lifecycle_events", to="members.member")),
                ("related_event", models.ForeignKey(blank=True, null=True,
                    on_delete=django.db.models.deletion.PROTECT, related_name="related_events",
                    to="members.memberlifecycleevent")),
            ],
            options={
                "indexes": [models.Index(fields=["processed_at", "effective_date"], name="members_lifecycle_due")],
                "constraints": [
                    models.CheckConstraint(name="members_lifecycle_kind_valid", condition=models.Q(
                        kind__in=["resign", "exclude", "death", "dissolve", "type_change", "rejoin", "archive", "appeal"])),
                    models.CheckConstraint(name="members_lifecycle_reference_required", condition=~models.Q(reference="")),
                    models.CheckConstraint(name="members_lifecycle_notice_pair", condition=(
                        models.Q(kind="resign", notice_date__isnull=False)
                        | (~models.Q(kind="resign") & models.Q(notice_date__isnull=True)))),
                    models.CheckConstraint(name="members_lifecycle_appeal_pair", condition=(
                        models.Q(kind="appeal", related_event__isnull=False)
                        | (~models.Q(kind="appeal") & models.Q(related_event__isnull=True)))),
                ],
            },
        ),
    ]
