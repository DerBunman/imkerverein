"""Remove the legacy inert membership_types.approve permission (#76/#89).

The project is not live and the pilot database was freshly migrated, so no
legacy permission data has to be retained. Existing synthetic grants with the
removed code and obsolete administration delegations are cleaned up before the
database constraints are tightened; RoleAuditEvent history stays untouched.
Reversing restores the previous catalog constraints and is a no-op for data.
"""
from django.db import migrations, models

LEGACY_CODE = "membership_types.approve"

CHOICES = [
    ('profile.read_own', 'Eigenes Profil lesen'),
    ('profile.edit_own', 'Eigenes Profil bearbeiten'),
    ('members.read', 'Mitglieder lesen'),
    ('members.manage', 'Mitglieder verwalten'),
    ('members.accounts.read', 'Mitgliederkontostatus lesen'),
    ('members.accounts.manage', 'Mitgliederkonten sperren und entsperren'),
    ('members.invitations.send', 'Mitglieder einladen und erinnern'),
    ('members.lifecycle.manage', 'Mitgliedschaftslebenszyklus verwalten'),
    ('members.circulars.send', 'Rundschreiben versenden'),
    ('members.export', 'Mitglieder exportieren'),
    ('members.applications', 'Mitgliedsanträge einsehen'),
    ('members.import', 'Mitglieder importieren'),
    ('membership_types.manage', 'Mitgliedschaftstypen pflegen'),
    ('roles.manage', 'Rollen pflegen'),
    ('roles.assign', 'Rollen und Einzelrechte zuweisen'),
    ('website.manage_contact', 'Kontakteinstellungen verwalten'),
    ('website.manage_theme', 'Design bearbeiten'),
    ('website.publish_theme', 'Design veröffentlichen'),
    ('content.read_internal', 'Interne Nachrichten lesen'),
    ('content.read_board', 'Vorstandsnachrichten lesen'),
    ('content.edit', 'Inhalte bearbeiten'),
    ('content.publish', 'Inhalte veröffentlichen'),
    ('documents.read_own', 'Eigene geschützte Dokumente lesen'),
    ('documents.read_shared', 'Gemeinschaftliche geschützte Dokumente lesen'),
    ('documents.manage', 'Geschützte Dokumente verwalten'),
    ('documents.approve', 'Geschützte Dokumente freigeben'),
    ('events.manage', 'Termine verwalten'),
    ('events.read_member', 'Mitgliedertermine lesen'),
    ('events.read_board', 'Vorstandstermine lesen'),
    ('orders.manage', 'Sammelbestellungen verwalten'),
    ('payments.read', 'Zahlungen lesen'),
    ('payments.manage', 'Zahlungen verwalten'),
    ('payments.export', 'Finanzen exportieren'),
    ('fees.catalog.manage', 'Beitragskatalog und Tarife pflegen'),
    ('fees.schedule.approve', 'Jahrestarife freigeben'),
    ('fees.assessments.generate', 'Jahresabrechnungen erzeugen'),
    ('fees.assessments.adjust', 'Jahresabrechnungen korrigieren'),
    ('equipment.inventory.manage', 'Gerätebestand pflegen'),
    ('equipment.reservation.manage', 'Reservierungen verwalten'),
    ('equipment.loan.issue', 'Geräte ausgeben'),
    ('equipment.loan.return', 'Geräte zurücknehmen'),
]
CODES = [code for code, _ in CHOICES]


def remove_legacy_assignments(apps, schema_editor):
    alias = schema_editor.connection.alias
    for name in ("RolePermission", "DirectPermissionGrant"):
        apps.get_model("accounts", name).objects.using(alias).filter(
            permission=LEGACY_CODE,
        ).delete()
    administrations = apps.get_model("accounts", "RoleAdministration").objects.using(alias)
    for administration in administrations.all():
        codes = administration.delegable_codes
        if isinstance(codes, list) and LEGACY_CODE in codes:
            administration.delegable_codes = [code for code in codes if code != LEGACY_CODE]
            administration.save(using=alias, update_fields=["delegable_codes"])


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0028_finance_auditor_role'),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name='directpermissiongrant',
            name='accounts_direct_permission_known',
        ),
        migrations.RemoveConstraint(
            model_name='rolepermission',
            name='accounts_role_permission_known',
        ),
        migrations.RunPython(remove_legacy_assignments, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='directpermissiongrant',
            name='permission',
            field=models.CharField(choices=CHOICES, max_length=64),
        ),
        migrations.AlterField(
            model_name='rolepermission',
            name='permission',
            field=models.CharField(choices=CHOICES, max_length=64),
        ),
        migrations.AddConstraint(
            model_name='directpermissiongrant',
            constraint=models.CheckConstraint(
                condition=models.Q(('permission__in', CODES)),
                name='accounts_direct_permission_known',
            ),
        ),
        migrations.AddConstraint(
            model_name='rolepermission',
            constraint=models.CheckConstraint(
                condition=models.Q(('permission__in', CODES)),
                name='accounts_role_permission_known',
            ),
        ),
    ]
