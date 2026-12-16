import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("members", "0020_invitation_mail_event"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name="ProfileChangeRequest",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("field", models.CharField(choices=[
                    ("salutation", "Anrede"), ("given_names", "Vorname"),
                    ("family_name", "Nachname"), ("birth_date", "Geburtsdatum"),
                ], max_length=16)),
                ("old_value", models.CharField(blank=True, max_length=150)),
                ("new_value", models.CharField(blank=True, max_length=150)),
                ("reason", models.CharField(max_length=300)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("outcome", models.CharField(choices=[
                    ("pending", "Offen"), ("approved", "Genehmigt"), ("rejected", "Abgelehnt"),
                ], default="pending", max_length=8)),
                ("decided_at", models.DateTimeField(blank=True, null=True)),
                ("decision_reason", models.CharField(blank=True, max_length=300)),
                ("member", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                             related_name="profile_requests", to="members.member")),
                ("requester", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                                related_name="+", to=settings.AUTH_USER_MODEL)),
                ("decided_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                                                 related_name="+", to=settings.AUTH_USER_MODEL)),
            ],
            options={"constraints": [
                models.UniqueConstraint(fields=["member", "field"], condition=models.Q(outcome="pending"),
                                        name="members_profile_pending_field"),
                models.CheckConstraint(name="members_profile_decision_pair", condition=(
                    models.Q(outcome="pending", decided_by__isnull=True, decided_at__isnull=True, decision_reason="")
                    | (models.Q(outcome__in=["approved", "rejected"], decided_by__isnull=False,
                                decided_at__isnull=False) & ~models.Q(decision_reason=""))
                )),
            ]},
        ),
    ]
