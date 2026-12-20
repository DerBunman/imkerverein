"""Allowlisted German presentation of equipment audit and loan history (#78/#87)."""
from django.core.paginator import Paginator

from members import audit_history as member_audit_history
from members import member_admin

PAGE_SIZE = 20

ACTION_LABELS = {
    "type_created": "Gerätetyp angelegt",
    "type_updated": "Gerätetyp geändert",
    "asset_created": "Gerät angelegt",
    "asset_updated": "Gerät geändert",
    "asset_status_changed": "Gerätestatus geändert",
    "inventory_communicated": "Bestandsänderung mitgeteilt",
    "reservation_requested": "Reservierung angefragt",
    "reservation_recorded": "Reservierung erfasst",
    "reservation_confirmed": "Reservierung bestätigt",
    "reservation_rejected": "Reservierung abgelehnt",
    "reservation_cancelled": "Reservierung storniert",
    "extension_requested": "Verlängerung beantragt",
    "extension_approved": "Verlängerung genehmigt",
    "extension_rejected": "Verlängerung abgelehnt",
    "extension_superseded": "Verlängerung überholt",
    "notice_created": "Mitteilungsaufgabe erstellt",
    "notice_completed": "Mitteilung dokumentiert",
    "loan_issued": "Gerät ausgegeben",
    "loan_returned": "Gerät zurückgegeben",
    "loan_extension_requested": "Leihverlängerung beantragt",
    "loan_extension_approved": "Leihverlängerung genehmigt",
    "loan_extension_rejected": "Leihverlängerung abgelehnt",
}
LOAN_EVENT_LABELS = {
    "issued": "Ausgabe dokumentiert",
    "extension_requested": "Verlängerung beantragt",
    "extension_approved": "Verlängerung genehmigt",
    "extension_rejected": "Verlängerung abgelehnt",
    "extension_superseded": "Verlängerung überholt",
    "returned": "Rückgabe dokumentiert",
    "due_soon_reminder": "Fälligkeitserinnerung vorgemerkt",
    "overdue_reminder": "Überfälligkeitserinnerung vorgemerkt",
}

STATUS_LABELS = {"available": "Verfügbar", "maintenance": "Wartung", "retired": "Ausgemustert"}
LOAN_STATUS_LABELS = {"active": "Ausgeliehen", "returned": "Zurückgegeben"}
STATE_LABELS = {"requested": "Angefragt", "confirmed": "Bestätigt", "rejected": "Abgelehnt", "cancelled": "Storniert"}
EXTENSION_STATUS_LABELS = {
    "requested": "Angefragt", "approved": "Genehmigt",
    "rejected": "Abgelehnt", "superseded": "Überholt",
}
RECIPIENT_LABELS = {"member": "Mitglied", "steward": "Gerätewart"}
SOURCE_LABELS = {"member": "Mitglied", "steward": "Gerätewart"}
FIELD_LABELS = {
    "name": "Name",
    "description": "Beschreibung",
    "max_loan_days": "Höchstleihdauer (Tage)",
    "inventory_number": "Inventarnummer",
    "condition": "Zustand",
    "accessories": "Zubehör",
    "storage_location": "Standort",
    "status": "Status",
    "status_reason": "Grund",
    "ends_at": "Ende",
    "due_at": "Fälligkeit",
    "issued_at": "Ausgabe",
    "returned_at": "Rückgabe",
    "note": "Notiz",
    "location": "Standort / Verbleib",
}


def _value(value):
    if value is None or value == "":
        return "Nicht angegeben"
    return str(value)


def _datetime(value):
    if value is None or value == "":
        return "Nicht angegeben"
    if not isinstance(value, str):
        return _value(value)
    from django.utils.dateparse import parse_datetime

    parsed = parse_datetime(value)
    if parsed is None:
        return value
    from django.utils import timezone

    if timezone.is_aware(parsed):
        parsed = timezone.localtime(parsed)
    return parsed.strftime("%d.%m.%Y %H:%M Uhr")


def _note(entry, label, value):
    if value is not None and value != "":
        entry["notes"].append({"label": label, "value": _value(value)})


def _delta(entry, label, before, after):
    entry["changes"].append({"label": label, "before": _value(before), "after": _value(after)})


