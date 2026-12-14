import django.db.models.deletion
from django.db import migrations, models


def seed_templates(apps, schema_editor):
    control = apps.get_model("accounts", "RoleControl")
    role = apps.get_model("accounts", "Role")
    db = schema_editor.connection.alias
    control.objects.using(db).get_or_create(pk=1)
    for key, name in [
        ("CHAIR", "Vorsitzender"),
        ("DEPUTY_CHAIR", "2. Vorsitzender"),
        ("SECRETARY", "Schriftführer"),
        ("TREASURER", "Kassenwart"),
        ("EQUIPMENT_STEWARD", "Gerätewart"),
    ]:
        if (
            role.objects.using(db).filter(template_key=key).exists()
            or role.objects.using(db).filter(name__iexact=name).exists()
        ):
            continue
        role.objects.using(db).create(
            name=name, template_key=key, office_hint=name,
            description="Vorlage – Berechtigungen ausdrücklich festlegen.",
        )


class Migration(migrations.Migration):
    dependencies = [("accounts", "0005_invitation")]

    operations = [
        migrations.AddField(
            model_name="role", name="office_hint",
            field=models.CharField(blank=True, max_length=120),
        ),
        migrations.AddField(
            model_name="role", name="template_key",
            field=models.CharField(blank=True, editable=False, max_length=32, null=True, unique=True),
        ),
        migrations.CreateModel(
            name="RoleControl",
            fields=[
                ("id", models.PositiveSmallIntegerField(default=1, editable=False, primary_key=True, serialize=False)),
                ("initialized", models.BooleanField(default=False)),
            ],
            options={"constraints": [
                models.CheckConstraint(condition=models.Q(id=1), name="accounts_role_control_singleton"),
            ]},
        ),
        migrations.CreateModel(
            name="RoleAdministration",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("recovery", models.BooleanField(default=False)),
                ("can_manage", models.BooleanField(default=False)),
                ("can_assign", models.BooleanField(default=False)),
                ("delegable_codes", models.JSONField(default=list)),
                ("revoked_at", models.DateTimeField(blank=True, null=True)),
                ("user", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="role_administration", to="accounts.user")),
            ],
        ),
        migrations.CreateModel(
            name="RoleAuditEvent",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("action", models.CharField(max_length=48)),
                ("details", models.JSONField(default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="role_audit_events", to="accounts.user")),
                ("role", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to="accounts.role")),
                ("target_user", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="role_audit_targets", to="accounts.user")),
            ],
        ),
        migrations.RunPython(seed_templates, migrations.RunPython.noop),
    ]
