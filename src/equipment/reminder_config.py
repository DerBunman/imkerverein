"""Global validation and audited storage for loan reminder intervals (#88)."""
from dataclasses import dataclass

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from accounts import role_admin

from . import access
from .models import EquipmentReminderSettings, EquipmentReminderSettingsAudit

DEFAULT_DUE_SOON_HOURS = 24
DEFAULT_OVERDUE_REPEAT_DAYS = 7
MIN_DUE_SOON_HOURS = 1
MAX_DUE_SOON_HOURS = 168
MIN_OVERDUE_REPEAT_DAYS = 1
MAX_OVERDUE_REPEAT_DAYS = 30
SETTING_LABELS = {
    "due_soon_hours": "Vorlauf vor Fälligkeit (Stunden)",
    "overdue_repeat_days": "Wiederholung bei Überfälligkeit (Tage)",
}


@dataclass(frozen=True)
class ReminderConfig:
    due_soon_hours: int = DEFAULT_DUE_SOON_HOURS
    overdue_repeat_days: int = DEFAULT_OVERDUE_REPEAT_DAYS
    revision: int = 0


def snapshot(row):
    if row is None:
        return {
            "revision": 0,
            "due_soon_hours": DEFAULT_DUE_SOON_HOURS,
            "overdue_repeat_days": DEFAULT_OVERDUE_REPEAT_DAYS,
        }
    return {
        "revision": row.revision,
        "due_soon_hours": row.due_soon_hours,
        "overdue_repeat_days": row.overdue_repeat_days,
    }


def current():
    row = EquipmentReminderSettings.objects.filter(pk=1).first()
    if row is None:
        return ReminderConfig()
    return ReminderConfig(
        due_soon_hours=row.due_soon_hours,
        overdue_repeat_days=row.overdue_repeat_days,
        revision=row.revision,
    )


def history(limit=10):
    rows = EquipmentReminderSettingsAudit.objects.order_by("-created_at", "-pk")[:limit]
    entries = []
    for row in rows:
        before = row.before if isinstance(row.before, dict) else {}
        after = row.after if isinstance(row.after, dict) else {}
        changes = []
        for field in row.changed_fields if isinstance(row.changed_fields, list) else ():
            label = SETTING_LABELS.get(field)
            if label:
                changes.append({"label": label, "before": before.get(field), "after": after.get(field)})
        entries.append({"created_at": row.created_at, "revision": row.revision, "changes": changes})
    return entries


def can_configure_for(request, actor):
    """Any global equipment management scope may configure global settings."""
    if actor is None:
        return False
    return any(
        access.object_scopes_for(request, actor, code) is None
        for code in access.EQUIPMENT_CODES
    )


def can_configure(request):
    actor = access.actor(request)
    return can_configure_for(request, actor)


def _validated_int(value, *, minimum, maximum, message):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValidationError(message)
    return value


@transaction.atomic
def update_settings(request, *, expected, due_soon_hours, overdue_repeat_days):
    role_admin.lock_control()
    actor = access.actor(request, lock=True)
    if actor is None or not can_configure_for(request, actor):
        raise PermissionDenied
    if type(expected) is not int or expected < 0:
        raise ValidationError("Die Einstellungen wurden inzwischen geändert. Bitte neu laden.")
    due_soon_hours = _validated_int(
        due_soon_hours, minimum=MIN_DUE_SOON_HOURS, maximum=MAX_DUE_SOON_HOURS,
        message=f"Der Vorlauf muss zwischen {MIN_DUE_SOON_HOURS} und {MAX_DUE_SOON_HOURS} Stunden liegen.",
    )
    overdue_repeat_days = _validated_int(
        overdue_repeat_days, minimum=MIN_OVERDUE_REPEAT_DAYS, maximum=MAX_OVERDUE_REPEAT_DAYS,
        message=(
            f"Die Wiederholung muss zwischen {MIN_OVERDUE_REPEAT_DAYS} und "
            f"{MAX_OVERDUE_REPEAT_DAYS} Tagen liegen."
        ),
    )
    row = EquipmentReminderSettings.objects.select_for_update().filter(pk=1).first()
    before = snapshot(row)
    if before["revision"] != expected:
        raise ValidationError("Die Einstellungen wurden inzwischen geändert. Bitte neu laden.")
    values = {"due_soon_hours": due_soon_hours, "overdue_repeat_days": overdue_repeat_days}
    changed = [field for field, value in values.items() if before[field] != value]
    if not changed:
        return row
    item = row or EquipmentReminderSettings(pk=1)
    for field, value in values.items():
        setattr(item, field, value)
    item.updated_by = actor
    item.revision = before["revision"] + 1
    item.full_clean()
    item.save()
    after = snapshot(item)
    EquipmentReminderSettingsAudit.objects.create(
        actor=actor, revision=item.revision, before=before, after=after,
        changed_fields=sorted(changed),
    )
    return item
