"""Transactional supplier order, correction and goods receipt services."""
from uuid import uuid4

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from django.utils.crypto import constant_time_compare

from orders import selectors as order_selectors
from orders.models import Campaign, CampaignProduct, Supplier

from . import access, aggregation
from .models import (
    POSITIVE_QUANTITY_MAX,
    GoodsReceipt,
    GoodsReceiptLine,
    SupplierOrder,
    SupplierOrderCorrection,
    SupplierOrderCorrectionLine,
    SupplierOrderLine,
    allow_document_child_inserts,
)
from .services_common import (
    MAX_TEXT,
    _as_uuid,
    _audit,
    _clean_text,
    _digest,
    _entry_payload,
    _lock_actor,
    _quantity_int,
    _require_reason,
    _required_submission_key,
    _validate_input_quantity,
)

MAX_SUPPLIER_ORDER_LINES = 500


def _parse_entries(entries, lines, *, kind):
    if not isinstance(entries, dict):
        raise ValidationError("Ungültige Mengenangaben.")
    by_id = {line.pk: line for line in lines}
    parsed = {}
    for raw_key, raw_value in entries.items():
        key = _as_uuid(raw_key)
        line = by_id.get(key)
        if line is None:
            raise ValidationError("Unbekannte Bestellposition.")
        quantity = _quantity_int(raw_value)
        if quantity is None:
            continue
        if key in parsed:
            raise ValidationError("Position doppelt angegeben.")
        _validate_input_quantity(quantity, kind)
        parsed[key] = quantity
    if not parsed:
        raise ValidationError("Bitte mindestens eine Menge angeben.")
    return parsed

SUPPLIER_ORDER_NUMBER_MAX_LENGTH = SupplierOrder._meta.get_field("order_number").max_length


def _supplier_order_number(now, *, uuid_factory=None):
    uuid_factory = uuid_factory or uuid4
    local = timezone.localtime(now)
    prefix = f"LB-{local:%y%m%d}-"
    max_token = SUPPLIER_ORDER_NUMBER_MAX_LENGTH - len(prefix)
    for _ in range(5):
        candidate = f"{prefix}{uuid_factory().hex[:10].upper()}"
        if not SupplierOrder.objects.filter(order_number=candidate).exists():
            return candidate
    return f"{prefix}{uuid_factory().hex[:max_token].upper()}"


def _supplier_line_details(lines):
    return [
        {
            "campaign_product_id": line["campaign_product_id"],
            "product_name": line["product_name"],
            "category_name": line["category_name"],
            "supplier_name": line["supplier_name"],
            "unit_name": line["unit_name"],
            "unit_abbreviation": line["unit_abbreviation"],
            "quantity": line["ordered_quantity"],
            "ordered_quantity": line["ordered_quantity"],
            "paid_quantity": line["paid_quantity"],
            "unpaid_quantity": line["unpaid_quantity"],
        }
        for line in lines
    ]


def _supplier_order_options(options):
    allowed = ("submission_id", "reason", "preview_digest", "expected_campaign_revision")
    if not set(options) <= set(allowed):
        raise TypeError("Ungültige Optionen für die Lieferantenbestellung.")
    return options


def _lock_campaign_for_order(request, actor, campaign_id):
    key = _as_uuid(campaign_id)
    if key is None:
        raise ValidationError("Ungültige Kampagnenauswahl.")
    campaign = Campaign.objects.select_for_update().filter(pk=key).first()
    if campaign is None:
        raise PermissionDenied
    access.require_campaign(request, actor, campaign)
    return campaign


def _replayed_supplier_order(campaign, supplier_name, submission, request_digest):
    existing = SupplierOrder.objects.select_for_update().filter(submission_id=submission).first()
    if existing is None:
        return None
    if (
        existing.campaign_id != campaign.pk or existing.supplier_name != supplier_name
        or not constant_time_compare(bytes(existing.submission_digest), request_digest)
    ):
        raise ValidationError("Vorgang wurde bereits mit anderen Angaben verwendet.")
    return existing


