"""Allowlisted German presentation of event audit entries."""
from django.core.paginator import Paginator
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime

from members import member_admin
from members.audit_history import actor_labels

PAGE_SIZE = 20

ACTION_LABELS = {
    "created": "Termin angelegt",
    "published": "Termin veröffentlicht",
    "reminder_changed": "Erinnerung geändert",
    "capacity_changed": "Teilnahmeplätze geändert",
    "registered": "Anmeldung gespeichert",
    "manual_confirmation": "Mitglied manuell bestätigt",
    "cancelled_registration": "Abmeldung gespeichert",
    "guest_confirmed": "Gast bestätigt hinzugefügt",
    "guest_cancelled": "Gast abgemeldet",
    "event_cancelled": "Termin abgesagt",
    "promoted": "Auf Warteliste nachgerückt",
    "notice_created": "Zustellaufgabe erstellt",
    "notice_superseded": "Zustellaufgabe überholt",
    "notice_delivered": "Zustellung dokumentiert",
    "notice_corrected": "Zustellnachweis korrigiert",
    "series_attached": "Terminserie zugeordnet",
    "series_title_changed": "Serientitel geändert",
    "series_changed": "Serientermin geändert",
}

FIELD_LABELS = {
    "title": "Titel",
    "starts_at": "Beginn",
    "ends_at": "Ende",
    "audience": "Zielgruppe",
    "capacity": "Teilnahmeplätze",
    "published": "Veröffentlicht",
    "cancelled": "Abgesagt",
    "state": "Anmeldestatus",
    "method": "Zustellweg",
    "occurred_on": "Datum der Zustellung",
    "note": "Nachweis / Hinweis",
}

STATE_LABELS = {
    "confirmed": "Bestätigt",
    "waiting": "Warteliste",
    "cancelled": "Abgemeldet",
    "pending": "Offen",
    "done": "Dokumentiert",
    "superseded": "Überholt",
}
AUDIENCE_LABELS = {"public": "Öffentlich", "member": "Mitglieder", "board": "Vorstand"}
KIND_LABELS = {
    "promotion": "Nachrückhinweis",
    "cancellation": "Terminabsage",
    "change": "Terminänderung",
    "confirmation": "Bestätigung",
    "removal": "Abmeldung",
    "reminder": "Erinnerung",
    "guest": "Gastbestätigung",
    "guest_removal": "Gastabmeldung",
}
METHOD_LABELS = {"personal": "Persönlich", "phone": "Telefonisch", "post": "Brief"}
SCOPE_LABELS = {
    "single": "Nur dieser Termin",
    "following": "Dieser und folgende Termine",
    "future": "Alle zukünftigen Termine",
}
SERIES_FIELDS = ("title", "starts_at", "ends_at", "audience", "capacity")


def method_label(value):
    return METHOD_LABELS.get(value, "Nicht erfasst")


def _value(value):
    if value is None:
        return "Nicht vorhanden"
    if value is True:
        return "Ja"
    if value is False:
        return "Nein"
    return str(value)


def _datetime(value):
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        return _value(value)
    parsed = parse_datetime(value)
    if parsed is None:
        return value
    if timezone.is_aware(parsed):
        parsed = timezone.localtime(parsed)
    return parsed.strftime("%d.%m.%Y %H:%M Uhr")


def _date(value):
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        return _value(value)
    parsed = parse_date(value)
    return parsed.strftime("%d.%m.%Y") if parsed is not None else value


def _state(value):
    return STATE_LABELS.get(value, value) if value is not None else None


def _audience(value):
    return AUDIENCE_LABELS.get(value, value) if value is not None else None


def _reminder(value):
    if value is None:
        return None
    if not isinstance(value, dict):
        return _value(value)
    if value.get("enabled") is False:
        return "Deaktiviert"
    if value.get("enabled") is True:
        hours = value.get("hours")
        return f"Aktiviert ({hours} Stunden vor Beginn)" if hours is not None else "Aktiviert"
    return "Nicht erfasst"


def _field_value(field, value):
    if field in {"starts_at", "ends_at"}:
        return _datetime(value)
    if field == "occurred_on":
        return _date(value)
    if field == "audience":
        return _audience(value)
    if field in {"state", "published", "cancelled"}:
        return _state(value) if field == "state" else value
    if field == "method":
        return METHOD_LABELS.get(value, value) if value is not None else None
    if field == "kind":
        return KIND_LABELS.get(value, value) if value is not None else None
    if field == "reminder":
        return _reminder(value)
    return value


def _note(entry, label, value):
    if value is None or value == "":
        return
    entry["notes"].append({"label": label, "value": _value(value)})


def _delta(entry, label, before, after):
    entry["changes"].append({"label": label, "before": _value(before), "after": _value(after)})


def _is_pair(pair):
    return isinstance(pair, dict) and "before" in pair and "after" in pair


def _pair(entry, label, details, key, formatter=None):
    pair = details.get(key)
    if not _is_pair(pair):
        return False
    convert = formatter or (lambda value: value)
    _delta(entry, label, convert(pair["before"]), convert(pair["after"]))
    return True


