"""Preview/apply member CSV without storing uploads or implicitly linking accounts."""
import json
from collections import Counter
from dataclasses import asdict, dataclass, field
from uuid import uuid4

from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.utils.crypto import constant_time_compare, salted_hmac

from accounts import policy, role_admin
from accounts.permissions import PermissionCode

from . import audit_history, import_csv, type_admin
from .member_number import next_member_number
from .models import (
    Member,
    MemberChange,
    MemberImportRun,
    Membership,
    MembershipStatusPeriod,
    MembershipType,
)
from .selectors import membership_snapshot

PERMISSION = PermissionCode.MEMBERS_IMPORT
MAX_MEMBERS = 10000
TOKEN_AGE = 15 * 60
SALT = "members.import.preview.v1"
FIELDS = (*import_csv.CONTACT_FIELDS, "first_entry_year", "first_entry_date")
STATUS_LABELS = {
    "pending": "Offen", "active": "Aktiv", "suspended": "Gesperrt",
    "ended": "Ausgetreten", "deceased": "Verstorben",
    "excluded": "Ausgeschlossen", "dissolved": "Aufgelöst",
}


def authorized_actor(request, *, lock=False):
    actor = type_admin.actor_for(request, lock=lock)
    if actor is None or not policy.allows_request(
        request, PERMISSION,
        context=policy.AccessContext(user_id=actor.pk, active_membership=True),
    ):
        raise PermissionDenied
    return actor


def can_import(request):
    try:
        authorized_actor(request)
    except PermissionDenied:
        return False
    return True


def fingerprint(value):
    serialized = json.dumps(value, cls=DjangoJSONEncoder, sort_keys=True, ensure_ascii=False)
    return salted_hmac(SALT, serialized, algorithm="sha256").hexdigest()


def name_key(given, family):
    return given.casefold(), family.casefold()


def normalize(value):
    return (value or "").strip().casefold()


@dataclass
class Row:
    number: int
    values: dict = field(default_factory=dict)
    state: str = "error"
    messages: list = field(default_factory=list)
    target: str = ""
    member_number: str = ""
    changes: dict = field(default_factory=dict)
    type_id: int | None = None
    type_label: str = ""
    status: str = ""
    status_label: str = ""
    effective_from: object = None
    previous: dict = field(default_factory=dict)

    @property
    def display_fields(self):
        return [(import_csv.LABELS[key], value) for key, value in self.values.items()
                if key in import_csv.LABELS and value not in ("", None)]

    @property
    def display_changes(self):
        return [(import_csv.LABELS[key], self.previous[key], value)
                for key, value in self.changes.items()]


@dataclass
class Preview:
    rows: list
    counts: dict
    digest: str
    headers: list
    mapping: list
    ignored_headers: list

    @property
    def blocked(self):
        return self.counts.get("error", 0) > 0 or self.counts.get("conflict", 0) > 0


def lookup_unique(items, value, keys):
    if not value:
        return None
    matches = [item for item in items if any(normalize(getattr(item, key)) == normalize(value) for key in keys)]
    return matches[0] if len(matches) == 1 else None


def _resolve_type(row, kinds, existing, type_value):
    data = row.values
    if type_value:
        kind = lookup_unique(kinds, type_value, ("key", "name"))
        if kind is None:
            raise ValidationError("Mitgliedschaftstyp nicht eindeutig bekannt.")
        if kind.archived_at is not None:
            raise ValidationError("Mitgliedschaftstyp ist archiviert.")
        if existing is None and not kind.is_active:
            raise ValidationError("Mitgliedschaftstyp ist deaktiviert.")
        row.type_id = kind.pk
        row.type_label = kind.name
        if existing is None and not data.get("membership_type"):
            row.messages.append("Mitgliedschaftstyp aus Importstandard übernommen.")


def _resolve_status(row, existing, status_value):
    data = row.values
    if status_value:
        matches = [key for key, label in STATUS_LABELS.items()
                   if normalize(status_value) in {normalize(key), normalize(label)}]
        if len(matches) != 1:
            raise ValidationError("Mitgliedschaftsstatus unbekannt.")
        row.status = matches[0]
        row.status_label = STATUS_LABELS[row.status]
        if existing is None and not data.get("status"):
            row.messages.append("Status aus Importstandard übernommen.")