def _check_supplier_order_readiness(campaign, expected_revision):
    if type(expected_revision) is not int or expected_revision != campaign.revision:
        raise ValidationError(
            "Die Kampagne wurde inzwischen geändert oder der Kampagnenstand fehlt. "
            "Bitte Vorschau neu laden.",
        )
    if not _supplier_order_campaign_eligible(campaign):
        raise ValidationError(
            "Lieferantenbestellungen sind nur für geschlossene oder abwickelnde Kampagnen "
            "mit festgestellten Preisen bzw. Fixpreisen möglich.",
        )


def _aggregated_supplier_lines(request, campaign, supplier_name, preview_digest):
    projection = order_selectors.aggregation_rows(request, campaign_id=str(campaign.pk))
    if projection["campaign"] is None:
        raise PermissionDenied
    lines = aggregation.supplier_lines(projection["rows"], supplier_name)
    if not lines:
        raise ValidationError("Für diesen Lieferanten liegen keine bestätigten Bestellmengen vor.")
    if len(lines) > MAX_SUPPLIER_ORDER_LINES:
        raise ValidationError(
            f"Mehr als {MAX_SUPPLIER_ORDER_LINES} Bestellpositionen. Bitte Kampagne eingrenzen.",
        )
    aggregation.validate_quantity_limits(lines, POSITIVE_QUANTITY_MAX)
    aggregation.require_preview(lines, preview_digest)
    return lines, aggregation.lines_digest(lines)


def _next_supplier_version(campaign, supplier_name, snapshot_digest, reason):
    latest = (
        SupplierOrder.objects.select_for_update()
        .filter(campaign=campaign, supplier_name=supplier_name)
        .order_by("-version")
        .first()
    )
    if latest is None:
        return 1
    if constant_time_compare(bytes(latest.lines_digest), snapshot_digest):
        raise ValidationError(
            "Der Bestellstand ist unverändert. Bitte die bestehende Lieferantenbestellung verwenden.",
        )
    if not reason:
        raise ValidationError(
            f"Für diesen Lieferanten existiert bereits die bestätigte Lieferantenbestellung "
            f"Version {latest.version}. Bitte diese verwenden oder eine neue Version mit Grund anlegen.",
        )
    return latest.version + 1


def _resolve_supplier(lines):
    campaign_product_ids = [
        _as_uuid(line["campaign_product_id"]) for line in lines
        if _as_uuid(line["campaign_product_id"]) is not None
    ]
    supplier_ids = set(
        CampaignProduct.objects.filter(pk__in=campaign_product_ids).values_list(
            "product__supplier_id", flat=True,
        ),
    ) if campaign_product_ids else set()
    if len(supplier_ids) != 1:
        return None
    supplier = Supplier.objects.filter(pk=next(iter(supplier_ids))).first()
    if supplier is None or supplier.name != lines[0]["supplier_name"]:
        return None
    if any(line["supplier_name"] != supplier.name for line in lines):
        return None
    return supplier