def _changes(entry, details, *, status_labels=None):
    changes = details.get("changes") if isinstance(details, dict) else {}
    if not isinstance(changes, dict):
        return
    labels = status_labels or STATUS_LABELS
    for field, pair in changes.items():
        if field not in FIELD_LABELS or not isinstance(pair, dict):
            continue
        before, after = pair.get("before"), pair.get("after")
        if field in ("status",):
            before = labels.get(before, before)
            after = labels.get(after, after)
        if field in ("ends_at", "due_at", "issued_at", "returned_at"):
            before = _datetime(before)
            after = _datetime(after)
        _delta(entry, FIELD_LABELS[field], before, after)


def _target(audit, details):
    name = details.get("type_name", "Gerätetyp")
    target = f"{name} · {details.get('inventory_number', 'Gerät')}"
    if audit.loan_id:
        member = details.get("member_name", "Mitglied")
        return target, f"{member} · Ausgabe {_datetime(details.get('issued_at'))}"
    if audit.equipment_type_id:
        return name, ""
    if audit.asset_id:
        return target, ""
    if audit.reservation_id:
        member = details.get("member_name", "Mitglied")
        return target, f"{member} · {_datetime(details.get('starts_at'))}"
    return "Gerätebestand", ""


def _created_notes(entry, audit, details):
    if audit.action == "type_created":
        _note(entry, "Name", details.get("name"))
        _note(entry, "Beschreibung", details.get("description"))
        _note(entry, "Höchstleihdauer (Tage)", details.get("max_loan_days"))
        return
    _note(entry, "Typ", details.get("type_name"))
    _note(entry, "Inventarnummer", details.get("inventory_number"))
    for field in ("description", "accessories", "storage_location"):
        _note(entry, FIELD_LABELS[field], details.get(field))
    _note(entry, "Status", STATUS_LABELS.get(details.get("status")))
    _note(entry, "Zustand", details.get("condition"))
    _note(entry, "Höchstleihdauer (Tage)", details.get("max_loan_days"))


def _reservation_notes(entry, audit, details):
    if audit.action in ("reservation_requested", "reservation_recorded"):
        _note(entry, "Beginn", _datetime(details.get("starts_at")))
        _note(entry, "Ende", _datetime(details.get("ends_at")))
        _note(entry, "Herkunft", SOURCE_LABELS.get(details.get("source"), details.get("source")))
    elif audit.action == "reservation_confirmed":
        _delta(entry, "Status", "Angefragt", "Bestätigt")
    elif audit.action == "reservation_rejected":
        _delta(entry, "Status", "Angefragt", "Abgelehnt")
        _note(entry, "Grund", details.get("reason"))
    elif audit.action == "reservation_cancelled":
        before = details.get("state", {}).get("before", "")
        _delta(entry, "Status", STATE_LABELS.get(before, before), "Storniert")
        _note(entry, "Herkunft", SOURCE_LABELS.get(details.get("source"), details.get("source")))
        _note(entry, "Grund", details.get("reason"))


def _extension_notes(entry, audit, details):
    if audit.action == "extension_requested":
        _note(entry, "Herkunft", SOURCE_LABELS.get(details.get("source")))
        _note(entry, "Bisheriges Ende", _datetime(details.get("current_end")))
        _note(entry, "Vorgeschlagenes Ende", _datetime(details.get("proposed_end")))
    elif audit.action == "extension_approved":
        _changes(entry, details)
    elif audit.action == "extension_rejected":
        _note(entry, "Vorgeschlagenes Ende", _datetime(details.get("proposed_end")))
        _note(entry, "Grund", details.get("reason"))
    elif audit.action == "extension_superseded":
        _note(entry, "Verlängerungsanfrage", "Überholt")


def _notice_notes(entry, audit, details):
    recipient = details.get("recipient_kind")
    _note(entry, "Empfänger", RECIPIENT_LABELS.get(recipient, recipient))
    if audit.action == "notice_completed":
        _note(entry, "Nachweis", details.get("note"))
    elif "mail" in details:
        _note(entry, "Elektronischer Versand", "Vorgemerkt" if details.get("mail") else "Manuell")