def _pair_or_missing(entry, label, details, key, formatter=None):
    if not _pair(entry, label, details, key, formatter):
        _missing_pair(entry)


def _missing_pair(entry):
    _note(entry, "Historische Daten", "Vorher-/Nachher-Werte wurden damals nicht gespeichert.")


def _person_notes(entry, audit, details, member_names):
    if audit.member_id:
        _note(entry, "Betroffenes Mitglied", member_names.get(audit.member_id, "Mitglied"))
    if details.get("name"):
        _note(entry, "Betroffener Gast", details.get("name"))


def _created_details(entry, action, details):
    _note(entry, "Titel bei Anlage", details.get("title"))
    _note(entry, "Beginn", _datetime(details.get("starts_at")))
    _note(entry, "Ende", _datetime(details.get("ends_at")))
    _note(entry, "Zielgruppe", _audience(details.get("audience")))
    _note(entry, "Teilnahmeplätze", details.get("capacity"))
    if "published" in details:
        _note(entry, "Veröffentlicht", details.get("published"))
    if "reminder" in details:
        _note(entry, "Erinnerung", _reminder(details.get("reminder")))


def _published_details(entry, action, details):
    _pair_or_missing(entry, "Veröffentlicht", details, "published")


def _reminder_changed_details(entry, action, details):
    reminder = details.get("reminder")
    if _is_pair(reminder):
        _delta(entry, "Erinnerung", _reminder(reminder["before"]), _reminder(reminder["after"]))
    else:
        _missing_pair(entry)


def _capacity_changed_details(entry, action, details):
    _pair_or_missing(entry, "Teilnahmeplätze", details, "capacity")


def _registration_details(entry, action, details):
    _pair_or_missing(entry, "Anmeldestatus", details, "state", _state)
    if action == "promoted":
        _note(entry, "Auslösung", "Automatischer Lauf" if details.get("automatic") else None)


def _manual_confirmation_details(entry, action, details):
    _pair_or_missing(entry, "Anmeldestatus", details, "state", _state)
    if details.get("overbooking") is True:
        _note(entry, "Überbuchung", "Ausdrücklich bestätigt")
    if details.get("waitlist_override") is True:
        _note(entry, "Wartelistenplatz", "Vorzeitig bestätigt")
    if "confirmed_before" in details:
        _note(entry, "Bestätigte Teilnahmen vorher", details.get("confirmed_before"))
    if "capacity" in details:
        _note(entry, "Kapazität", details.get("capacity"))


def _guest_details(entry, action, details):
    _pair_or_missing(entry, "Anmeldestatus", details, "state", _state)
    if details.get("overbooking") is True:
        _note(entry, "Überbuchung", "Ausdrücklich bestätigt")
    if "confirmed_before" in details:
        _note(entry, "Bestätigte Teilnahmen vorher", details.get("confirmed_before"))
    if "capacity" in details:
        _note(entry, "Kapazität", details.get("capacity"))
    if "email_recorded" in details:
        _note(entry, "E-Mail hinterlegt", details.get("email_recorded"))


def _event_cancelled_details(entry, action, details):
    _pair_or_missing(entry, "Abgesagt", details, "cancelled")
    if "recipient_count" in details:
        _note(entry, "Betroffene Empfänger", details.get("recipient_count"))


def _notice_state_details(entry, action, details):
    _pair_or_missing(entry, "Status", details, "state", _state)
    if "notice_id" in details:
        _note(entry, "Zustellvorgang", f"#{details['notice_id']}")
    if "kind" in details:
        _note(entry, "Mitteilung", _field_value("kind", details.get("kind")))
    if action == "notice_created" and details.get("automatic"):
        _note(entry, "Auslösung", "Automatischer Lauf")


def _notice_delivered_details(entry, action, details):
    _pair_or_missing(entry, "Status", details, "state", _state)
    if "notice_id" in details:
        _note(entry, "Zustellvorgang", f"#{details['notice_id']}")
    if "method" in details:
        _note(entry, "Zustellweg", _field_value("method", details.get("method")))
    if "occurred_on" in details:
        _note(entry, "Datum der Zustellung", _date(details.get("occurred_on")))
    if "note" in details:
        _note(entry, "Nachweis / Hinweis", details.get("note"))
    if "recorded_at" in details:
        _note(entry, "Erfasst am", _datetime(details.get("recorded_at")))


def _notice_correction_changes(entry, changes):
    for field in ("method", "note", "occurred_on"):
        if field not in changes:
            continue
        pair = changes[field]
        if not _is_pair(pair):
            continue
        if field == "occurred_on":
            _delta(entry, FIELD_LABELS[field], _date(pair["before"]), _date(pair["after"]))
        elif field == "method":
            _delta(
                entry, FIELD_LABELS[field],
                METHOD_LABELS.get(pair["before"], pair["before"]),
                METHOD_LABELS.get(pair["after"], pair["after"]),
            )
        else:
            _delta(entry, FIELD_LABELS[field], pair["before"], pair["after"])