@transaction.atomic
def create_supplier_order(request, campaign_id, supplier_name, **options):
    """Create an immutable confirmed supplier order from confirmed campaign orders.

    Repeating the same submission returns the existing identical order even if
    campaign state or quantities changed afterwards. A second version requires
    an explicit reason and only succeeds when the snapshot actually differs.
    """
    actor = _lock_actor(request)
    options = _supplier_order_options(options)
    campaign = _lock_campaign_for_order(request, actor, campaign_id)
    supplier_name = _clean_text(supplier_name, 160, "Lieferantenname ist zu lang.")
    if not supplier_name:
        raise ValidationError("Bitte einen Lieferanten wählen.")
    reason = _clean_text(options.get("reason", ""), MAX_TEXT, "Grund ist zu lang.")
    preview_digest = aggregation.normalize_preview_digest(options.get("preview_digest"))
    expected_revision = options.get("expected_campaign_revision")
    if type(expected_revision) is not int or expected_revision < 0:
        raise ValidationError(
            "Bitte Vorschau neu laden: gültiger Kampagnenstand fehlt.",
        )
    submission = _required_submission_key(options.get("submission_id"))
    request_digest = _digest({
        "kind": "supplier_order",
        "campaign_id": str(campaign.pk),
        "supplier_name": supplier_name,
        "reason": reason,
        "preview_digest": preview_digest,
        "expected_campaign_revision": expected_revision,
    })
    existing = _replayed_supplier_order(campaign, supplier_name, submission, request_digest)
    if existing is not None:
        return existing
    _check_supplier_order_readiness(campaign, expected_revision)
    lines, snapshot_digest = _aggregated_supplier_lines(
        request, campaign, supplier_name, preview_digest,
    )
    version = _next_supplier_version(campaign, supplier_name, snapshot_digest, reason)
    now = timezone.now()
    order = SupplierOrder.objects.create(
        campaign=campaign, supplier=_resolve_supplier(lines), supplier_name=supplier_name,
        order_number=_supplier_order_number(now), version=version, version_reason=reason,
        submission_id=submission, submission_digest=request_digest,
        lines_digest=snapshot_digest, confirmed_by=actor, confirmed_at=now,
    )
    with allow_document_child_inserts():
        SupplierOrderLine.objects.bulk_create([
            SupplierOrderLine(
                supplier_order=order,
                campaign_product_id=_as_uuid(line["campaign_product_id"]),
                product_name=line["product_name"], category_name=line["category_name"],
                supplier_name=line["supplier_name"], unit_name=line["unit_name"],
                unit_abbreviation=line["unit_abbreviation"],
                ordered_quantity=line["ordered_quantity"], paid_quantity=line["paid_quantity"],
                unpaid_quantity=line["unpaid_quantity"],
            )
            for line in lines
        ])
    _audit(actor, "supplier_order_created", {
        "order_number": order.order_number, "campaign_title": campaign.title,
        "supplier_name": supplier_name, "version": version, "reason": reason,
        "lines": _supplier_line_details(lines),
    }, campaign=campaign, supplier_order=order)
    return order


def _supplier_order_campaign_eligible(campaign):
    if campaign.status not in {"closed", "fulfilling"}:
        return False
    return campaign.price_mode == "fixed" or campaign.prices_finalized_at is not None


def _load_supplier_order_locked(request, actor, supplier_order_id):
    key = _as_uuid(supplier_order_id)
    if key is None:
        raise PermissionDenied
    order = (
        SupplierOrder.objects.select_for_update(of=("self",))
        .select_related("campaign", "supplier")
        .filter(pk=key)
        .first()
    )
    if order is None or not access.can_manage_campaign_for(request, actor, order.campaign):
        raise PermissionDenied
    return order


def _line_totals(order):
    correction_rows = (
        SupplierOrderCorrectionLine.objects.filter(
            correction__supplier_order=order,
        ).values("supplier_order_line_id").annotate(total=Sum("quantity_delta"))
    )
    receipt_rows = (
        GoodsReceiptLine.objects.filter(
            receipt__supplier_order=order,
        ).values("supplier_order_line_id").annotate(total=Sum("quantity_delta"))
    )
    return (
        {row["supplier_order_line_id"]: row["total"] or 0 for row in correction_rows},
        {row["supplier_order_line_id"]: row["total"] or 0 for row in receipt_rows},
    )


def _line_maps(order):
    lines = list(
        SupplierOrderLine.objects.filter(supplier_order=order).select_related("campaign_product"),
    )
    return lines, {line.pk: line for line in lines}


