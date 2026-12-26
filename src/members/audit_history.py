"""Allowlisted member audit deltas and German presentation."""
from datetime import date

from django.db.models import Case, IntegerField, Q, Value, When
from django.db.models.fields.json import KeyTextTransform, KeyTransform
from django.db.models.functions import Cast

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
    "colony_report": "Völkermeldung erfasst",
    "profile_request": "Stammdatenänderung beantragt",
    "profile_request_approved": "Änderungswunsch genehmigt",
    "profile_request_rejected": "Änderungswunsch abgelehnt",
    "profile_request_withdrawn": "Änderungswunsch zurückgezogen",
    "import_update": "Stammdaten durch CSV-Import geändert",
    "import_create": "Mitglied durch CSV-Import angelegt",
    "admission": "Onlineantrag angenommen",
    "manual_admission": "Manuelle Aufnahme",
    "person_classified": "Personenart zugeordnet",
    "first_entry_corrected": "Ersteintritt korrigiert",
    "invitation": "Kontoeinladung beauftragt",
    "login_reminder": "Anmeldeerinnerung beauftragt",
    "account_activation": "Onlinekonto aktiviert",
    "email_changed": "Login- und Kontakt-E-Mail bestätigt geändert",
    "account_locked": "Onlinekonto gesperrt",
    "account_unlocked": "Onlinekonto entsperrt",
    "rights_suspended": "Mitgliedsrechte ruhen lassen",
    "rights_restored": "Ruhen der Mitgliedsrechte aufgehoben",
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


EARLIER_HISTORY_ACTIONS = frozenset({"admission", "manual_admission", "import_create", "first_entry_corrected"})
EARLIER_HISTORY_FIELDS = frozenset({"first_entry_date", "first_entry_year"})