def _check_domain_history(row, existing, type_value, status_value, day):
    if existing is not None and (type_value or status_value):
        snapshot = membership_snapshot(existing, day)
        if type_value and (
            snapshot["membership"] is None or snapshot["membership"].membership_type_id != row.type_id
        ):
            raise ValidationError("Bestehende Mitgliedschaftshistorie wird nicht per CSV überschrieben.")
        if status_value and (snapshot["status"] is None or snapshot["status"].status != row.status):
            raise ValidationError("Bestehende Statushistorie wird nicht per CSV überschrieben.")


def resolve_domain(row, kinds, existing, default_type, default_status, default_day):
    data = row.values
    type_value, status_value = data.get("membership_type", ""), data.get("status", "")
    day = data.get("effective_from")
    if existing is None:
        # An explicitly confirmed classification date, not a reconstructed entry date.
        day = day or default_day
        type_value = type_value or default_type
        status_value = status_value or default_status
        if not type_value or not status_value or day is None:
            raise ValidationError("Mitgliedschaftstyp, Status und Gültigkeitsdatum für neue Mitglieder wählen.")
    elif type_value or status_value:
        day = day or default_day
        if day is None:
            raise ValidationError("Für Mitgliedschaftstyp oder Status ein genaues Gültigkeitsdatum angeben.")
    row.effective_from = day
    _resolve_type(row, kinds, existing, type_value)
    _resolve_status(row, existing, status_value)
    _check_domain_history(row, existing, type_value, status_value, day)


def _member_indexes(members):
    by_number = {member.member_number: member for member in members}
    by_ref, by_name = {}, {}
    email_counts = Counter()
    for member in members:
        by_name.setdefault(name_key(member.given_names, member.family_name), []).append(member)
        if member.legacy_source and member.legacy_reference:
            by_ref.setdefault((member.legacy_source, member.legacy_reference), []).append(member)
        if member.contact_email:
            email_counts[normalize(member.contact_email)] += 1
    return {"number": by_number, "reference": by_ref, "name": by_name, "email": email_counts}


def _incoming_rows(records, mapping):
    rows = []
    incoming_numbers, incoming_refs, incoming_names, incoming_emails = Counter(), Counter(), Counter(), Counter()
    for number, record in records:
        row = Row(number=number)
        rows.append(row)
        try:
            row.values = import_csv.normalize_row(record, mapping)
        except ValidationError as error:
            row.messages.extend(error.messages)
            continue
        data = row.values
        if data.get("member_number"):
            incoming_numbers[data["member_number"]] += 1
        if data.get("legacy_reference"):
            incoming_refs[data["legacy_reference"]] += 1
        incoming_names[name_key(data["given_names"], data["family_name"])] += 1
        if data.get("contact_email"):
            incoming_emails[normalize(data["contact_email"])] += 1
    return rows, {"number": incoming_numbers, "reference": incoming_refs,
                  "name": incoming_names, "email": incoming_emails}


def _match_member(row, source, indexes, incoming):
    by_number, by_ref, by_name = indexes["number"], indexes["reference"], indexes["name"]
    incoming_numbers, incoming_refs, incoming_names = incoming["number"], incoming["reference"], incoming["name"]
    data = row.values
    stable, reference = data.get("member_number", ""), data.get("legacy_reference", "")
    name = name_key(data["given_names"], data["family_name"])
    refs = by_ref.get((source, reference), []) if reference else []
    names = by_name.get(name, [])
    existing = by_number.get(stable) if stable else None
    if (stable and incoming_numbers[stable] > 1) or (reference and incoming_refs[reference] > 1):
        raise ValidationError("Mitgliedsnummer oder Listenreferenz mehrfach in der CSV.")
    if stable and existing is None:
        raise ValidationError("Mitgliedsnummer nicht im Bestand gefunden. Neue Mitglieder ohne Nummer importieren.")
    if existing is None:
        if len(refs) > 1 or len(names) > 1 or incoming_names[name] > 1:
            raise ValidationError("Mehrdeutige Identität. Stabile Mitgliedsnummer oder getrennte Klärung erforderlich.")
        if refs:
            existing = refs[0]
            if name_key(existing.given_names, existing.family_name) != name:
                raise ValidationError("Listenreferenz stimmt nicht mit dem Namen überein.")
        elif names:
            existing = names[0]
    return existing, refs