@transaction.atomic
def correct_supplier_order(request, supplier_order_id, entries, *, reason, submission_id):
    actor = _lock_actor(request)
    order = _load_supplier_order_locked(request, actor, supplier_order_id)
    reason = _require_reason(reason)
    submission = _required_submission_key(submission_id)
    lines, by_id = _line_maps(order)
    parsed = _parse_entries(entries, lines, kind="correction")
    request_digest = _digest({
        "kind": "supplier_order_correction", "supplier_order_id": str(order.pk),
        "reason": reason, "entries": _entry_payload(parsed),
    })
    existing = SupplierOrderCorrection.objects.select_for_update().filter(
        submission_id=submission,
    ).first()
    if existing is not None:
        if (
            existing.supplier_order_id != order.pk
            or not constant_time_compare(bytes(existing.submission_digest), request_digest)
        ):
            raise ValidationError("Vorgang wurde bereits mit anderen Angaben verwendet.")
        return existing
    correction_totals, _receipt_totals = _line_totals(order)
    before = {}
    after = {}
    for line_id, delta in parsed.items():
        line = by_id[line_id]
        previous = line.ordered_quantity + correction_totals.get(line.pk, 0)
        new_value = previous + delta
        if new_value < 0:
            raise ValidationError("Bestellmenge darf nicht negativ werden.")
        if new_value > POSITIVE_QUANTITY_MAX:
            raise ValidationError("Bestellmenge überschreitet die zulässige Höchstmenge.")
        before[line.pk] = previous
        after[line.pk] = new_value
    correction = SupplierOrderCorrection.objects.create(
        supplier_order=order, reason=reason, submission_id=submission,
        submission_digest=request_digest, actor=actor,
    )
    with allow_document_child_inserts():
        SupplierOrderCorrectionLine.objects.bulk_create([
            SupplierOrderCorrectionLine(
                correction=correction, supplier_order_line=by_id[line_id], quantity_delta=delta,
            )
            for line_id, delta in parsed.items()
        ])
    _audit(actor, "supplier_order_correction_recorded", {
        "order_number": order.order_number, "supplier_name": order.supplier_name,
        "campaign_title": order.campaign.title, "reason": reason,
        "lines": [
            {
                "product_name": by_id[line_id].product_name,
                "unit_name": by_id[line_id].unit_name,
                "unit_abbreviation": by_id[line_id].unit_abbreviation,
                "quantity_delta": delta,
                "ordered_before": before[line_id],
                "ordered_after": after[line_id],
            }
            for line_id, delta in parsed.items()
        ],
    }, campaign=order.campaign, supplier_order=order)
    return correction


@transaction.atomic
def record_goods_receipt(request, supplier_order_id, entries, *, note="", submission_id):
    actor = _lock_actor(request)
    order = _load_supplier_order_locked(request, actor, supplier_order_id)
    note = _clean_text(note, MAX_TEXT, "Hinweis ist zu lang.")
    submission = _required_submission_key(submission_id)
    lines, by_id = _line_maps(order)
    parsed = _parse_entries(entries, lines, kind="receipt")
    request_digest = _digest({
        "kind": "goods_receipt", "supplier_order_id": str(order.pk),
        "note": note, "entries": _entry_payload(parsed),
    })
    existing = GoodsReceipt.objects.select_for_update().filter(submission_id=submission).first()
    if existing is not None:
        if (
            existing.supplier_order_id != order.pk or existing.kind != "receipt"
            or not constant_time_compare(bytes(existing.submission_digest), request_digest)
        ):
            raise ValidationError("Vorgang wurde bereits mit anderen Angaben verwendet.")
        return existing
    correction_totals, receipt_totals = _line_totals(order)
    receipt = GoodsReceipt.objects.create(
        supplier_order=order, kind="receipt", reason="", note=note,
        submission_id=submission, submission_digest=request_digest, actor=actor,
    )
    with allow_document_child_inserts():
        GoodsReceiptLine.objects.bulk_create([
            GoodsReceiptLine(
                receipt=receipt, kind="receipt", supplier_order_line=by_id[line_id],
                quantity_delta=quantity,
            )
            for line_id, quantity in parsed.items()
        ])
    line_details = []
    for line_id, quantity in parsed.items():
        line = by_id[line_id]
        ordered = line.ordered_quantity + correction_totals.get(line.pk, 0)
        received_before = receipt_totals.get(line.pk, 0)
        received_after = received_before + quantity
        line_details.append({
            "product_name": line.product_name, "unit_name": line.unit_name,
            "unit_abbreviation": line.unit_abbreviation, "quantity": quantity,
            "quantity_delta": quantity, "ordered_after": ordered,
            "received_before": received_before, "received_after": received_after,
            "open_after": max(ordered - received_after, 0),
            "over_after": max(received_after - ordered, 0),
        })
    _audit(actor, "goods_receipt_recorded", {
        "order_number": order.order_number, "supplier_name": order.supplier_name,
        "campaign_title": order.campaign.title, "receipt_kind_label": "Wareneingang",
        "reason": "", "note": note, "lines": line_details,
    }, campaign=order.campaign, supplier_order=order)
    return receipt


