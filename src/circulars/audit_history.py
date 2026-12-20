"""German presentation of append-only circular audit entries without recipient PII."""
from django.core.paginator import Paginator

from .models import EXCLUSION_LABEL_MAP

PAGE_SIZE = 20
ACTION_LABELS = {
    "circular_created": "Rundschreiben angelegt",
    "circular_updated": "Rundschreiben geändert",
    "circular_confirmed": "Sofortversand bestätigt",
}
FIELD_LABELS = {
    "subject": "Betreff",
    "content": "Inhalt",
    "recipient_mode": "Empfängerauswahl",
    "roles": "Rollen",
}


def _value(value):
    if value is None or value == "":
        return "Nicht angegeben"
    if isinstance(value, list):
        return ", ".join(str(item) for item in value) if value else "Keine"
    if isinstance(value, bool):
        return "Ja" if value else "Nein"
    return str(value)


def _note(entry, label, value):
    if value is not None and value != "":
        if isinstance(value, list):
            value = ", ".join(str(item) for item in value) if value else "Keine"
        entry["notes"].append({"label": label, "value": _value(value)})


def _role_summary(roles):
    if not isinstance(roles, list) or not roles:
        return "Alle aktiven Mitglieder mit E-Mail-Adresse"
    parts = []
    for row in roles:
        if not isinstance(row, dict):
            continue
        name = row.get("name") or "Rolle"
        count = row.get("recipient_count")
        parts.append(f"{name} ({count})" if count is not None else name)
    return ", ".join(parts) if parts else "Keine"


def _excluded_summary(excluded):
    if not isinstance(excluded, dict) or not excluded:
        return ""
    return ", ".join(
        f"{EXCLUSION_LABEL_MAP.get(reason, reason)}: {count}"
        for reason, count in excluded.items() if count
    )


def _changes(entry, details):
    changes = details.get("changes") if isinstance(details, dict) else None
    if not isinstance(changes, dict):
        return
    for field, pair in changes.items():
        label = FIELD_LABELS.get(field)
        if not label or not isinstance(pair, dict):
            continue
        entry["changes"].append({
            "label": label,
            "before": _value(pair.get("before")),
            "after": _value(pair.get("after")),
        })


def _entry(audit):
    details = audit.details if isinstance(audit.details, dict) else {}
    action = audit.action
    entry = {
        "title": ACTION_LABELS.get(action, "Vorgang protokolliert"),
        "created_at": audit.created_at,
        "actor_caption": "Durch",
        "actor": f"Konto #{audit.actor_id}",
        "target": "Rundschreiben",
        "target_number": details.get("subject") or "",
        "notes": [],
        "changes": [],
    }
    if action == "circular_created":
        _note(entry, "Betreff", details.get("subject"))
        _note(entry, "Empfängerauswahl", details.get("recipient_mode"))
    elif action == "circular_updated":
        _note(entry, "Betreff", details.get("subject"))
        _changes(entry, details)
    elif action == "circular_confirmed":
        _note(entry, "Betreff", details.get("subject"))
        _note(entry, "Empfängerauswahl", details.get("recipient_mode"))
        _note(entry, "Rollen", _role_summary(details.get("roles")))
        _note(entry, "Empfänger gesamt", details.get("recipient_count"))
        _note(entry, "Ausgeschlossen gesamt", details.get("excluded_total"))
        _note(entry, "Ausschlussgründe", _excluded_summary(details.get("excluded")))
        _note(entry, "Entwurfsrevision", details.get("revision"))
        _note(entry, "Hinweis", "Sofortversand beauftragt; SMTP-Annahme ist keine Zustellbestätigung.")
    if not entry["changes"] and not entry["notes"]:
        _note(entry, "Details", "Keine weiteren Änderungswerte gespeichert.")
    return entry


def entries(audits):
    return [_entry(audit) for audit in audits]


def paginated_entries(request, circular, *, page_param="audit_page", page_size=PAGE_SIZE):
    queryset = circular.audit_events.select_related("actor").order_by("-created_at", "-pk")
    page = Paginator(queryset, page_size).get_page(request.GET.get(page_param))
    return page, entries(list(page))
