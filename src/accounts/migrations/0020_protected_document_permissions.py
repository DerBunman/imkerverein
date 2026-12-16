from django.db import migrations, models

CHOICES = [
    [
        "profile.read_own",
        "Eigenes Profil lesen"
    ],
    [
        "profile.edit_own",
        "Eigenes Profil bearbeiten"
    ],
    [
        "members.read",
        "Mitglieder lesen"
    ],
    [
        "members.manage",
        "Mitglieder verwalten"
    ],
    ["members.accounts.read", "Mitgliederkontostatus lesen"],
    ["members.accounts.manage", "Mitgliederkonten sperren und entsperren"],
    ["members.invitations.send", "Mitglieder einladen und erinnern"],
    ["members.lifecycle.manage", "Mitgliedschaftslebenszyklus verwalten"],
    [
        "members.export",
        "Mitglieder exportieren"
    ],
    [
        "members.applications",
        "Mitgliedsanträge einsehen"
    ],
    [
        "members.import",
        "Mitglieder importieren"
    ],
    [
        "membership_types.manage",
        "Mitgliedschaftstypen pflegen"
    ],
    [
        "membership_types.approve",
        "Mitgliedschaftstypen freigeben"
    ],
    [
        "roles.manage",
        "Rollen pflegen"
    ],
    [
        "roles.assign",
        "Rollen und Einzelrechte zuweisen"
    ],
    [
        "website.manage_contact",
        "Kontakteinstellungen verwalten"
    ],
    [
        "website.manage_theme",
        "Design bearbeiten"
    ],
    [
        "website.publish_theme",
        "Design veröffentlichen"
    ],
    [
        "content.read_internal",
        "Interne Nachrichten lesen"
    ],
    [
        "downloads.read_internal",
        "Interne Downloads lesen"
    ],
    [
        "content.read_board",
        "Vorstandsnachrichten lesen"
    ],
    [
        "content.edit",
        "Inhalte bearbeiten"
    ],
    [
        "content.publish",
        "Inhalte veröffentlichen"
    ],
    ["documents.read_own", "Eigene geschützte Dokumente lesen"],
    ["documents.read_shared", "Gemeinschaftliche geschützte Dokumente lesen"],
    ["documents.manage", "Geschützte Dokumente verwalten"],
    ["documents.approve", "Geschützte Dokumente freigeben"],
    [
        "events.manage",
        "Termine verwalten"
    ],
    [
        "orders.manage",
        "Sammelbestellungen verwalten"
    ],
    [
        "payments.read",
        "Zahlungen lesen"
    ],
    [
        "payments.manage",
        "Zahlungen verwalten"
    ],
    [
        "fees.manage",
        "Beiträge pflegen"
    ],
    [
        "fees.approve",
        "Beiträge freigeben"
    ],
    [
        "equipment.inventory.manage",
        "Gerätebestand pflegen"
    ],
    [
        "equipment.loan.issue",
        "Geräte ausgeben"
    ],
    [
        "equipment.loan.return",
        "Geräte zurücknehmen"
    ]
]
CODES = [code for code, _ in CHOICES]


class Migration(migrations.Migration):
    dependencies = [("accounts", "0019_member_account_management")]
    operations = [
        migrations.RemoveConstraint(model_name="rolepermission", name="accounts_role_permission_known"),
        migrations.RemoveConstraint(model_name="directpermissiongrant", name="accounts_direct_permission_known"),
        migrations.AlterField(model_name="rolepermission", name="permission", field=models.CharField(choices=CHOICES, max_length=64)),
        migrations.AlterField(model_name="directpermissiongrant", name="permission", field=models.CharField(choices=CHOICES, max_length=64)),
        migrations.AddConstraint(
            model_name="rolepermission",
            constraint=models.CheckConstraint(condition=models.Q(permission__in=CODES), name="accounts_role_permission_known"),
        ),
        migrations.AddConstraint(
            model_name="directpermissiongrant",
            constraint=models.CheckConstraint(condition=models.Q(permission__in=CODES), name="accounts_direct_permission_known"),
        ),
    ]