def _parse_iso_date(value):
    if not isinstance(value, str) or len(value) < 10:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _parse_year_date(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        year = value
    elif isinstance(value, str) and value.strip().isdigit():
        year = int(value.strip())
    else:
        return None
    return date(year, 1, 1) if 1 <= year <= 9999 else None


def _historical_value_hidden(value, date_hidden):
    day = _parse_iso_date(value) or _parse_year_date(value)
    if day is None:
        # A year-only or incomplete value must never fall back to the capture date.
        return True
    return bool(date_hidden(day))


def _historical_field_hidden(field, change, date_hidden):
    if field not in EARLIER_HISTORY_FIELDS:
        return False
    if isinstance(change, dict):
        values = [value for value in (change.get("before"), change.get("after"))
                  if value not in (None, "")]
    else:
        values = [change] if change not in (None, "") else []
    return not values or any(_historical_value_hidden(value, date_hidden) for value in values)


def _redact_historical_fields(details, date_hidden):
    """Filter historical fields individually and return (sanitized_details, hide_entry)."""
    if date_hidden is None:
        return details, False
    fields = list(details.get("fields") or [])
    changes = dict(details.get("changes") or {})
    kept_fields = []
    kept_changes = {}
    for field in fields:
        change = changes.get(field)
        if _historical_field_hidden(field, change, date_hidden):
            continue
        kept_fields.append(field)
        if field in changes:
            kept_changes[field] = changes[field]
    for field, change in changes.items():
        if field in kept_fields or _historical_field_hidden(field, change, date_hidden):
            continue
        kept_fields.append(field)
        kept_changes[field] = change
    sanitized = dict(details)
    sanitized["fields"] = kept_fields
    sanitized["changes"] = kept_changes
    if "period_changes" in details:
        kept_periods = {}
        for key, value in (details.get("period_changes") or {}).items():
            if key in {"membership_start", "status_start"} and isinstance(value, dict):
                if any(_historical_value_hidden(value.get(part), date_hidden)
                       for part in ("before", "after") if value.get(part) not in (None, "")):
                    continue
            elif key in {"historical_membership", "historical_status"} and isinstance(value, dict):
                if any(_historical_value_hidden(value.get(part), date_hidden)
                       for part in ("from", "until") if value.get(part) not in (None, "")):
                    continue
            kept_periods[key] = value
        sanitized["period_changes"] = kept_periods
        hide_entry = not kept_fields and not kept_periods
    else:
        hide_entry = not kept_fields
    return sanitized, hide_entry


ISO_DATE_PATTERN = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"
YEAR_PATTERN = r"^[0-9]{1,4}$"
HISTORY_DATE_PATHS = (
    ("changes", "first_entry_date", "before"),
    ("changes", "first_entry_date", "after"),
    ("period_changes", "membership_start", "before"),
    ("period_changes", "membership_start", "after"),
    ("period_changes", "status_start", "before"),
    ("period_changes", "status_start", "after"),
    ("period_changes", "historical_membership", "from"),
    ("period_changes", "historical_membership", "until"),
    ("period_changes", "historical_status", "from"),
    ("period_changes", "historical_status", "until"),
)
HISTORY_YEAR_PATHS = (
    ("changes", "first_entry_year", "before"),
    ("changes", "first_entry_year", "after"),
)


def _json_text_path(*parts):
    expression = "details"
    for part in parts[:-1]:
        expression = KeyTransform(part, expression)
    return KeyTextTransform(parts[-1], expression)


def _history_alias(parts):
    return "_history_" + "_".join(parts)


def filter_historical_audit(queryset, cutoff):
    """Exclude pure old-entry correction/import rows in SQL before pagination.

    Mixed rows with at least one still-visible field stay in the queryset and are
    redacted field-wise by ``member_entries``. Whole old lifecycle/admission rows
    are already excluded by the caller; this function handles sanitizable
    ``first_entry_corrected``/``import_update`` events.
    """
    if cutoff is None:
        return queryset
    cutoff_iso = cutoff.isoformat()
    text_annotations = {
        _history_alias(parts): _json_text_path(*parts)
        for parts in (*HISTORY_DATE_PATHS, *HISTORY_YEAR_PATHS)
    }
    queryset = queryset.annotate(**text_annotations)
    year_annotations = {
        _history_alias(parts) + "_int": Case(
            When(**{_history_alias(parts) + "__regex": YEAR_PATTERN,
                    "then": Cast(_history_alias(parts), IntegerField())}),
            default=Value(None), output_field=IntegerField(),
        )
        for parts in HISTORY_YEAR_PATHS
    }
    queryset = queryset.annotate(**year_annotations)

    def nonempty(alias):
        return Q(**{f"{alias}__isnull": False}) & ~Q(**{alias: ""})

    def date_visible_value(alias):
        return nonempty(alias) & Q(**{
            f"{alias}__regex": ISO_DATE_PATTERN,
            f"{alias}__gt": cutoff_iso,
        })

    def year_visible_value(text_alias):
        alias = text_alias + "_int"
        return nonempty(text_alias) & Q(**{f"{alias}__isnull": False}) & Q(**{f"{alias}__gt": cutoff.year})

    def pair_visible(first_alias, second_alias, visible_fn):
        first_nonempty = nonempty(first_alias)
        second_nonempty = nonempty(second_alias)
        return (
            (visible_fn(first_alias) | ~first_nonempty)
            & (visible_fn(second_alias) | ~second_nonempty)
            & (first_nonempty | second_nonempty)
        )

    date_pairs = (
        (("changes", "first_entry_date", "before"), ("changes", "first_entry_date", "after")),
        (("period_changes", "membership_start", "before"), ("period_changes", "membership_start", "after")),
        (("period_changes", "status_start", "before"), ("period_changes", "status_start", "after")),
        (("period_changes", "historical_membership", "from"), ("period_changes", "historical_membership", "until")),
        (("period_changes", "historical_status", "from"), ("period_changes", "historical_status", "until")),
    )
    year_pair = (
        _history_alias(("changes", "first_entry_year", "before")),
        _history_alias(("changes", "first_entry_year", "after")),
    )
    visible_conditions = [
        pair_visible(_history_alias(first), _history_alias(second), date_visible_value)
        for first, second in date_pairs
    ]
    visible_conditions.append(pair_visible(year_pair[0], year_pair[1], year_visible_value))
    visible_history = visible_conditions[0]
    for condition in visible_conditions[1:]:
        visible_history |= condition
    old_field_only = (
        Q(action__in=("first_entry_corrected", "import_update"))
        & Q(details__has_key="fields")
        & Q(details__fields__contained_by=sorted(EARLIER_HISTORY_FIELDS))
    )
    return queryset.exclude(old_field_only & ~visible_history)


def earlier_history_hidden(event, cutoff=None, *, hidden_lifecycle_ids=(), date_hidden=None):
    """Whether a regular audit entry exposes earlier membership history after its display window."""
    if cutoff is None and date_hidden is None:
        return False
    details = event.details or {}

    def hidden_day(day):
        if day is None:
            return cutoff is not None
        if date_hidden is not None:
            return bool(date_hidden(day))
        return day <= cutoff

    fallback = event.created_at.date() if event.created_at else None
    if event.action in {"first_entry_corrected", "import_update"}:
        if event.action == "import_update":
            fields = set(details.get("fields") or ()) | set((details.get("changes") or {}).keys())
            if not (fields & EARLIER_HISTORY_FIELDS):
                return False
        _, hide_entry = _redact_historical_fields(details, hidden_day)
        return hide_entry
    if event.action in {"admission", "manual_admission", "import_create"}:
        day = _parse_iso_date(details.get("date"))
        return hidden_day(day if day is not None else fallback)
    if event.action == "lifecycle":
        day = _parse_iso_date(details.get("date"))
        return hidden_day(day if day is not None else fallback)
    if event.action == "lifecycle_access_revoked":
        return details.get("event") in hidden_lifecycle_ids
    return False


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


def _note(entry, label, value):
    if value is not None and value != "":
        entry["notes"].append({"label": label, "value": display_value(value)})


def _delta(entry, label, before, after):
    entry["changes"].append({"label": label, "before": display_value(before), "after": display_value(after)})


def _contact_changes(entry, details, editable):
    fields = details.get("fields", [])
    recorded = details.get("changes", {})
    for field in fields:
        if field not in FIELD_LABELS:
            continue
        if editable and field in recorded:
            _delta(entry, FIELD_LABELS[field], recorded[field]["before"], recorded[field]["after"])
        else:
            _note(entry, "Geändertes Feld", FIELD_LABELS[field])
    if not recorded:
        _note(entry, "Historische Daten", "Vorher-/Nachher-Werte wurden damals nicht gespeichert.")
    elif not editable:
        _note(entry, "Details", "Historische Stammdatenwerte sind nur mit Verwaltungsrecht sichtbar.")


def _admission_notes(entry, member, event, editable):
    details = event.details
    _note(entry, "Mitgliedschaftstyp", details.get("type_name"))
    _note(entry, "Eintritt / gültig ab", details.get("date"))
    status = details.get("status")
    if status:
        _note(entry, "Status", STATUS_LABELS.get(status, status))
    if "late_entry_exception" in details:
        late = bool(details["late_entry_exception"])
        _note(entry, "Später Eintritt (nach 30.09.)",
              "Ausdrücklich als Ausnahme bestätigt" if late else "Nicht erforderlich")
        if late:
            _note(entry, "Begründung der Ausnahme", details.get("late_entry_reason") or "Nicht dokumentiert")
    if editable:
        decision = getattr(member, "admission_decision", None) if event.action == "admission" else None
        _note(entry, "Beschlussdatum", details.get("decision_date") or (decision.decision_date if decision else None))
        _note(entry, "Beschlussnachweis", details.get("resolution_reference") or (decision.resolution_reference if decision else None))
        _note(entry, "Antrag", details.get("paper_reference"))
        _note(entry, "Vertretung", details.get("representation_reference") or (decision.representation_reference if decision else None))
    if not details.get("type_name") and details.get("type") is not None:
        _note(entry, "Historische Typ-ID", details["type"])


def _classification(entry, details, editable):
    _delta(entry, "Personenart", KIND_LABELS.get(details.get("previous"), details.get("previous")),
          KIND_LABELS.get(details.get("kind"), details.get("kind")))
    if editable:
        _note(entry, "Organisation", details.get("organization_name"))
        _note(entry, "Nachweis", details.get("reference"))
        _note(entry, "Vertretung", details.get("representation_reference"))


def _lifecycle_changes(entry, details, lifecycle_by_id, *, editable, account_read):
    lifecycle = lifecycle_by_id.get(details.get("event"))
    entry["title"] = dict(MemberLifecycleEvent.Kind.choices).get(details.get("kind"), entry["title"])
    _note(entry, "Wirksam ab", details.get("date"))
    if lifecycle:
        _note(entry, "Kündigung eingegangen", lifecycle.notice_date)
        _note(entry, "Verarbeitung", "Fehleintrag – korrigiert" if lifecycle.corrected else
             ("Verarbeitet" if lifecycle.processed_at else "Vorgemerkt"))
        if editable:
            _note(entry, "Nachweis", lifecycle.reference)
    if "old_type_name" in details and "new_type_name" in details:
        _delta(entry, "Mitgliedschaftstyp", details["old_type_name"], details["new_type_name"])
    elif "new_type_name" in details:
        _note(entry, "Mitgliedschaftstyp", details["new_type_name"])
    if "old_status" in details and "new_status" in details:
        _delta(entry, "Mitgliedschaftsstatus", STATUS_LABELS.get(details["old_status"], details["old_status"]),
              STATUS_LABELS.get(details["new_status"], details["new_status"]))
    if details.get("kind") == "rejoin" and "late_entry_exception" in details:
        late = bool(details["late_entry_exception"])
        _note(entry, "Später Eintritt (nach 30.09.)",
              "Ausdrücklich als Ausnahme bestätigt" if late else "Nicht erforderlich")
        if late:
            _note(entry, "Begründung der Ausnahme", details.get("late_entry_reason") or "Nicht dokumentiert")
    if details.get("kind") == "resign_correct":
        _note(entry, "Ergebnis", "Irrtümlich vorgemerktes Ende aufgehoben; keine Konto- oder Rechteänderung.")
    if details.get("corrected_kind"):
        _note(entry, "Korrigierte Aktion", dict(MemberLifecycleEvent.Kind.choices).get(details["corrected_kind"],
                                                                           details["corrected_kind"]))
    if "corrected_event" in details:
        _note(entry, "Korrigierter Vorgang", f"#{details['corrected_event']}")
    if account_read and "account_reactivated" in details:
        _note(entry, "Onlinekonto", "Entsperrt" if details["account_reactivated"] else "Nicht entsperrt")


def _revoked_access(entry, details):
    entry["actor_caption"] = "Veranlasst durch"
    _note(entry, "Zugehöriger Vorgang", f"#{details['event']}" if details.get("event") else None)
    if "active" in details and "was_active" in details:
        _delta(entry, "Onlinekonto", "Aktiv" if details["was_active"] else "Gesperrt",
              "Aktiv" if details["active"] else "Gesperrt")
    _note(entry, "Entzogene Rollen (Anzahl)", details.get("revoked_roles"))
    _note(entry, "Entzogene Einzelrechte (Anzahl)", details.get("revoked_permissions"))
    if details.get("account_deactivation_blocked"):
        _note(entry, "Kontosperre", "Nicht durchgeführt: geschützte technische Verwaltung.")
    _note(entry, "Sitzungen", "Widerrufen" if "revoked_epoch" in details else None)


def _account_changes(entry, event):
    details = event.details
    if event.action in {"account_locked", "account_unlocked"}:
        _delta(entry, "Onlinekonto", "Aktiv" if event.action == "account_locked" else "Gesperrt",
              "Gesperrt" if event.action == "account_locked" else "Aktiv")
        _note(entry, "Grund", details.get("reason"))
    elif event.action == "email_changed":
        _note(entry, "Geänderte Felder", "Login- und Kontakt-E-Mail")
        _note(entry, "Ergebnis", "Neue Adresse verifiziert; bisherige Sitzungen widerrufen")
        _note(entry, "Datenschutz", "Alte Login-Adresse wird nicht im Audit gespeichert.")
    elif event.action == "account_activation":
        if not details.get("activated_by_member"):
            entry["actor_caption"] = "Einladung ausgestellt durch"
            _note(entry, "Historische Daten", "Der Aktivierungsvorgang wurde damals dem Einladenden zugeordnet.")
        _note(entry, "Onlinekonto", "Aktivierung abgeschlossen")
    elif event.action == "invitation":
        _note(entry, "Gültig bis", details.get("expires_at"))
        _note(entry, "Vorherige Einladungen widerrufen", details.get("revoked_count"))
        _note(entry, "Versand", "Beauftragt; keine Zustellbestätigung")
    elif event.action == "login_reminder":
        _note(entry, "Versand", "Beauftragt; keine Zustellbestätigung")


def member_entries(member, events, labels, *, editable, account_read, lifecycle_by_id, date_hidden=None):
    entries = []
    for event in events:
        details = event.details or {}
        if date_hidden is not None:
            if event.action in {"first_entry_corrected", "import_update"}:
                details, hide_entry = _redact_historical_fields(details, date_hidden)
                if hide_entry:
                    continue
            elif event.action in {"admission", "manual_admission", "import_create", "lifecycle"}:
                day = _parse_iso_date(details.get("date"))
                if day is None:
                    day = event.created_at.date() if event.created_at else None
                if date_hidden(day):
                    continue
        title = ACTION_LABELS.get(event.action, f"Vorgang: {event.action}")
        entry = {
            "title": title, "created_at": event.created_at,
            "actor": labels[event.actor_id], "target": member.display_name,
            "target_number": member.member_number, "notes": [], "changes": [],
        }
        if event.action in {"contact", "import_update"}:
            _contact_changes(entry, details, editable)
            if details.get("source") == "self_service":
                _note(entry, "Herkunft", "Mitglied hat eigene Kontaktdaten bearbeitet")
        elif event.action == "first_entry_corrected":
            if details.get("fields"):
                _contact_changes(entry, details, editable)
            for field, label in (("membership_start", "Mitgliedschaft gültig ab"), ("status_start", "Status gültig ab")):
                change = details.get("period_changes", {}).get(field)
                if change:
                    _delta(entry, label, change["before"], change["after"])
            historical = details.get("period_changes", {})
            for field, label in (("historical_membership", "Historische Typzuordnung ergänzt"),
                                 ("historical_status", "Historischer aktiver Status ergänzt")):
                period = historical.get(field)
                if period:
                    _note(entry, label, f"{period['from']} bis {period['until']} (Ende exklusiv)")
                    if period.get("type"):
                        _note(entry, "Damals geltender Typ", period["type"])
            if editable:
                _note(entry, "Grund / Nachweis", details.get("reason"))
        elif event.action == "colony_report":
            _note(entry, "Meldejahr", details.get("year"))
            _note(entry, "Stichtag", details.get("reference_date"))
            _note(entry, "Revision", details.get("revision"))
            _delta(entry, "Völkerzahl", details.get("before"), details.get("after"))
            _note(entry, "Herkunft", "Verwaltung" if details.get("source") == "administration" else "Mitglied")
            if details.get("late_report_exception"):
                _note(entry, "Späte Neuaufnahme/Erhöhung (nach 30.09. bzw. Meldefrist)",
                      "Ausdrücklich als Ausnahme bestätigt")
                _note(entry, "Begründung der Ausnahme", details.get("late_report_reason") or "Nicht dokumentiert")
            elif details.get("late_report_increase") is False and (
                details.get("late_report_after_cutoff") or details.get("late_report_after_deadline")
            ):
                _note(entry, "Interne 30.09.-Warnregel (Neuaufnahme/Erhöhung)",
                      "Nicht betroffen (keine Neuaufnahme/Erhöhung)")
            if editable:
                _note(entry, "Grund", details.get("reason"))
        elif event.action in {"profile_request", "profile_request_approved", "profile_request_rejected",
                              "profile_request_withdrawn"}:
            if event.action == "profile_request_approved":
                _contact_changes(entry, details, editable)
            else:
                for field in details.get("fields", []):
                    if field in FIELD_LABELS:
                        _note(entry, "Beantragtes Feld", FIELD_LABELS[field])
            _note(entry, "Änderungswunsch", details.get("request"))
            if editable:
                _note(entry, "Begründung", details.get("reason"))
        elif event.action in {"admission", "manual_admission", "import_create"}:
            _admission_notes(entry, member, event, editable)
        elif event.action == "person_classified":
            _classification(entry, details, editable)
        elif event.action == "lifecycle":
            _lifecycle_changes(entry, details, lifecycle_by_id, editable=editable, account_read=account_read)
        elif event.action == "lifecycle_access_revoked":
            _revoked_access(entry, details)
        elif event.action in {"rights_suspended", "rights_restored"}:
            before = details.get("before")
            after = details.get("after")
            if before is None or after is None:
                before, after = event.action == "rights_restored", event.action == "rights_suspended"
            _delta(entry, "Mitgliedsrechte", "Aktiv" if not before else "Ruhend",
                   "Aktiv" if not after else "Ruhend")
            if editable:
                _note(entry, "Grund", details.get("reason"))
        else:
            _account_changes(entry, event)
        entries.append(entry)
    return entries
