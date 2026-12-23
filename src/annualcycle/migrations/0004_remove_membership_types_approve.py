"""Remove the legacy membership_types.approve code from annual plan steps (#76/#89).

Draft steps that reference the removed code are cleared when a responsible role
already keeps the step valid. Immutable active/superseded steps or steps without
a responsible role fail closed instead of silently inventing a replacement
permission. Reversing restores the previous choices and constraint; data stays
cleared.
"""
from django.db import migrations, models

LEGACY_CODE = "membership_types.approve"

CHOICES = [
    ("profile.read_own", "Eigenes Profil lesen"),
    ("profile.edit_own", "Eigenes Profil bearbeiten"),
    ("members.read", "Mitglieder lesen"),
    ("members.manage", "Mitglieder verwalten"),
    ("members.accounts.read", "Mitgliederkontostatus lesen"),
    ("members.accounts.manage", "Mitgliederkonten sperren und entsperren"),
    ("members.invitations.send", "Mitglieder einladen und erinnern"),
    ("members.lifecycle.manage", "Mitgliedschaftslebenszyklus verwalten"),
    ("members.circulars.send", "Rundschreiben versenden"),
    ("members.export", "Mitglieder exportieren"),
    ("members.applications", "Mitgliedsanträge einsehen"),
    ("members.import", "Mitglieder importieren"),
    ("membership_types.manage", "Mitgliedschaftstypen pflegen"),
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
    ("events.read_member", "Mitgliedertermine lesen"),
    ("events.read_board", "Vorstandstermine lesen"),
    ("orders.manage", "Sammelbestellungen verwalten"),
    ("payments.read", "Zahlungen lesen"),
    ("payments.manage", "Zahlungen verwalten"),
    ("payments.export", "Finanzen exportieren"),
    ("fees.catalog.manage", "Beitragskatalog und Tarife pflegen"),
    ("fees.schedule.approve", "Jahrestarife freigeben"),
    ("fees.assessments.generate", "Jahresabrechnungen erzeugen"),
    ("fees.assessments.adjust", "Jahresabrechnungen korrigieren"),
    ("equipment.inventory.manage", "Gerätebestand pflegen"),
    ("equipment.reservation.manage", "Reservierungen verwalten"),
    ("equipment.loan.issue", "Geräte ausgeben"),
    ("equipment.loan.return", "Geräte zurücknehmen"),
]
CODES = [code for code, _ in CHOICES]


def remove_legacy_responsible_code(apps, schema_editor):
    alias = schema_editor.connection.alias
    steps = apps.get_model("annualcycle", "AnnualCycleStep").objects.using(alias)
    legacy = steps.filter(responsible_code=LEGACY_CODE)
    if legacy.exclude(version__state="draft").exists():
        raise RuntimeError(
            "Active or superseded annual plan steps still reference the removed "
            "membership_types.approve permission."
        )
    if legacy.filter(responsible_role__isnull=True).exists():
        raise RuntimeError(
            "Draft annual plan steps reference only the removed membership_types.approve "
            "permission and need an explicit responsible role before migrating."
        )
    legacy.update(responsible_code="")


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0029_remove_membership_types_approve"),
        ("annualcycle", "0003_step_draft_guard"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="annualcyclestep",
            name="annualcycle_step_responsible_code_known",
        ),
        migrations.RunPython(remove_legacy_responsible_code, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="annualcyclestep",
            name="responsible_code",
            field=models.CharField(blank=True, choices=CHOICES, default="", max_length=64),
        ),
        migrations.AddConstraint(
            model_name="annualcyclestep",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("responsible_code", ""),
                    ("responsible_code__in", CODES),
                    _connector="OR",
                ),
                name="annualcycle_step_responsible_code_known",
            ),
        ),
    ]
