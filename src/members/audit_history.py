"""Allowlisted member audit deltas and German presentation."""
from datetime import date

from . import import_csv
from .models import PERSON_KINDS, MemberLifecycleEvent, MembershipStatusPeriod

FIELD_LABELS = {
    **import_csv.LABELS,
    "birth_date": "Geburtsdatum",
    "first_entry_date": "Ersteintritt",
    "first_entry_year": "Eintrittsjahr",
}
STATUS_LABELS = dict(MembershipStatusPeriod._meta.get_field("status").choices)
KIND_LABELS = dict(PERSON_KINDS)
ACTION_LABELS = {
    "contact": "Stammdaten geändert",
    "import_update": "Stammdaten durch CSV-Import geändert",
    "import_create": "Mitglied durch CSV-Import angelegt",
    "admission": "Onlineantrag angenommen",
    "manual_admission": "Manuelle Aufnahme",
    "person_classified": "Personenart zugeordnet",
    "invitation": "Kontoeinladung beauftragt",
    "login_reminder": "Anmeldeerinnerung beauftragt",
    "account_activation": "Onlinekonto aktiviert",
    "email_changed": "Login- und Kontakt-E-Mail bestätigt geändert",
    "account_locked": "Onlinekonto gesperrt",
    "account_unlocked": "Onlinekonto entsperrt",
    "lifecycle": "Mitgliedschaft geändert",
    "lifecycle_access_revoked": "Mitgliedschaftsgebundene Zugriffe entzogen",
}


def stored_value(value):
    return value.isoformat() if isinstance(value, date) else value


def field_changes(member, values, fields):
    return {
        field: {"before": stored_value(getattr(member, field)), "after": stored_value(values[field])}
        for field in sorted(fields)
        if field in FIELD_LABELS and getattr(member, field) != values[field]
    }


def display_value(value):
    if value is None or value == "":
        return "Nicht angegeben"
    return str(value)


def actor_labels(request, actors, *, reveal_account=False, display_scopes=None):
    from . import member_admin

    if not actors:
        return {}
    # Only the explicitly shared GET/HEAD detail presentation may reuse the
    # freshly checked visibility projection. Other callers keep their own checks.
    if display_scopes is not None and request.method in {"GET", "HEAD"}:
        visible = member_admin.visible_from_scopes(
            display_scopes[member_admin.READ], display_scopes[member_admin.MANAGE],
        )
    else:
        visible = member_admin.visible(request)
    identities = {member.user_id: member.display_name for member in visible.filter(user_id__in=actors)}
    return {
        key: identities.get(key) or (
            actor.email if reveal_account or request.user.pk == key else f"Konto #{key}"
        )
        for key, actor in actors.items()
    }


