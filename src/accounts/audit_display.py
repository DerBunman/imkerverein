"""German presentation of administrative audit events."""
from .permissions import PermissionCode

PERMISSIONS = dict(PermissionCode.choices) | {
    "fees.manage": "Beiträge pflegen (historisch)",
    "fees.approve": "Beiträge freigeben (historisch)",
}
ROLE_LABELS = {
    "name": "Name", "description": "Beschreibung", "office_hint": "Vereinsamt",
    "active": "Aktiv", "codes": "Berechtigungen", "recovery": "Recovery-Administration",
    "can_manage": "Rollen verwalten", "can_assign": "Rechte vergeben", "revoked": "Widerrufen",
}
ROLE_ACTIONS = {
    "role.create": "Rolle angelegt", "role.update": "Rolle geändert",
    "role.archive": "Rolle archiviert", "role.assign": "Rolle zugewiesen",
    "role.revoke": "Rolle entzogen", "permission.assign": "Einzelrecht zugewiesen",
    "permission.revoke": "Einzelrecht entzogen", "authority.set": "Verwaltungsrechte geändert",
    "authority.revoke": "Verwaltungsrechte entzogen", "recovery.bootstrap": "Recovery eingerichtet",
    "member_base.assign": "Automatische Grundrolle zugewiesen",
    "member_base.revoke": "Automatische Grundrolle entzogen",
    "member_base.configure": "Grundrolle konfiguriert",
    "member.lifecycle.revoke_role": "Rolle bei Mitgliedschaftsänderung entzogen",
    "member.lifecycle.revoke_direct": "Einzelrecht bei Mitgliedschaftsänderung entzogen",
    "member.account_locked": "Mitgliedskonto gesperrt",
    "member.account_unlocked": "Mitgliedskonto entsperrt",
}


def value_label(value):
    if value is True:
        return "Ja"
    if value is False:
        return "Nein"
    if value is None or value == "":
        return "Nicht angegeben"
    if isinstance(value, list):
        return ", ".join(str(PERMISSIONS.get(item, item)) for item in value) or "Keine"
    return str(value)


def snapshot_changes(before, after, labels):
    return [
        {"label": label, "before": value_label(before[key]) if key in before else "Nicht vorhanden",
         "after": value_label(after[key]) if key in after else "Nicht vorhanden"}
        for key, label in labels.items()
        if (key in before or key in after) and
        (key not in before or key not in after or before[key] != after[key])
    ]


def _note(entry, label, value):
    if value is not None and value != "":
        entry["notes"].append({"label": label, "value": value_label(value)})


def _role_changes(entry, action, details, role_name):
    if "before" in details or "after" in details:
        entry["changes"] = snapshot_changes(details.get("before") or {}, details.get("after") or {}, ROLE_LABELS)
    if action in {"role.assign", "role.revoke", "member_base.assign", "member_base.revoke",
                  "member.lifecycle.revoke_role"}:
        assigned = action.endswith(".assign")
        entry["changes"].append({
            "label": "Rolle", "before": "Nicht zugewiesen" if assigned else (role_name or "Nicht erfasst"),
            "after": (role_name or "Nicht erfasst") if assigned else "Entzogen",
        })
    if action in {"permission.assign", "permission.revoke", "member.lifecycle.revoke_direct"}:
        permission = details.get("permission")
        label = PERMISSIONS.get(permission, permission) if permission else "Nicht erfasst"
        assigned = action == "permission.assign"
        entry["changes"].append({"label": "Einzelrecht", "before": "Nicht zugewiesen" if assigned else label,
                                 "after": label if assigned else "Entzogen"})


def _role_notes(entry, event, details, role_name):
    action = event.action
    if role_name and not details.get("role_name") and event.role_id:
        _note(entry, "Rollenname", "Heutiger Name; historischer Name nicht gespeichert.")
    if "valid_until" in details:
        _note(entry, "Gültig bis", details["valid_until"] or "Unbefristet")
    if action == "member_base.configure":
        _note(entry, "Bisherige Grundrolle", details.get("previous") or "Keine")
        _note(entry, "Neue Grundrolle", role_name or details.get("selected") or "Keine")
        _note(entry, "Bestehende Konten synchronisieren", details.get("sync_existing"))
        _note(entry, "Zugewiesene Konten", details.get("assigned"))
    for key, label in (("grant_id", "Zuordnung"), ("event", "Auslösender Vorgang"),
                       ("archived_at", "Archiviert am"), ("reason", "Grund")):
        _note(entry, label, details.get(key))
    if action.startswith(("member_base.", "member.lifecycle.")):
        entry["actor_caption"] = "Veranlasst durch"
    if not entry["changes"] and not entry["notes"]:
        _note(entry, "Details", "Keine weiteren Änderungswerte gespeichert.")


def role_entries(events, identities):
    def person(user):
        member = identities.get(user.pk)
        return member.display_name if member else user.email

    result = []
    for event in events:
        details = event.details
        action = event.action
        role_name = details.get("role_name") or (event.role.name if event.role else None)
        entry = {
            "title": ROLE_ACTIONS.get(action, action),
            "actor": person(event.actor), "created_at": event.created_at,
            "target": person(event.target_user) if event.target_user else role_name,
            "target_number": f"Konto #{event.target_user_id}" if event.target_user_id else
                             (f"Rolle #{event.role_id}" if event.role_id else ""),
            "notes": [], "changes": [],
        }
        _role_changes(entry, action, details, role_name)
        _role_notes(entry, event, details, role_name)
        result.append(entry)
    return result