def _check_existing(row, existing, source, refs):
    data = row.values
    stable, reference = data.get("member_number", ""), data.get("legacy_reference", "")
    row.target = str(existing.pk)
    row.member_number = existing.member_number
    if existing.archived_at is not None:
        raise ValidationError("Archiviertes Mitglied; Wiederaufnahme separat klären.")
    if reference and (
        (existing.legacy_source, existing.legacy_reference) != (source, reference)
        or any(member.pk != existing.pk for member in refs)
    ):
        raise ValidationError("Listenreferenz abweichend; Identität separat klären.")
    row.previous = {key: getattr(existing, key) for key in FIELDS if key in data}
    row.changes = {key: data[key] for key, value in row.previous.items() if data[key] != value}
    if existing.person_kind == "legal" and any(key in row.changes for key in ("given_names", "family_name")):
        raise ValidationError("Vertretungswechsel separat mit Nachweis klären.")
    if row.changes and not stable:
        raise ValidationError("Möglicher Bestandsdatensatz. Für Änderungen stabile Mitgliedsnummer angeben.")
    if any(key in row.changes for key in ("first_entry_year", "first_entry_date")) and (
        existing.first_entry_year is not None or existing.first_entry_date is not None
    ):
        raise ValidationError("Bestehenden Eintritt separat als historische Korrektur bearbeiten.")


def _inspect_row(row, source, indexes, incoming):
    data = row.values
    row.member_number = data.get("member_number", "")
    email = normalize(data.get("contact_email", ""))
    if not email:
        row.messages.append("Keine E-Mail angegeben; kein Onlinekonto ableitbar.")
    elif incoming["email"][email] > 1 or indexes["email"][email]:
        row.messages.append("E-Mail im Bestand oder in der Datei vorhanden; Kontozuordnung separat prüfen.")
    row.state = "conflict"
    existing, refs = _match_member(row, source, indexes, incoming)
    if existing is not None:
        _check_existing(row, existing, source, refs)
    return existing


def build_preview(upload, delimiter, source, overrides, default_type, default_status, default_day, *, lock=False):
    headers, records, resolved_delimiter = import_csv.read_csv(upload, delimiter)
    mapping = import_csv.resolve_mapping(headers, overrides)
    qs = Member.objects.order_by("pk")
    if lock:
        qs = qs.select_for_update()
    members = list(qs[:MAX_MEMBERS + 1])
    if len(members) > MAX_MEMBERS:
        raise ValidationError("Mitgliederbestand überschreitet das Importlimit.")
    kinds = list(MembershipType.objects.order_by("pk"))
    selected_type = next((kind for kind in kinds if kind.key == default_type and kind.is_active), None)
    if selected_type is None or default_status not in STATUS_LABELS or default_day is None:
        raise ValidationError("Gültigen Importstandard für Mitgliedschaftstyp, Status und Datum wählen.")
    indexes = _member_indexes(members)
    rows, incoming = _incoming_rows(records, mapping)
    for row in rows:
        if not row.values:
            continue
        try:
            existing = _inspect_row(row, source, indexes, incoming)
            resolve_domain(row, kinds, existing, default_type, default_status, default_day)
        except ValidationError as error:
            row.state = "conflict"
            row.messages.extend(error.messages)
            continue
        row.state = ("update" if row.changes else "unchanged") if existing is not None else "new"

    # Distinct CSV rows must never target the same record, even via different identifiers.
    targets = Counter(row.target for row in rows if row.target)
    for row in rows:
        if row.target and targets[row.target] > 1:
            row.state = "conflict"
            row.messages.append("Mehrere Zeilen beziehen sich auf dasselbe Mitglied.")

    counts = dict(Counter(row.state for row in rows))
    # Bind the entire relevant database snapshot, including account links and archived state.
    state = [
        {"id": member.pk, "number": member.member_number, "user": member.user_id,
         "source": member.legacy_source, "reference": member.legacy_reference,
         "archived": member.archived_at, **{key: getattr(member, key) for key in FIELDS}}
        for member in members
    ]
    digest = fingerprint({
        "headers": headers, "records": records, "delimiter": resolved_delimiter,
        "source": source, "mapping": mapping, "state": state,
        "defaults": [default_type, default_status, default_day],
        "types": [(kind.pk, kind.key, kind.name, kind.is_active) for kind in kinds],
        "rows": [asdict(row) for row in rows],
    })
    return Preview(rows, counts, digest, headers,
                   [(import_csv.LABELS[key], headers[index]) for key, index in mapping.items()],
                   [header for index, header in enumerate(headers) if index not in mapping.values()])


