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
    if type_value:
        kind = lookup_unique(kinds, type_value, ("key", "name"))
        if kind is None:
            raise ValidationError("Mitgliedschaftstyp nicht eindeutig bekannt.")
        if existing is None and not kind.is_active:
            raise ValidationError("Mitgliedschaftstyp ist deaktiviert.")
        row.type_id = kind.pk
        row.type_label = kind.name
        if existing is None and not data.get("membership_type"):
            row.messages.append("Mitgliedschaftstyp aus Importstandard übernommen.")
    if status_value:
        matches = [key for key, label in STATUS_LABELS.items()
                   if normalize(status_value) in {normalize(key), normalize(label)}]
        if len(matches) != 1:
            raise ValidationError("Mitgliedschaftsstatus unbekannt.")
        row.status = matches[0]
        row.status_label = STATUS_LABELS[row.status]
        if existing is None and not data.get("status"):
            row.messages.append("Status aus Importstandard übernommen.")
    if existing is not None and (type_value or status_value):
        snapshot = membership_snapshot(existing, day)
        if type_value and (
            snapshot["membership"] is None or snapshot["membership"].membership_type_id != row.type_id
        ):
            raise ValidationError("Bestehende Mitgliedschaftshistorie wird nicht per CSV überschrieben.")
        if status_value and (snapshot["status"] is None or snapshot["status"].status != row.status):
            raise ValidationError("Bestehende Statushistorie wird nicht per CSV überschrieben.")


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
    by_number = {member.member_number: member for member in members}
    by_ref, by_name = {}, {}
    email_counts = Counter()
    for member in members:
        by_name.setdefault(name_key(member.given_names, member.family_name), []).append(member)
        if member.legacy_source and member.legacy_reference:
            by_ref.setdefault((member.legacy_source, member.legacy_reference), []).append(member)
        if member.contact_email:
            email_counts[normalize(member.contact_email)] += 1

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

    for row in rows:
        if not row.values:
            continue
        data = row.values
        stable = data.get("member_number", "")
        reference = data.get("legacy_reference", "")
        name = name_key(data["given_names"], data["family_name"])
        row.member_number = stable
        email = normalize(data.get("contact_email", ""))
        if not email:
            row.messages.append("Keine E-Mail angegeben; kein Onlinekonto ableitbar.")
        elif incoming_emails[email] > 1 or email_counts[email]:
            row.messages.append("E-Mail im Bestand oder in der Datei vorhanden; Kontozuordnung separat prüfen.")

        refs = by_ref.get((source, reference), []) if reference else []
        names = by_name.get(name, [])
        existing = by_number.get(stable) if stable else None
        row.state = "conflict"
        if (stable and incoming_numbers[stable] > 1) or (reference and incoming_refs[reference] > 1):
            row.messages.append("Mitgliedsnummer oder Listenreferenz mehrfach in der CSV.")
            continue
        if stable and existing is None:
            row.messages.append("Mitgliedsnummer nicht im Bestand gefunden. Neue Mitglieder ohne Nummer importieren.")
            continue
        if existing is None:
            if len(refs) > 1 or len(names) > 1 or incoming_names[name] > 1:
                row.messages.append("Mehrdeutige Identität. Stabile Mitgliedsnummer oder getrennte Klärung erforderlich.")
                continue
            if refs:
                existing = refs[0]
                if name_key(existing.given_names, existing.family_name) != name:
                    row.messages.append("Listenreferenz stimmt nicht mit dem Namen überein.")
                    continue
            elif names:
                existing = names[0]
        if existing is not None:
            row.target = str(existing.pk)
            row.member_number = existing.member_number
            if existing.archived_at is not None:
                row.messages.append("Archiviertes Mitglied; Wiederaufnahme separat klären.")
                continue
            if reference and (
                (existing.legacy_source, existing.legacy_reference) != (source, reference)
                or any(member.pk != existing.pk for member in refs)
            ):
                row.messages.append("Listenreferenz abweichend; Identität separat klären.")
                continue
            row.previous = {key: getattr(existing, key) for key in FIELDS if key in data}
            row.changes = {key: data[key] for key, value in row.previous.items() if data[key] != value}
            if existing.person_kind == "legal" and any(key in row.changes for key in ("given_names", "family_name")):
                row.messages.append("Vertretungswechsel separat mit Nachweis klären.")
                continue
            if row.changes and not stable:
                row.messages.append("Möglicher Bestandsdatensatz. Für Änderungen stabile Mitgliedsnummer angeben.")
                continue
            if any(key in row.changes for key in ("first_entry_year", "first_entry_date")):
                if existing.first_entry_year is not None or existing.first_entry_date is not None:
                    row.messages.append("Bestehenden Eintritt separat als historische Korrektur bearbeiten.")
                    continue
        try:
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
            values = {key: row.values[key] for key in FIELDS if key in row.values}
            identity = uuid4()
            member = Member.objects.create(
                id=identity, member_number="IV-" + identity.hex,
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
            counts["created"] += 1
            audit.append({"member": str(member.pk), "action": "create", "type": row.type_id,
                          "status": row.status, "effective_from": row.effective_from.isoformat()})
        elif row.state == "update" and row.number in selected_updates:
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
            counts["updated"] += 1
            audit.append({"member": str(member.pk), "action": "update", "fields": sorted(row.changes)})
        elif row.state == "update":
            counts["skipped"] += 1
        elif row.state == "unchanged":
            counts["unchanged"] += 1
    return MemberImportRun.objects.create(
        actor=actor, created_count=counts["created"], updated_count=counts["updated"],
        unchanged_count=counts["unchanged"], skipped_count=counts["skipped"], changes=audit,
    )
