import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("members", "0006_application_type_optional"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name="MemberChange",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("action", models.CharField(max_length=32)),
                ("details", models.JSONField(default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("member", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="changes", to="members.member")),
            ],
        ),
        migrations.CreateModel(
            name="ApplicationDecision",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("outcome", models.CharField(choices=[("approved", "Aufgenommen"), ("rejected", "Abgelehnt")], max_length=12)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("application", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="decision", to="members.membershipapplication")),
                ("member", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="admission_decision", to="members.member")),
            ],
            options={"constraints": [
                models.CheckConstraint(name="members_application_decision_pair", condition=(
                    models.Q(outcome="approved", member__isnull=False)
                    | models.Q(outcome="rejected", member__isnull=True)
                )),
            ]},
        ),
    ]
