from django.db import migrations, models

CHOICES = [
    ("profile.read_own", "Eigenes Profil lesen"),
    ("profile.edit_own", "Eigenes Profil bearbeiten"),
    ("members.read", "Mitglieder lesen"),
    ("members.manage", "Mitglieder verwalten"),
    ("members.accounts.read", "Mitgliederkontostatus lesen"),
    ("members.accounts.manage", "Mitgliederkonten sperren und entsperren"),
    ("members.invitations.send", "Mitglieder einladen und erinnern"),
    ("members.lifecycle.manage", "Mitgliedschaftslebenszyklus verwalten"),
    ("members.export", "Mitglieder exportieren"),
    ("members.applications", "Mitgliedsanträge einsehen"),
    ("members.import", "Mitglieder importieren"),
    ("membership_types.manage", "Mitgliedschaftstypen pflegen"),
    ("membership_types.approve", "Mitgliedschaftstypen freigeben"),
    ("roles.manage", "Rollen pflegen"),
    ("roles.assign", "Rollen und Einzelrechte zuweisen"),
    ("website.manage_contact", "Kontakteinstellungen verwalten"),
    ("website.manage_theme", "Design bearbeiten"),
    ("website.publish_theme", "Design veröffentlichen"),
    ("content.read_internal", "Interne Nachrichten lesen"),
    ("content.read_board", "Vorstandsnachrichten lesen"),
    ("content.edit", "Inhalte bearbeiten"),
    ("content.publish", "Inhalte veröffentlichen"),
    ("documents.read_own", "Eigene geschützte Dokumente lesen"),
    ("documents.read_shared", "Gemeinschaftliche geschützte Dokumente lesen"),
    ("documents.manage", "Geschützte Dokumente verwalten"),
    ("documents.approve", "Geschützte Dokumente freigeben"),
    ("events.manage", "Termine verwalten"),
    ("orders.manage", "Sammelbestellungen verwalten"),
    ("payments.read", "Zahlungen lesen"),
    ("payments.manage", "Zahlungen verwalten"),
    ("fees.catalog.manage", "Beitragskatalog und Tarife pflegen"),
    ("fees.schedule.approve", "Jahrestarife freigeben"),
    ("fees.assessments.generate", "Jahresabrechnungen erzeugen"),
    ("equipment.inventory.manage", "Gerätebestand pflegen"),
    ("equipment.loan.issue", "Geräte ausgeben"),
    ("equipment.loan.return", "Geräte zurücknehmen"),
]
CODES = [code for code, _ in CHOICES]
RENAMED = (
    ("fees.manage", "fees.catalog.manage"),
    ("fees.approve", "fees.schedule.approve"),
)


def rename_permissions(apps, schema_editor, pairs):
    alias = schema_editor.connection.alias
    for name in ("RolePermission", "DirectPermissionGrant"):
        rows = apps.get_model("accounts", name).objects.using(alias)
        for previous, current in pairs:
            rows.filter(permission=previous).update(permission=current)


def forward(apps, schema_editor):
    rename_permissions(apps, schema_editor, RENAMED)


def backward(apps, schema_editor):
    alias = schema_editor.connection.alias
    for name in ("RolePermission", "DirectPermissionGrant"):
        if apps.get_model("accounts", name).objects.using(alias).filter(
            permission="fees.assessments.generate",
        ).exists():
            raise RuntimeError("Rollback would discard a separately assigned assessment permission.")
    rename_permissions(apps, schema_editor, [(current, previous) for previous, current in RENAMED])


class Migration(migrations.Migration):
    dependencies = [("accounts", "0021_remove_internal_download_permission")]
    operations = [
        migrations.RemoveConstraint(model_name="rolepermission", name="accounts_role_permission_known"),
        migrations.RemoveConstraint(model_name="directpermissiongrant", name="accounts_direct_permission_known"),
        migrations.RunPython(forward, backward),
        migrations.AlterField(model_name="rolepermission", name="permission",
                              field=models.CharField(choices=CHOICES, max_length=64)),
        migrations.AlterField(model_name="directpermissiongrant", name="permission",
                              field=models.CharField(choices=CHOICES, max_length=64)),
        migrations.AddConstraint(
            model_name="rolepermission",
            constraint=models.CheckConstraint(condition=models.Q(permission__in=CODES),
                                              name="accounts_role_permission_known"),
        ),
        migrations.AddConstraint(
            model_name="directpermissiongrant",
            constraint=models.CheckConstraint(condition=models.Q(permission__in=CODES),
                                              name="accounts_direct_permission_known"),
        ),
    ]
