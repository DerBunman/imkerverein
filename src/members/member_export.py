"""Bounded export from authorized member projections; no account metadata."""
import csv
import io

from django.core.exceptions import PermissionDenied, ValidationError
from django.utils import timezone

from accounts import policy
from accounts.permissions import PermissionCode

from . import export_pdf, export_xlsx, import_csv, member_admin, member_list
from .models import MemberExportRun
from .selectors import membership_snapshots

COLUMN_CHOICES = tuple((key, label) for key, label, _ in import_csv.COLUMNS)
DEFAULT_COLUMNS = ("member_number", *import_csv.CONTACT_FIELDS, "entry")
COLUMN_PRESETS = {
    "legacy": ("legacy_reference", *import_csv.CONTACT_FIELDS, "entry"),
    "contacts": ("member_number", "given_names", "family_name", "phone", "mobile", "contact_email"),
    "membership": ("member_number", "given_names", "family_name", "entry", "membership_type", "status"),
}
PRESET_CHOICES = (
    ("", "Freie Spaltenauswahl"),
    ("legacy", "Bisherige Mitgliederliste (mit Nr.)"),
    ("contacts", "Kontaktliste"),
    ("membership", "Mitgliedschaftsübersicht"),
)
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


def _value(member, key, snapshot, day, *, machine):
    if key == "entry":
        return _entry(member)
    if key == "membership_type":
        period = snapshot["membership"]
        return (period.membership_type.key if machine else period.membership_type.name) if period else ""
    if key == "status":
        if not machine and member.archived_at and timezone.localtime(member.archived_at).date() <= day:
            return "Archiviert"
        period = snapshot["status"]
        return (period.status if machine else period.get_status_display()) if period else ""
    if key == "effective_from":
        return day.isoformat() if snapshot["membership"] or snapshot["status"] else ""
    return getattr(member, key)


def _project_rows(members, columns, day, *, machine):
    snapshots = membership_snapshots(members, day) if HISTORY_COLUMNS.intersection(columns) else {}
    return [
        [str(_value(member, key, snapshots.get(member.pk), day, machine=machine)) for key in columns]
        for member in members
    ]


def _csv_content(columns, rows):
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, delimiter=";", quoting=csv.QUOTE_ALL)
    writer.writerow([*columns, import_csv.MACHINE_MARKER])
    for row in rows:
        writer.writerow([*(import_csv.spreadsheet_safe_cell(value) for value in row), "1"])
    content = buffer.getvalue().encode("utf-8-sig")
    if len(content) > import_csv.MAX_BYTES:
        raise ValidationError("Der CSV-Export ist größer als 256 KiB. Bitte Spalten oder Treffer eingrenzen.")
    return content


def _pdf_content(request, columns, headers, rows, day, filters, kind_label, status_label):
    from website import cms

    payload = cms.published_payload("theme", request=request) or cms.DEFAULT_THEME
    labels = [
        f"Suche: {filters['q']}" if filters["q"] else "",
        f"Typ: {kind_label}" if filters["kind"] else "",
        f"Status: {status_label}" if filters["status"] else "",
    ]
    filter_label = "  |  ".join(label for label in labels if label) or "Alle berechtigten Mitglieder"
    return export_pdf.document(columns, headers, rows, payload["name"], day, filter_label)


def export_members(request, data):
    actor = authorized_actor(request)
    members = authorized_members(request)
    filters = member_list.filter_params(data) if data["selection"] == "filtered" else member_list.filter_params({})
    columns = [key for key, _ in COLUMN_CHOICES if key in data["columns"]]
    if not columns:
        raise ValidationError("Bitte mindestens eine Spalte auswählen.")
    day = data["as_of"]
    file_format = data["file_format"]
    if file_format not in {"csv", "xlsx", "pdf"}:
        raise ValidationError("Unbekanntes Exportformat.")
    if {"membership_type", "status"}.intersection(columns) and "effective_from" not in columns:
        columns.append("effective_from")
    filtered = member_list.matching_members(
        members, filters["q"], kind=filters["kind"], status=filters["status"], day=day,
    )
    members = list(filtered[:import_csv.MAX_ROWS + 1])
    if len(members) > import_csv.MAX_ROWS:
        raise ValidationError("Maximal 500 Mitglieder pro Export. Bitte die Suche eingrenzen.")
    rows = _project_rows(members, columns, day, machine=file_format == "csv")
    headers = [import_csv.LABELS[key] for key in columns]
    if file_format == "csv":
        result = _csv_content(columns, rows)
    elif file_format == "xlsx":
        result = export_xlsx.workbook(headers, rows)
    else:
        kind_label = dict(member_list.type_choices()).get(filters["kind"], filters["kind"])
        status_label = dict(member_list.STATUS_CHOICES).get(filters["status"], filters["status"])
        result = _pdf_content(request, columns, headers, rows, day, filters, kind_label, status_label)
    MemberExportRun.objects.create(
        actor=actor, file_format=file_format, row_count=len(rows), columns=columns,
        as_of=day, filtered=any(filters.values()),
    )
    return result
