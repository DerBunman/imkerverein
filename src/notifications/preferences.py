"""Optional notification categories, default-active policy and mandatory separation.

Mandatory notices (account/security, payments/contributions, equipment/loan
obligations, statutory/club obligations such as colony reporting and circulars)
never consult these preferences. Optional categories (events, news) are enabled
by default when no explicit preference row exists and only delivered to a
currently verified, uniquely assigned account address of an active bound member.
"""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from accounts import mfa, role_admin

from .models import NotificationPreference, NotificationPreferenceEvent

CATEGORY_FIELDS = {
    "events": "events_enabled",
    "news": "news_enabled",
}
CATEGORY_LABELS = {
    "events": "Termine",
    "news": "News",
}
DEFAULT_OPTIONAL_ENABLED = True
OPTIONAL_CATEGORIES = tuple(CATEGORY_FIELDS)
# Optional mail kinds currently connected to a preference category. Future
# news producers (#33) must consult optional_delivery_allowed. Circulars (#48)
# are mandatory club notices and never consult an optional preference.
OPTIONAL_MAIL_KIND_CATEGORIES = {
    "event_reminder": "events",
}
MANDATORY_GROUPS = (
    ("Konto und Sicherheit", "Anmeldung, Einladung, E-Mail-Änderung und Zugangsicherheit."),
    ("Zahlung und Beiträge", "Abrechnungen, Korrekturen und Hinweise zu offenen Beiträgen."),
    ("Leihpflichten und Gerätevertrag", "Ausgabe, Rückgabe, Reservierungsentscheidungen, Verlängerungen und Fälligkeits- oder Überfälligkeitserinnerungen."),
    ("Gesetzliche und Vereinspflichten", "Insbesondere Völkermeldungen, Rundschreiben des Vereins und Pflichtmitteilungen der Vereinsverwaltung."),
    ("Transaktionale Terminantworten", "Bestätigung, Absage, Änderung oder Entfernung eines Termins, zu dem du angemeldet warst, sowie Nachrücken von der Warteliste."),
)


def field_values(events_enabled=DEFAULT_OPTIONAL_ENABLED, news_enabled=DEFAULT_OPTIONAL_ENABLED):
    for value in (events_enabled, news_enabled):
        if type(value) is not bool:
            raise ValidationError("Ungültige Einstellung für optionale Mitteilungen.")
    return {
        "events": events_enabled,
        "news": news_enabled,
    }


def snapshot(preference):
    if preference is None:
        return {"revision": 0, **{category: DEFAULT_OPTIONAL_ENABLED for category in OPTIONAL_CATEGORIES}}
    return {
        "revision": preference.revision,
        **{category: bool(getattr(preference, field)) for category, field in CATEGORY_FIELDS.items()},
    }


def current(user):
    if user is None or not getattr(user, "pk", None):
        return snapshot(None)
    preference = NotificationPreference.objects.filter(user_id=user.pk).first()
    return snapshot(preference)


def history(user, limit=10):
    if user is None or not getattr(user, "pk", None) or limit <= 0:
        return []
    entries = []
    rows = NotificationPreferenceEvent.objects.filter(user_id=user.pk).order_by("-created_at", "-pk")
    for row in rows.iterator():
        changes = []
        before = row.before if isinstance(row.before, dict) else {}
        after = row.after if isinstance(row.after, dict) else {}
        for category in row.changed_fields if isinstance(row.changed_fields, list) else ():
            label = CATEGORY_LABELS.get(category)
            if label:
                changes.append({
                    "label": label,
                    "before": "An" if before.get(category) else "Aus",
                    "after": "An" if after.get(category) else "Aus",
                })
        if not changes:
            continue
        entries.append({"created_at": row.created_at, "changes": changes})
        if len(entries) >= limit:
            break
    return entries


def editable_user(request, *, lock=False):
    if not role_admin.operations_enabled():
        raise PermissionDenied
    user = mfa.current_account(request, lock=lock)
    if (
        user is None
        or not role_admin.eligible_account(user)
        or (mfa.requires_mfa(user) and not mfa.verified_for(request, user))
    ):
        raise PermissionDenied
    return user


@transaction.atomic
def save(request, *, expected, events_enabled, news_enabled):
    """Persist own optional preferences atomically with revision and audit."""
    role_admin.lock_control()
    user = editable_user(request, lock=True)
    values = field_values(events_enabled, news_enabled)
    if type(expected) is not int or expected < 0:
        raise ValidationError("Die Einstellungen wurden inzwischen geändert. Bitte neu laden.")
    preference = (
        NotificationPreference.objects.select_for_update().filter(user_id=user.pk).first()
    )
    before = snapshot(preference)
    if before["revision"] != expected:
        raise ValidationError("Die Einstellungen wurden inzwischen geändert. Bitte neu laden.")
    changed = [category for category in OPTIONAL_CATEGORIES if before[category] != values[category]]
    if not changed:
        return preference
    item = preference or NotificationPreference(user=user)
    for category, field in CATEGORY_FIELDS.items():
        setattr(item, field, values[category])
    item.revision = before["revision"] + 1
    item.save()
    after = snapshot(item)
    NotificationPreferenceEvent.objects.create(
        user=user, actor=user, before=before, after=after, changed_fields=sorted(changed),
    )
    if values["events"] is False and before["events"] is True:
        from events import reminders as event_reminders

        event_reminders.cancel_optional_reminders_for_user(user)
    return item


def channel_available(user):
    """Whether optional mail could use the account's current member address."""
    if user is None or not getattr(user, "pk", None):
        return False
    from members import colony_reminders
    from members.models import Member

    member = Member.objects.select_related("user").filter(user_id=user.pk).first()
    return bool(member and colony_reminders.recipient_allowed(member))


def optional_category_enabled(member, category):
    """Default-active category on an active account unless explicitly opted out."""
    field = CATEGORY_FIELDS.get(category)
    if field is None or member is None or not member.user_id:
        return False
    from django.utils import timezone

    from accounts.models import User
    from members.selectors import active_member

    if not active_member(member, timezone.localdate()):
        return False
    if not User.objects.filter(pk=member.user_id, is_active=True).exists():
        return False
    preference = NotificationPreference.objects.filter(user_id=member.user_id).only(field).first()
    if preference is None:
        return DEFAULT_OPTIONAL_ENABLED
    return bool(getattr(preference, field))


def optional_delivery_allowed(member, category):
    """True for a default-active or explicitly enabled verified active address."""
    if not optional_category_enabled(member, category):
        return False
    from members import colony_reminders

    return colony_reminders.recipient_allowed(member)


def optional_kind_allowed(kind, member):
    category = OPTIONAL_MAIL_KIND_CATEGORIES.get(kind)
    if category is None:
        return True
    return optional_delivery_allowed(member, category)