def issue_token(request, preview):
    actor = authorized_actor(request)
    return signing.dumps({
        "actor": actor.pk,
        "session": fingerprint(request.session.session_key),
        "digest": preview.digest,
    }, salt=SALT)


def verify_token(request, actor, token, preview):
    try:
        value = signing.loads(token, salt=SALT, max_age=TOKEN_AGE)
    except signing.BadSignature as error:
        raise ValidationError("Vorschau fehlt, ist abgelaufen oder ungültig. Bitte neu prüfen.") from error
    if (
        not isinstance(value, dict) or value.get("actor") != actor.pk
        or not constant_time_compare(str(value.get("session", "")), fingerprint(request.session.session_key))
        or not constant_time_compare(str(value.get("digest", "")), preview.digest)
    ):
        raise ValidationError("Datei oder Bestand wurde geändert. Bitte eine neue Vorschau erstellen.")


def _create_import_member(row, actor, source):
    values = {key: row.values[key] for key in FIELDS if key in row.values}
    identity = uuid4()
    member = Member.objects.create(
        id=identity, member_number=next_member_number(),
        legacy_source=source if row.values.get("legacy_reference") else "",
        legacy_reference=row.values.get("legacy_reference", ""),
        **values,
    )
    if row.type_id is not None:
        Membership.objects.create(member=member, membership_type_id=row.type_id,
                                  valid_from=row.effective_from, recorded_by=actor)
    if row.status:
        MembershipStatusPeriod.objects.create(member=member, status=row.status,
                                               valid_from=row.effective_from, recorded_by=actor)
    MemberChange.objects.create(member=member, actor=actor, action="import_create", details={
        "type": row.type_id, "type_name": row.type_label, "status": row.status,
        "date": row.effective_from.isoformat(),
    })
    return {"member": str(member.pk), "action": "create", "type": row.type_id,
                  "status": row.status, "effective_from": row.effective_from.isoformat()}


def _update_import_member(row, actor):
    member = Member.objects.get(pk=row.target)
    if "contact_email" in row.changes:
        from . import member_invites

        if member.user_id:
            raise ValidationError("E-Mail eines gebundenen Kontos nur über den gesicherten Kontowechsel ändern.")
        member_invites.revoke_pending(member)
    changes = audit_history.field_changes(member, row.changes, row.changes)
    for key, value in row.changes.items():
        setattr(member, key, value)
    member.save(update_fields=list(row.changes))
    MemberChange.objects.create(member=member, actor=actor, action="import_update", details={
        "fields": sorted(row.changes), "changes": changes,
    })
    return {"member": str(member.pk), "action": "update", "fields": sorted(row.changes)}


@transaction.atomic
def apply_import(request, upload, delimiter, source, overrides, default_type, default_status, default_day,
                 token, selected_updates):
    # Serialize with role changes and membership-type administration. Future member
    # writers must use the same control lock before writing member identity/history.
    role_admin.lock_control()
    actor = authorized_actor(request, lock=True)
    preview = build_preview(upload, delimiter, source, overrides, default_type, default_status, default_day, lock=True)
    verify_token(request, actor, token, preview)
    if preview.blocked:
        raise ValidationError("Konflikte und Fehler vor dem Import korrigieren.")
    update_rows = {row.number for row in preview.rows if row.state == "update"}
    if not selected_updates <= update_rows:
        raise ValidationError("Ungültige Auswahl für bestehende Mitglieder.")
    counts = Counter()
    audit = []
    for row in preview.rows:
        if row.state == "new":
            audit.append(_create_import_member(row, actor, source))
            counts["created"] += 1
        elif row.state == "update" and row.number in selected_updates:
            audit.append(_update_import_member(row, actor))
            counts["updated"] += 1
        elif row.state == "update":
            counts["skipped"] += 1
        elif row.state == "unchanged":
            counts["unchanged"] += 1
    return MemberImportRun.objects.create(
        actor=actor, created_count=counts["created"], updated_count=counts["updated"],
        unchanged_count=counts["unchanged"], skipped_count=counts["skipped"], changes=audit,
    )
