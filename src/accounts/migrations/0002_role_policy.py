"""Additive authorization schema. No default role assignments or privilege grants."""
import django.db.models.deletion
import django.db.models.functions.text
import django.utils.timezone
from django.db import migrations, models

# Frozen snapshot of the catalog at schema creation.
CHOICES = [["profile.read_own","Eigenes Profil lesen"],["profile.edit_own","Eigenes Profil bearbeiten"],["members.read","Mitglieder lesen"],["members.manage","Mitglieder verwalten"],["members.export","Mitglieder exportieren"],["membership_types.manage","Mitgliedschaftstypen pflegen"],["membership_types.approve","Mitgliedschaftstypen freigeben"],["roles.manage","Rollen pflegen"],["roles.assign","Rollen und Einzelrechte zuweisen"],["content.edit","Inhalte bearbeiten"],["content.publish","Inhalte veröffentlichen"],["events.manage","Termine verwalten"],["orders.manage","Sammelbestellungen verwalten"],["payments.read","Zahlungen lesen"],["payments.manage","Zahlungen verwalten"],["fees.manage","Beiträge pflegen"],["fees.approve","Beiträge freigeben"],["equipment.inventory.manage","Gerätebestand pflegen"],["equipment.loan.issue","Geräte ausgeben"],["equipment.loan.return","Geräte zurücknehmen"]]
CODES = ["profile.read_own","profile.edit_own","members.read","members.manage","members.export","membership_types.manage","membership_types.approve","roles.manage","roles.assign","content.edit","content.publish","events.manage","orders.manage","payments.read","payments.manage","fees.manage","fees.approve","equipment.inventory.manage","equipment.loan.issue","equipment.loan.return"]


def grant_fields():
    return [
        ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
        ("scope_resource", models.CharField(blank=True, default="", max_length=64)),
        ("scope_id", models.CharField(blank=True, default="", max_length=128)),
        ("valid_from", models.DateTimeField(default=django.utils.timezone.now)),
        ("valid_until", models.DateTimeField(blank=True, null=True)),
        ("revoked_at", models.DateTimeField(blank=True, null=True)),
        ("created_at", models.DateTimeField(auto_now_add=True)),
    ]


def grant_constraints(name):
    return [
        models.CheckConstraint(
            condition=models.Q(scope_resource="", scope_id="")
            | (~models.Q(scope_resource="") & ~models.Q(scope_id="")),
            name=f"accounts_{name}_scope_pair",
        ),
        models.CheckConstraint(
            condition=models.Q(valid_until__isnull=True)
            | models.Q(valid_until__gt=models.F("valid_from")),
            name=f"accounts_{name}_valid_interval",
        ),
    ]


class Migration(migrations.Migration):
    dependencies = [("accounts", "0001_initial")]
    operations = [
        migrations.CreateModel(
            name="Role",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=120, unique=True)),
                ("description", models.TextField(blank=True)),
                ("is_active", models.BooleanField(default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={"constraints": [
                models.UniqueConstraint(django.db.models.functions.text.Lower("name"), name="accounts_role_name_ci_unique"),
                models.CheckConstraint(condition=~models.Q(name=""), name="accounts_role_name_not_empty"),
            ]},
        ),
        migrations.CreateModel(
            name="RolePermission",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("permission", models.CharField(choices=CHOICES, max_length=64)),
                ("role", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="permissions", to="accounts.role")),
            ],
            options={"constraints": [
                models.UniqueConstraint(fields=["role", "permission"], name="accounts_role_permission_unique"),
                models.CheckConstraint(condition=models.Q(permission__in=CODES), name="accounts_role_permission_known"),
            ]},
        ),
        migrations.CreateModel(
            name="RoleAssignment",
            fields=grant_fields() + [
                ("role", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="assignments", to="accounts.role")),
                ("user", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="club_roles", to="accounts.user")),
            ],
            options={"abstract": False, "constraints": grant_constraints("roleassignment")},
        ),
        migrations.CreateModel(
            name="DirectPermissionGrant",
            fields=grant_fields() + [
                ("permission", models.CharField(choices=CHOICES, max_length=64)),
                ("user", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="club_direct_grants", to="accounts.user")),
            ],
            options={"abstract": False, "constraints": grant_constraints("directpermissiongrant") + [
                models.CheckConstraint(condition=models.Q(permission__in=CODES), name="accounts_direct_permission_known"),
            ]},
        ),
    ]