def _loan_audit_notes(entry, audit, details):
    if audit.action == "loan_issued":
        _note(entry, "Mitglied", details.get("member_name"))
        _note(entry, "Ausgabe", _datetime(details.get("issued_at")))
        _note(entry, "Fälligkeit", _datetime(details.get("due_at")))
        _note(entry, "Reservierung",
              "Mit bestätigter Reservierung" if details.get("reservation_id") else "Ohne Reservierung")
        if details.get("reservation_overlap_confirmed"):
            _note(entry, "Reservierungskonflikt", "Ausdrücklich bestätigt")
        _note(entry, "Zustand", details.get("condition"))
        _note(entry, "Zubehör", details.get("accessories"))
        _note(entry, "Notiz", details.get("note"))
    elif audit.action == "loan_returned":
        _note(entry, "Mitglied", details.get("member_name"))
        _note(entry, "Fälligkeit", _datetime(details.get("due_at")))
        _note(entry, "Rückgabe", _datetime(details.get("returned_at")))
        _note(entry, "Überfällig", "Ja" if details.get("overdue") else "Nein")
        _note(entry, "Zustand", details.get("condition"))
        _note(entry, "Zubehör", details.get("accessories"))
        _note(entry, "Notiz", details.get("note"))
        _note(entry, "Standort / Verbleib", details.get("location"))
        _changes(entry, details)
    elif audit.action == "loan_extension_requested":
        _note(entry, "Herkunft", SOURCE_LABELS.get(details.get("source"), details.get("source")))
        _note(entry, "Bisherige Fälligkeit", _datetime(details.get("current_due_at")))
        _note(entry, "Vorgeschlagene Fälligkeit", _datetime(details.get("proposed_due_at")))
    elif audit.action == "loan_extension_approved":
        _changes(entry, details)
    elif audit.action == "loan_extension_rejected":
        _note(entry, "Vorgeschlagene Fälligkeit", _datetime(details.get("proposed_due_at")))
        _note(entry, "Grund", details.get("reason"))


def _decorate(entry, audit, details):
    action = audit.action
    if action in ("type_created", "asset_created"):
        _created_notes(entry, audit, details)
    elif action in ("type_updated", "asset_updated", "asset_status_changed"):
        _changes(entry, details)
    elif action == "inventory_communicated":
        _note(entry, "Nachweis", details.get("note"))
        _note(entry, "Bestandsänderung", "Verknüpft")
    elif action.startswith("reservation_"):
        _reservation_notes(entry, audit, details)
    elif action.startswith("extension_"):
        _extension_notes(entry, audit, details)
    elif action.startswith("loan_"):
        _loan_audit_notes(entry, audit, details)
    elif action in ("notice_created", "notice_completed"):
        _notice_notes(entry, audit, details)


def equipment_entries(audits, actor_labels=None):
    labels = actor_labels or {}
    entries = []
    for audit in audits:
        details = audit.details if isinstance(audit.details, dict) else {}
        if (audit.reservation_id or audit.loan_id) and details.get("actor_is_member"):
            # Preserve the historical borrower snapshot instead of a later rename.
            actor = f"{details.get('member_name', 'Mitglied')} (Mitglied)"
        else:
            # Resolve only currently member-scope-visible actors; others stay stable.
            actor = labels.get(audit.actor_id, f"Konto #{audit.actor_id}")
        target, target_number = _target(audit, details)
        entry = {
            "title": ACTION_LABELS.get(audit.action, "Änderung protokolliert"),
            "created_at": audit.created_at,
            "actor_caption": "Durch",
            "actor": actor,
            "target": target,
            "target_number": target_number,
            "notes": [],
            "changes": [],
        }
        _decorate(entry, audit, details)
        entries.append(entry)
    return entries


def paginated_audit(request, queryset, *, page_param="audit_page", page_size=PAGE_SIZE,
                    display_scopes=None):
    page = Paginator(
        queryset.select_related(None).select_related("actor").order_by("-created_at", "-id"),
        page_size,
    ).get_page(request.GET.get(page_param))
    audits = list(page)
    if display_scopes is None:
        display_scopes = (
            member_admin.detail_display_scopes(request) if request.method in {"GET", "HEAD"} else None
        )
    labels = member_audit_history.actor_labels(
        request,
        {audit.actor_id: audit.actor for audit in audits if audit.actor_id and audit.actor},
        reveal_account=False,
        display_scopes=display_scopes,
    )
    return page, equipment_entries(audits, actor_labels=labels)


