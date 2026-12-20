"""Seed the editable, read-only Kassenprüfer role (#127-core).

The role starts with the existing read permission ``payments.read`` only. It is
never assigned automatically and contains no new permission code. Rollback
preserves the role and any administrator-maintained configuration, because the
existing role administration remains the source of truth.
"""
from django.db import migrations

FINANCE_AUDITOR_TEMPLATE = "FINANCE_AUDITOR"
FINANCE_AUDITOR_NAME = "Kassenprüfer"


def _release_archived_name(roles, archived_role):
    """Mark an archived name collision so the active template can keep its name."""
    base = f"{FINANCE_AUDITOR_NAME} (archiviert)"
    candidate = base
    suffix = 2
    while roles.filter(name__iexact=candidate).exclude(pk=archived_role.pk).exists():
        candidate = f"{base} {suffix}"
        suffix += 1
    roles.filter(pk=archived_role.pk).update(name=candidate)


def _available_template_name(roles):
    base = f"{FINANCE_AUDITOR_NAME} (Nur-Lese-Vorlage)"
    candidate = base
    suffix = 2
    while roles.filter(name__iexact=candidate).exists():
        candidate = f"{base} {suffix}"
        suffix += 1
    return candidate


def seed_finance_auditor(apps, schema_editor):
    alias = schema_editor.connection.alias
    role_model = apps.get_model("accounts", "Role")
    permission_model = apps.get_model("accounts", "RolePermission")
    roles = role_model.objects.using(alias)
    # An existing template role is never overwritten or recreated (idempotent).
    if roles.filter(template_key=FINANCE_AUDITOR_TEMPLATE).exists():
        return
    collisions = list(roles.filter(name__iexact=FINANCE_AUDITOR_NAME))
    active_collision = any(role.archived_at is None for role in collisions)
    if not active_collision:
        for archived_role in collisions:
            _release_archived_name(roles, archived_role)
    name = _available_template_name(roles) if active_collision else FINANCE_AUDITOR_NAME
    role = roles.create(
        name=name,
        template_key=FINANCE_AUDITOR_TEMPLATE,
        office_hint=FINANCE_AUDITOR_NAME,
        description=(
            "Nur-Lese-Zugriff auf Kasse, Finanzen und Jahresauswertungen. "
            "Zuordnung befristet; Export bleibt separat über „Finanzen exportieren“."
        ),
    )
    permission_model.objects.using(alias).get_or_create(
        role_id=role.pk, permission="payments.read",
    )


class Migration(migrations.Migration):
    dependencies = [("accounts", "0027_payments_export_permission")]
    # Never delete a maintained role or its assignments on rollback.
    operations = [
        migrations.RunPython(seed_finance_auditor, migrations.RunPython.noop),
    ]