@transaction.atomic
def correct_goods_receipt(request, supplier_order_id, entries, *, reason, submission_id):
    actor = _lock_actor(request)
    order = _load_supplier_order_locked(request, actor, supplier_order_id)
    reason = _require_reason(reason)
    submission = _required_submission_key(submission_id)
    lines, by_id = _line_maps(order)
    parsed = _parse_entries(entries, lines, kind="correction")
    request_digest = _digest({
        "kind": "goods_receipt_correction", "supplier_order_id": str(order.pk),
        "reason": reason, "entries": _entry_payload(parsed),
    })
    existing = GoodsReceipt.objects.select_for_update().filter(submission_id=submission).first()
    if existing is not None:
        if (
            existing.supplier_order_id != order.pk or existing.kind != "correction"
            or not constant_time_compare(bytes(existing.submission_digest), request_digest)
        ):
            raise ValidationError("Vorgang wurde bereits mit anderen Angaben verwendet.")
        return existing
    correction_totals, receipt_totals = _line_totals(order)
    before = {}
    after = {}
    for line_id, delta in parsed.items():
        line = by_id[line_id]
        previous = receipt_totals.get(line.pk, 0)
        new_value = previous + delta
        if new_value < 0:
            raise ValidationError("Wareneingangsmenge darf nicht negativ werden.")
        before[line.pk] = previous
        after[line.pk] = new_value
    receipt = GoodsReceipt.objects.create(
        supplier_order=order, kind="correction", reason=reason, note="",
        submission_id=submission, submission_digest=request_digest, actor=actor,
    )
    with allow_document_child_inserts():
        GoodsReceiptLine.objects.bulk_create([
            GoodsReceiptLine(
                receipt=receipt, kind="correction", supplier_order_line=by_id[line_id],
                quantity_delta=delta,
            )
            for line_id, delta in parsed.items()
        ])
    line_details = []
    for line_id, delta in parsed.items():
        line = by_id[line_id]
        ordered = line.ordered_quantity + correction_totals.get(line.pk, 0)
        line_details.append({
            "product_name": line.product_name, "unit_name": line.unit_name,
            "unit_abbreviation": line.unit_abbreviation, "quantity": delta,
            "quantity_delta": delta, "ordered_after": ordered,
            "received_before": before[line_id], "received_after": after[line_id],
            "open_after": max(ordered - after[line_id], 0),
            "over_after": max(after[line_id] - ordered, 0),
        })
    _audit(actor, "goods_receipt_corrected", {
        "order_number": order.order_number, "supplier_name": order.supplier_name,
        "campaign_title": order.campaign.title, "receipt_kind_label": "Korrektur",
        "reason": reason, "note": "", "lines": line_details,
    }, campaign=order.campaign, supplier_order=order)
    return receipt
