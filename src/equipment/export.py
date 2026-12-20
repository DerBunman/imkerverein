"""Scoped, bounded CSV exports for inventory and loans (#88)."""
import csv
import io

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from members import import_csv

from . import access, selectors
from .models import EquipmentExportRun

MAX_ROWS = 500
MAX_BYTES = 256 * 1024
INVENTORY_COLUMNS = (
    "Gerätetyp", "Inventarnummer", "Beschreibung", "Zustand", "Zubehör", "Standort",
    "Bestandsstatus", "Belegungsstatus", "Grund", "Höchstleihdauer (Tage)",
)
LOAN_COLUMNS = (
    "Gerätetyp", "Inventarnummer", "Mitglied", "Mitgliedsnummer", "E-Mail", "Telefon",
    "Mobil", "Status", "Ausgabe", "Fälligkeit", "Rückgabe", "Zustand bei Ausgabe",
    "Zubehör bei Ausgabe", "Notiz bei Ausgabe", "Zustand bei Rückgabe",
    "Zubehör bei Rückgabe", "Notiz bei Rückgabe", "Standort / Verbleib",
)


def _text(value):
    return "" if value is None else str(value)


def _datetime(value):
    if value is None:
        return ""
    return timezone.localtime(value).strftime("%d.%m.%Y %H:%M")


def _csv_content(columns, rows):
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, delimiter=";", quoting=csv.QUOTE_ALL)
    writer.writerow(columns)
    for row in rows:
        writer.writerow([import_csv.spreadsheet_safe_cell(_text(value)) for value in row])
    content = buffer.getvalue().encode("utf-8-sig")
    if len(content) > MAX_BYTES:
        raise ValidationError("Der CSV-Export ist größer als 256 KiB. Bitte Filter eingrenzen.")
    return content


def inventory_csv(request, *, search="", status=""):
    actor = access.actor(request)
    if actor is None:
        raise PermissionDenied
    rows, scopes = selectors.admin_inventory_export_assets(request)
    if status and status not in selectors.OVERVIEW_FILTER_STATUSES:
        raise ValidationError("Unbekannter Statusfilter.")
    if status:
        rows = rows.filter(overview_status=status)
    if search:
        rows = rows.filter(
            selectors.overview_search_filter(search, scopes, can_inventory=True),
        )
    items = list(rows.order_by("equipment_type__name", "inventory_number", "pk")[:MAX_ROWS + 1])
    if len(items) > MAX_ROWS:
        raise ValidationError(
            f"Maximal {MAX_ROWS} Geräte pro Export. Bitte die Suche oder den Status eingrenzen.",
        )
    projected = []
    for asset in items:
        max_days = selectors.effective_max_loan_days(asset)
        occupancy = selectors.overview_occupancy_status(asset)
        projected.append([
            asset.equipment_type.name, asset.inventory_number, asset.description, asset.condition,
            asset.accessories, asset.storage_location, asset.get_status_display(),
            selectors.OCCUPANCY_STATUS_LABELS[occupancy], asset.status_reason,
            max_days if max_days is not None else "Keine Begrenzung",
        ])
    content = _csv_content(INVENTORY_COLUMNS, projected)
    with transaction.atomic():
        EquipmentExportRun.objects.create(
            actor=actor, kind="inventory", row_count=len(items),
            columns=list(INVENTORY_COLUMNS), filtered=bool(search or status),
            status_filter=status,
        )
    return content


LOAN_EXPORT_STATUSES = frozenset(selectors.OVERVIEW_FILTER_STATUSES) | {"active", "returned"}


def _filter_loan_export_status(rows, status, now):
    if not status:
        return rows
    if status == "active":
        return rows.filter(status="active")
    if status == "loaned":
        return rows.filter(status="active", due_at__gte=now)
    if status == "overdue":
        return rows.filter(status="active", due_at__lt=now)
    if status == "returned":
        return rows.filter(status="returned")
    return rows.none()


def loans_csv(request, *, search="", status=""):
    actor = access.actor(request)
    if actor is None:
        raise PermissionDenied
    rows = selectors.admin_loans_export(request)
    if status and status not in LOAN_EXPORT_STATUSES:
        raise ValidationError("Unbekannter Statusfilter.")
    now = timezone.now()
    rows = _filter_loan_export_status(rows, status, now)
    if search:
        rows = rows.filter(
            Q(asset__equipment_type__name__icontains=search)
            | Q(asset__inventory_number__icontains=search)
            | Q(member__given_names__icontains=search)
            | Q(member__family_name__icontains=search)
            | Q(member__organization_name__icontains=search),
        )
    items = list(
        rows.select_related("asset", "asset__equipment_type", "member").order_by(
            "status", "due_at", "pk",
        )[:MAX_ROWS + 1],
    )
    if len(items) > MAX_ROWS:
        raise ValidationError(
            f"Maximal {MAX_ROWS} Ausleihen pro Export. Bitte Suche oder Status eingrenzen.",
        )
    projected = []
    for loan in items:
        member = loan.member
        loan_status = (
            "Überfällig" if loan.status == "active" and loan.due_at < now
            else loan.get_status_display()
        )
        projected.append([
            loan.asset.equipment_type.name, loan.asset.inventory_number, member.display_name,
            member.member_number, member.contact_email, member.phone, member.mobile, loan_status,
            _datetime(loan.issued_at), _datetime(loan.due_at), _datetime(loan.returned_at),
            loan.issue_condition, loan.issue_accessories, loan.issue_note, loan.return_condition,
            loan.return_accessories, loan.return_note, loan.return_location,
        ])
    content = _csv_content(LOAN_COLUMNS, projected)
    with transaction.atomic():
        EquipmentExportRun.objects.create(
            actor=actor, kind="loans", row_count=len(items), columns=list(LOAN_COLUMNS),
            filtered=bool(search or status), status_filter=status,
        )
    return content