def _loan_event_issued_notes(entry, details):
    _note(entry, "Ausgabe", _datetime(details.get("issued_at")))
    _note(entry, "Fälligkeit", _datetime(details.get("due_at")))
    _note(entry, "Reservierung",
          "Mit bestätigter Reservierung" if details.get("reservation_id") else "Ohne Reservierung")
    if details.get("reservation_overlap_confirmed"):
        _note(entry, "Reservierungskonflikt", "Ausdrücklich bestätigt")
    _note(entry, "Zustand", details.get("condition"))
    _note(entry, "Zubehör", details.get("accessories"))
    _note(entry, "Notiz", details.get("note"))


def _loan_event_returned_notes(entry, details):
    _note(entry, "Fälligkeit", _datetime(details.get("due_at")))
    _note(entry, "Rückgabe", _datetime(details.get("returned_at")))
    _note(entry, "Überfällig", "Ja" if details.get("overdue") else "Nein")
    _note(entry, "Zustand", details.get("condition"))
    _note(entry, "Zubehör", details.get("accessories"))
    _note(entry, "Notiz", details.get("note"))
    _note(entry, "Standort / Verbleib", details.get("location"))


def _loan_event_extension_notes(entry, action, details):
    if action == "extension_requested":
        _note(entry, "Herkunft", SOURCE_LABELS.get(details.get("source"), details.get("source")))
        _note(entry, "Bisherige Fälligkeit", _datetime(details.get("current_due_at")))
        _note(entry, "Vorgeschlagene Fälligkeit", _datetime(details.get("proposed_due_at")))
    elif action == "extension_approved":
        _changes(entry, details)
    elif action == "extension_rejected":
        _note(entry, "Vorgeschlagene Fälligkeit", _datetime(details.get("proposed_due_at")))
        _note(entry, "Grund", details.get("reason"))
    elif action == "extension_superseded":
        _note(entry, "Verlängerungsanfrage", "Überholt")


def _decorate_loan_event(entry, action, details):
    if action == "issued":
        _loan_event_issued_notes(entry, details)
    elif action == "returned":
        _loan_event_returned_notes(entry, details)
    elif action.startswith("extension_"):
        _loan_event_extension_notes(entry, action, details)
    elif action in ("due_soon_reminder", "overdue_reminder"):
        _note(entry, "Fälligkeit", _datetime(details.get("due_at")))
        if details.get("scheduled_for"):
            _note(entry, "Erinnerungszeitpunkt", _datetime(details.get("scheduled_for")))
        _note(entry, "Weg", "E-Mail vorgemerkt" if details.get("mail") else "Manuelle Aufgabe")


def _loan_event_actor(event, details, actor_labels, member_view):
    if event.actor_id is None:
        return "Automatik"
    if details.get("actor_is_member"):
        return f"{details.get('member_name', 'Mitglied')} (Mitglied)"
    if member_view:
        return "Gerätewart"
    return actor_labels.get(event.actor_id, f"Konto #{event.actor_id}")


def _loan_event_entry(event, actor_labels, member_view=False):
    details = event.details if isinstance(event.details, dict) else {}
    entry = {
        "title": LOAN_EVENT_LABELS.get(event.action, "Änderung protokolliert"),
        "created_at": event.created_at,
        "actor_caption": "Durch",
        "actor": _loan_event_actor(event, details, actor_labels, member_view),
        "target": "", "target_number": "", "notes": [], "changes": [],
    }
    _decorate_loan_event(entry, event.action, details)
    return entry


def loan_event_entries(events, actor_labels=None, *, member_view=False):
    labels = actor_labels or {}
    return [_loan_event_entry(event, labels, member_view=member_view) for event in events]


def paginated_loan_events(request, queryset, *, page_param="events_page", page_size=PAGE_SIZE,
                          display_scopes=None):
    page = Paginator(
        queryset.select_related("actor", "loan__member").order_by("created_at", "pk"),
        page_size,
    ).get_page(request.GET.get(page_param))
    events = list(page)
    if display_scopes is None:
        display_scopes = (
            member_admin.detail_display_scopes(request) if request.method in {"GET", "HEAD"} else None
        )
    labels = member_audit_history.actor_labels(
        request,
        {event.actor_id: event.actor for event in events if event.actor_id and event.actor},
        reveal_account=False,
        display_scopes=display_scopes,
    )
    return page, loan_event_entries(events, actor_labels=labels)