def member_entries(member, events, labels, *, editable, account_read, lifecycle_by_id):
    entries = []
    for event in events:
        details = event.details
        title = ACTION_LABELS.get(event.action, f"Vorgang: {event.action}")
        entry = {
            "title": title, "created_at": event.created_at,
            "actor": labels[event.actor_id], "target": member.display_name,
            "target_number": member.member_number, "notes": [], "changes": [],
        }
        notes, changes = entry["notes"], entry["changes"]

        def note(label, value):
            if value is not None and value != "":
                notes.append({"label": label, "value": display_value(value)})

        def delta(label, before, after):
            changes.append({"label": label, "before": display_value(before), "after": display_value(after)})

        if event.action in {"contact", "import_update"}:
            fields = details.get("fields", [])
            recorded = details.get("changes", {})
            for field in fields:
                if field not in FIELD_LABELS:
                    continue
                if editable and field in recorded:
                    delta(FIELD_LABELS[field], recorded[field]["before"], recorded[field]["after"])
                else:
                    note("Geändertes Feld", FIELD_LABELS[field])
            if not recorded:
                note("Historische Daten", "Vorher-/Nachher-Werte wurden damals nicht gespeichert.")
            elif not editable:
                note("Details", "Historische Stammdatenwerte sind nur mit Verwaltungsrecht sichtbar.")
        elif event.action in {"admission", "manual_admission", "import_create"}:
            note("Mitgliedschaftstyp", details.get("type_name"))
            note("Eintritt / gültig ab", details.get("date"))
            status = details.get("status")
            if status:
                note("Status", STATUS_LABELS.get(status, status))
            if editable:
                decision = getattr(member, "admission_decision", None) if event.action == "admission" else None
                note("Beschlussdatum", details.get("decision_date") or (decision.decision_date if decision else None))
                note("Beschlussnachweis", details.get("resolution_reference") or (decision.resolution_reference if decision else None))
                note("Antrag", details.get("paper_reference"))
                note("Vertretung", details.get("representation_reference") or (decision.representation_reference if decision else None))
            if not details.get("type_name") and details.get("type") is not None:
                note("Historische Typ-ID", details["type"])
        elif event.action == "person_classified":
            delta("Personenart", KIND_LABELS.get(details.get("previous"), details.get("previous")),
                  KIND_LABELS.get(details.get("kind"), details.get("kind")))
            if editable:
                note("Organisation", details.get("organization_name"))
                note("Nachweis", details.get("reference"))
                note("Vertretung", details.get("representation_reference"))
        elif event.action == "lifecycle":
            lifecycle = lifecycle_by_id.get(details.get("event"))
            entry["title"] = dict(MemberLifecycleEvent.Kind.choices).get(details.get("kind"), title)
            note("Wirksam ab", details.get("date"))
            if lifecycle:
                note("Kündigung eingegangen", lifecycle.notice_date)
                note("Verarbeitung", "Fehleintrag – korrigiert" if lifecycle.corrected else
                     ("Verarbeitet" if lifecycle.processed_at else "Vorgemerkt"))
                if editable:
                    note("Nachweis", lifecycle.reference)
            if "old_type_name" in details and "new_type_name" in details:
                delta("Mitgliedschaftstyp", details["old_type_name"], details["new_type_name"])
            elif "new_type_name" in details:
                note("Mitgliedschaftstyp", details["new_type_name"])
            if "old_status" in details and "new_status" in details:
                delta("Mitgliedschaftsstatus", STATUS_LABELS.get(details["old_status"], details["old_status"]),
                      STATUS_LABELS.get(details["new_status"], details["new_status"]))
            if details.get("kind") == "resign_correct":
                note("Ergebnis", "Irrtümlich vorgemerktes Ende aufgehoben; keine Konto- oder Rechteänderung.")
            if details.get("corrected_kind"):
                note("Korrigierte Aktion", dict(MemberLifecycleEvent.Kind.choices).get(details["corrected_kind"],
                                                                                   details["corrected_kind"]))
            if "corrected_event" in details:
                note("Korrigierter Vorgang", f"#{details['corrected_event']}")
            if account_read and "account_reactivated" in details:
                note("Onlinekonto", "Entsperrt" if details["account_reactivated"] else "Nicht entsperrt")
        elif event.action in {"account_locked", "account_unlocked"}:
            delta("Onlinekonto", "Aktiv" if event.action == "account_locked" else "Gesperrt",
                  "Gesperrt" if event.action == "account_locked" else "Aktiv")
            note("Grund", details.get("reason"))
        elif event.action == "lifecycle_access_revoked":
            entry["actor_caption"] = "Veranlasst durch"
            note("Zugehöriger Vorgang", f"#{details['event']}" if details.get("event") else None)
            if "active" in details and "was_active" in details:
                delta("Onlinekonto", "Aktiv" if details["was_active"] else "Gesperrt",
                      "Aktiv" if details["active"] else "Gesperrt")
            note("Entzogene Rollen (Anzahl)", details.get("revoked_roles"))
            note("Entzogene Einzelrechte (Anzahl)", details.get("revoked_permissions"))
            if details.get("account_deactivation_blocked"):
                note("Kontosperre", "Nicht durchgeführt: geschützte technische Verwaltung.")
            note("Sitzungen", "Widerrufen" if "revoked_epoch" in details else None)
        elif event.action == "email_changed":
            note("Geänderte Felder", "Login- und Kontakt-E-Mail")
            note("Ergebnis", "Neue Adresse verifiziert; bisherige Sitzungen widerrufen")
            note("Datenschutz", "Alte Login-Adresse wird nicht im Audit gespeichert.")
        elif event.action == "account_activation":
            if not details.get("activated_by_member"):
                entry["actor_caption"] = "Einladung ausgestellt durch"
                note("Historische Daten", "Der Aktivierungsvorgang wurde damals dem Einladenden zugeordnet.")
            note("Onlinekonto", "Aktivierung abgeschlossen")
        elif event.action == "invitation":
            note("Gültig bis", details.get("expires_at"))
            note("Vorherige Einladungen widerrufen", details.get("revoked_count"))
            note("Versand", "Beauftragt; keine Zustellbestätigung")
        elif event.action == "login_reminder":
            note("Versand", "Beauftragt; keine Zustellbestätigung")
        entries.append(entry)
    return entries
