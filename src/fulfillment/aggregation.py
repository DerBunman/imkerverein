"""Deterministic supplier aggregation and snapshot digests (#64)."""
import hashlib
import json

from django.core.exceptions import ValidationError
from django.utils.crypto import constant_time_compare

PREVIEW_DIGEST_HEX_LENGTH = 64
HEX_DIGITS = frozenset("0123456789abcdef")


def _quantity(value):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value


def line_from_aggregation_row(row):
    ordered = _quantity(row.get("confirmed"))
    paid = min(_quantity(row.get("paid")), ordered)
    return {
        "campaign_product_id": str(row["campaign_product_id"]),
        "product_name": row["product_name"],
        "category_name": row["category_name"],
        "supplier_name": row["supplier_name"],
        "unit_name": row["unit_name"],
        "unit_abbreviation": row.get("unit_abbreviation") or "",
        "ordered_quantity": ordered,
        "paid_quantity": paid,
        "unpaid_quantity": ordered - paid,
    }


def supplier_lines(rows, supplier_name):
    """Confirmed lines for one supplier, keeping historical snapshot grouping."""
    lines = []
    for row in rows:
        if row.get("supplier_name") != supplier_name:
            continue
        line = line_from_aggregation_row(row)
        if line["ordered_quantity"] < 1:
            continue
        lines.append(line)
    lines.sort(key=lambda line: (
        line["product_name"].casefold(), line["unit_name"].casefold(),
        line["category_name"].casefold(), line["campaign_product_id"],
    ))
    return lines


def canonical_lines_payload(lines):
    """Operative order snapshot; payment split is intentionally non-versioning."""
    return [
        {
            "campaign_product_id": line["campaign_product_id"],
            "product_name": line["product_name"],
            "category_name": line["category_name"],
            "supplier_name": line["supplier_name"],
            "unit_name": line["unit_name"],
            "unit_abbreviation": line["unit_abbreviation"],
            "ordered_quantity": line["ordered_quantity"],
        }
        for line in sorted(
            lines,
            key=lambda value: (
                value["campaign_product_id"], value["product_name"], value["category_name"],
                value["supplier_name"], value["unit_name"], value["unit_abbreviation"],
            ),
        )
    ]


def validate_quantity_limits(lines, max_quantity):
    for line in lines:
        if line["ordered_quantity"] > max_quantity:
            raise ValidationError(
                f"Aggregierte Bestellmenge für „{line['product_name']}“ "
                f"({line['ordered_quantity']}) überschreitet die zulässige Höchstmenge "
                f"({max_quantity}). Bitte Bestellungen prüfen oder Kampagne eingrenzen.",
            )


def lines_digest(lines):
    payload = json.dumps(
        canonical_lines_payload(lines), sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).digest()


def preview_digest(lines):
    return lines_digest(lines).hex()


def normalize_preview_digest(value):
    if (
        not isinstance(value, str)
        or len(value) != PREVIEW_DIGEST_HEX_LENGTH
        or any(char not in HEX_DIGITS for char in value.lower())
    ):
        raise ValidationError(
            "Bitte Vorschau neu laden: gültige Vorschauprüfsumme fehlt oder ist ungültig.",
        )
    return value.lower()


def require_preview(lines, expected):
    normalized = normalize_preview_digest(expected)
    actual = preview_digest(lines)
    if not constant_time_compare(actual, normalized):
        raise ValidationError(
            "Der Bestellstand hat sich seit der Vorschau geändert. Bitte Vorschau neu laden.",
        )
