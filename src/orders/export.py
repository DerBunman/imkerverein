"""Scoped, bounded CSR aggregation export (#56)."""
import csv
import io

from django.core.exceptions import ValidationError
from django.db import transaction

from members import import_csv

from . import selectors
from .models import OrderExportRun

MAX_BYTES = 256 * 1024
AGGREGATION_COLUMNS = (
    "Kampagne", "Produkt", "Kategorie", "Lieferant", "Einheit",
    "Verbindlich bestellt (Preis ausstehend)",
    "Unverbindlicher Altbestand (Preis ausstehend)", "Bestätigt gesamt",
    "Davon bezahlt", "Davon offen/unbezahlt", "Storniert",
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
        raise ValidationError("Der CSV-Export ist größer als 256 KiB. Bitte Kampagne eingrenzen.")
    return content


def aggregation_csv(request, *, campaign_id="", actor=None):
    projection = selectors.aggregation_rows(request, campaign_id=campaign_id)
    rows = []
    for row in projection["rows"]:
        unit = row["unit"]
        unit_label = f"{unit.name} ({unit.abbreviation})" if unit.abbreviation else unit.name
        rows.append([
            row["campaign"].title, row["product"].name, row["category"].name,
            row["supplier"].name, unit_label, row["reserved"], row["legacy_reserved"],
            row["confirmed"], row["paid"], row["unpaid"], row["cancelled"],
        ])
    content = _csv_content(AGGREGATION_COLUMNS, rows)
    if actor is None:
        from . import access

        actor = access.actor(request)
    if actor is None:
        raise ValidationError("Berechtigung fehlt.")
    with transaction.atomic():
        OrderExportRun.objects.create(
            actor=actor, kind="aggregation", row_count=len(rows),
            columns=list(AGGREGATION_COLUMNS),
            campaign=projection["campaign"] if campaign_id else None,
            filtered=bool(campaign_id),
        )
    return content