def _notice_corrected_details(entry, action, details):
    changes = details.get("changes")
    if isinstance(changes, dict):
        _notice_correction_changes(entry, changes)
    else:
        _missing_pair(entry)
    if "notice_id" in details:
        _note(entry, "Zustellvorgang", f"#{details['notice_id']}")
    _note(entry, "Grund der Korrektur", details.get("reason"))
    _note(entry, "Korrigiert am", _datetime(details.get("recorded_at")))


def _series_attached_details(entry, action, details):
    _note(entry, "Serienkennung", details.get("series_id"))
    _note(entry, "Position", details.get("position"))


def _series_change_fields(entry, changes):
    for field in SERIES_FIELDS:
        if field not in changes:
            continue
        pair = changes[field]
        if not _is_pair(pair):
            continue
        _delta(
            entry, FIELD_LABELS[field],
            _field_value(field, pair["before"]), _field_value(field, pair["after"]),
        )


def _series_changed_details(entry, action, details):
    changes = details.get("changes")
    if isinstance(changes, dict):
        _series_change_fields(entry, changes)
    else:
        _missing_pair(entry)
    _note(entry, "Änderungsbereich", SCOPE_LABELS.get(details.get("scope")))


def _unhandled_details(entry, action, details):
    _note(entry, "Details", "Für diesen Vorgang sind keine weiteren Änderungswerte gespeichert.")


_EVENT_DETAIL_HANDLERS = {
    "created": _created_details,
    "published": _published_details,
    "reminder_changed": _reminder_changed_details,
    "capacity_changed": _capacity_changed_details,
    "registered": _registration_details,
    "cancelled_registration": _registration_details,
    "promoted": _registration_details,
    "manual_confirmation": _manual_confirmation_details,
    "guest_confirmed": _guest_details,
    "guest_cancelled": _guest_details,
    "event_cancelled": _event_cancelled_details,
    "notice_created": _notice_state_details,
    "notice_superseded": _notice_state_details,
    "notice_delivered": _notice_delivered_details,
    "notice_corrected": _notice_corrected_details,
    "series_attached": _series_attached_details,
    "series_title_changed": _series_changed_details,
    "series_changed": _series_changed_details,
}


def _event_details(entry, action, details, audit):
    _EVENT_DETAIL_HANDLERS.get(action, _unhandled_details)(entry, action, details)


def event_entries(audits, labels, member_names):
    entries = []
    for audit in audits:
        details = audit.details if isinstance(audit.details, dict) else {}
        event = audit.event
        actor = labels.get(audit.actor_id, f"Konto #{audit.actor_id}")
        entry = {
            "title": ACTION_LABELS.get(audit.action, "Änderung protokolliert"),
            "created_at": audit.created_at,
            "actor_caption": "Durch",
            "actor": actor,
            "target": event.title,
            "target_number": timezone.localtime(event.starts_at).strftime("%d.%m.%Y %H:%M Uhr"),
            "notes": [],
            "changes": [],
        }
        if details.get("automatic"):
            entry["actor_caption"] = "Automatischer Lauf"
            entry["actor"] = f"Ausgelöst durch {actor}"
        _person_notes(entry, audit, details, member_names)
        _event_details(entry, audit.action, details, audit)
        entries.append(entry)
    return entries


def actor_labels_for_notices(request, notices):
    actors = {
        notice.delivered_by_id: notice.delivered_by
        for notice in notices if notice.delivered_by_id and notice.delivered_by
    }
    if not actors:
        return {}
    display_scopes = (
        member_admin.detail_display_scopes(request) if request.method in {"GET", "HEAD"} else None
    )
    return actor_labels(
        request, actors, reveal_account=False, display_scopes=display_scopes,
    )


def _visible_member_names(request, member_ids, display_scopes):
    if not member_ids:
        return {}
    if display_scopes is not None:
        visible = member_admin.visible_from_scopes(
            display_scopes[member_admin.READ], display_scopes[member_admin.MANAGE],
        )
    else:
        visible = member_admin.visible(request)
    return {
        member.pk: member.display_name
        for member in visible.filter(pk__in=member_ids).only(
            "pk", "given_names", "family_name", "person_kind", "organization_name",
        )
    }


def paginated_audit(request, queryset, *, page_param="audit_page", page_size=PAGE_SIZE):
    page = Paginator(
        queryset.select_related("actor", "member", "event").order_by("-created_at", "-pk"),
        page_size,
    ).get_page(request.GET.get(page_param))
    audits = list(page)
    display_scopes = (
        member_admin.detail_display_scopes(request) if request.method in {"GET", "HEAD"} else None
    )
    labels = actor_labels(
        request, {audit.actor_id: audit.actor for audit in audits},
        reveal_account=False, display_scopes=display_scopes,
    )
    member_names = _visible_member_names(
        request, {audit.member_id for audit in audits if audit.member_id}, display_scopes,
    )
    return page, event_entries(audits, labels, member_names)
