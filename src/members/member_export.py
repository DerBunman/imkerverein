"""Bounded CSV export from authorized member projections; no account metadata."""
import csv
import io

from django.core.exceptions import PermissionDenied, ValidationError

from accounts import policy
from accounts.permissions import PermissionCode

from . import import_csv, member_admin, member_list
from .models import MemberExportRun
from .selectors import membership_snapshots

COLUMN_CHOICES = tuple((key, label) for key, label, _ in import_csv.COLUMNS)
DEFAULT_COLUMNS = ("member_number", *import_csv.CONTACT_FIELDS, "entry")
HISTORY_COLUMNS = frozenset({"membership_type", "status", "effective_from"})


def authorized_actor(request):
    actor = member_admin.actor_for(request)
    if actor is None or not policy.allows_request(
        request, PermissionCode.MEMBERS_EXPORT,
        context=policy.AccessContext(user_id=actor.pk, active_membership=True),
    ):
        raise PermissionDenied
    return actor


def authorized_members(request):
    scopes = member_admin.scopes_many(request, member_admin.READ, member_admin.MANAGE)
    read, manage = scopes[member_admin.READ], scopes[member_admin.MANAGE]
    if read is not None and manage is not None and not (read or manage):
        raise PermissionDenied
    return member_admin.visible_from_scopes(read, manage)


def _entry(member):
    if member.first_entry_date:
        return member.first_entry_date.isoformat()
    return str(member.first_entry_year) if member.first_entry_year is not None else ""


def _value(member, key, snapshot, day):
    if key == "entry":
        return _entry(member)
    if key == "membership_type":
        period = snapshot["membership"]
        return period.membership_type.key if period else ""
    if key == "status":
        period = snapshot["status"]
        return period.status if period else ""
    if key == "effective_from":
        return day.isoformat() if snapshot["membership"] or snapshot["status"] else ""
    return getattr(member, key)


def _csv_content(members, columns, day):
    snapshots = membership_snapshots(members, day) if HISTORY_COLUMNS.intersection(columns) else {}
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, delimiter=";", quoting=csv.QUOTE_ALL)
    writer.writerow([*columns, import_csv.MACHINE_MARKER])
    for member in members:
        snapshot = snapshots.get(member.pk)
        values = [_value(member, key, snapshot, day) for key in columns]
        writer.writerow([*(import_csv.spreadsheet_safe_cell(str(value)) for value in values), "1"])
    content = buffer.getvalue().encode("utf-8-sig")
    if len(content) > import_csv.MAX_BYTES:
        raise ValidationError("Der CSV-Export ist größer als 256 KiB. Bitte Spalten oder Treffer eingrenzen.")
    return content


def export_csv(request, data):
    actor = authorized_actor(request)
    members = authorized_members(request)
    query = member_list.normalized_query(data["q"]) if data["selection"] == "filtered" else ""
    columns = [key for key, _ in COLUMN_CHOICES if key in data["columns"]]
    if not columns:
        raise ValidationError("Bitte mindestens eine Spalte auswählen.")
    day = data["as_of"]
    if {"membership_type", "status"}.intersection(columns) and "effective_from" not in columns:
        columns.append("effective_from")
    rows = list(member_list.matching_members(members, query)[:import_csv.MAX_ROWS + 1])
    if len(rows) > import_csv.MAX_ROWS:
        raise ValidationError("Maximal 500 Mitglieder pro CSV-Export. Bitte die Suche eingrenzen.")
    content = _csv_content(rows, columns, day)
    MemberExportRun.objects.create(
        actor=actor, file_format="csv", row_count=len(rows), columns=columns,
        as_of=day, filtered=bool(query),
    )
    return content
