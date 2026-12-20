"""Scoped, bounded supplier-order CSV export (#64)."""
import csv
import io

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from members import import_csv

from . import access, selectors
from .models import FulfillmentExportRun

MAX_ROWS = 500
MAX_BYTES = 256 * 1024
SUPPLIER_ORDER_COLUMNS = (
    "Lieferantenbestellung", "Version", "Kampagne", "Lieferant", "Produkt", "Kategorie",
    "Einheit", "Bestellt (Original)", "Korrektur Bestellmenge", "Maßgeblich bestellt",
    "Kundenbestellungen bezahlt (Stand Bestätigung)",
    "Kundenbestellungen offen/unbezahlt (Stand Bestätigung)",
    "Geliefert", "Offen/Fehlmenge", "Überlieferung",
)


def _text(value):
    return "" if value is None else str(value)


def _csv_content(columns, rows):
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, delimiter=";", quoting=csv.QUOTE_ALL)
    writer.writerow(columns)
    for row in rows:
        writer.writerow([import_csv.spreadsheet_safe_cell(_text(value)) for value in row])
    content = buffer.getvalue().encode("utf-8-sig")
    if len(content) > MAX_BYTES:
        raise ValidationError("Der CSV-Export ist größer als 256 KiB. Bitte Auswahl eingrenzen.")
    return content


def supplier_order_csv(request, supplier_order_id, *, actor=None):
    order, lines = selectors.supplier_order_export_scope(request, supplier_order_id)
    if len(lines) > MAX_ROWS:
        raise ValidationError(
            f"Mehr als {MAX_ROWS} Positionen. Bitte die Lieferantenbestellung eingrenzen.",
        )
    rows = []
    for line in lines:
        unit_label = (
            f"{line.unit_name} ({line.unit_abbreviation})"
            if line.unit_abbreviation else line.unit_name
        )
        rows.append([
            order.order_number, order.version, order.campaign.title, order.supplier_name,
            line.product_name, line.category_name, unit_label,
            line.ordered_quantity, line.correction_delta, line.effective_ordered,
            line.paid_quantity, line.unpaid_quantity, line.received_quantity,
            line.open_quantity, line.over_quantity,
        ])
    content = _csv_content(SUPPLIER_ORDER_COLUMNS, rows)
    if actor is None:
        actor = access.actor(request)
    if actor is None:
        raise PermissionDenied
    with transaction.atomic():
        FulfillmentExportRun.objects.create(
            actor=actor, kind="supplier_order",
            supplier_order=order, row_count=len(rows),
            columns=list(SUPPLIER_ORDER_COLUMNS),
        )
    return content
