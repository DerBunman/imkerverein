"""Transactional domain services for supplier orders, receipts and pickup (#64/#65).

Every write runs under the shared ``RoleControl`` lock, re-checks fresh
campaign/member scopes, and writes append-only audit evidence in the same
transaction. Supplier orders, goods receipts, corrections and pickups are
append-only/immutable; confirmed OrderItem snapshots are never edited.
"""
import hashlib
import json
from datetime import date
from uuid import uuid4

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from django.utils.crypto import constant_time_compare

from accounts import role_admin
from members.models import Member
from notifications.models import OutboxMessage
from orders import selectors as order_selectors
from orders.models import (
    Campaign,
    CampaignProduct,
    Order,
    OrderAudit,
    OrderItem,
    OrderShortfallCredit,
    Supplier,
    apply_effective_quantities,
    shortfall_credited_quantities,
)

from . import access, aggregation
from .models import (
    POSITIVE_QUANTITY_MAX,
    SIGNED_QUANTITY_MIN,
    FulfillmentAudit,
    GoodsReceipt,
    GoodsReceiptLine,
    OrderNotice,
    OrderPickup,
    OrderPickupLegacy,
    OrderPickupLine,
    SupplierOrder,
    SupplierOrderCorrection,
    SupplierOrderCorrectionLine,
    SupplierOrderLine,
    allow_document_child_inserts,
)

MAX_TEXT = 300
MAX_SUPPLIER_ORDER_LINES = 500


def _as_uuid(value):
    return access.as_uuid(value)


def _lock_actor(request):
    role_admin.lock_control()
    actor = access.actor(request, lock=True)
    if actor is None:
        raise PermissionDenied
    return actor


def _clean_text(value, max_length, message):
    value = (value or "").strip()
    if len(value) > max_length:
        raise ValidationError(message)
    return value


def _require_reason(value, *, max_length=MAX_TEXT):
    text = _clean_text(value, max_length, "Grund ist zu lang.")
    if not text:
        raise ValidationError("Bitte einen Grund angeben.")
    return text


def _submission_key(value):
    key = _as_uuid(value)
    if key is None:
        raise ValidationError("Ungültige Vorgangskennung.")
    return key


def _digest(payload):
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).digest()


def _iso(value):
    if value is None:
        return None
    if isinstance(value, date) and not hasattr(value, "hour"):
        return value.isoformat()
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _audit(actor, action, details, *, campaign, supplier_order=None):
    clean = {}
    for key, value in details.items():
        if value is None or isinstance(value, (str, int, float, bool, dict, list, tuple)):
            clean[key] = value
        else:
            clean[key] = _iso(value)
    return FulfillmentAudit.objects.create(
        actor=actor, action=action, details=clean,
        campaign=campaign, supplier_order=supplier_order,
    )


def _order_audit(actor, action, details, *, campaign, order):
    clean = {}
    for key, value in details.items():
        if value is None or isinstance(value, (str, int, float, bool, dict, list, tuple)):
            clean[key] = value
        else:
            clean[key] = _iso(value)
    return OrderAudit.objects.create(
        actor=actor, action=action, details=clean, campaign=campaign, order=order,
    )


def _member_details(member):
    return {"member_name": member.display_name, "member_number": member.member_number}


def _quantity_int(value, *, message="Ungültige Menge."):
    if isinstance(value, bool):
        raise ValidationError(message)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            value = int(text)
        except ValueError:
            raise ValidationError(message) from None
    if type(value) is not int:
        raise ValidationError(message)
    return value


def _validate_input_quantity(quantity, kind):
    if kind == "receipt":
        if not 0 <= quantity <= POSITIVE_QUANTITY_MAX:
            raise ValidationError("Wareneingangsmenge muss zwischen 0 und 1.000.000 liegen.")
    elif kind == "handover":
        if not 1 <= quantity <= POSITIVE_QUANTITY_MAX:
            raise ValidationError("Abholmenge muss eine positive ganze Zahl sein.")
    elif quantity == 0 or not SIGNED_QUANTITY_MIN <= quantity <= POSITIVE_QUANTITY_MAX:
        raise ValidationError(
            "Korrekturmenge muss ungleich 0 und zwischen -1.000.000 und 1.000.000 liegen.",
        )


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


def _entry_payload(parsed):
    return [[str(key), parsed[key]] for key in sorted(parsed, key=str)]


SUPPLIER_ORDER_NUMBER_MAX_LENGTH = SupplierOrder._meta.get_field("order_number").max_length


def _supplier_order_number(now):
    local = timezone.localtime(now)
    prefix = f"LB-{local:%y%m%d}-"
    max_token = SUPPLIER_ORDER_NUMBER_MAX_LENGTH - len(prefix)
    for _ in range(5):
        candidate = f"{prefix}{uuid4().hex[:10].upper()}"
        if not SupplierOrder.objects.filter(order_number=candidate).exists():
            return candidate
    return f"{prefix}{uuid4().hex[:max_token].upper()}"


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


def _required_submission_key(value):
    if value in (None, ""):
        raise ValidationError("Vorgangskennung fehlt. Bitte Formular neu laden.")
    return _submission_key(value)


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


# --- Pickup -------------------------------------------------------------------


def _load_pickup_order_locked(request, actor, order_id):
    key = _as_uuid(order_id)
    if key is None:
        raise PermissionDenied
    preview = Order.objects.filter(pk=key).values("campaign_id", "member_id").first()
    if preview is None:
        raise PermissionDenied
    campaign = Campaign.objects.select_for_update().get(pk=preview["campaign_id"])
    access.require_campaign(request, actor, campaign)
    member = Member.objects.select_for_update().get(pk=preview["member_id"])
    access.require_member_scope(request, member)
    order = (
        Order.objects.select_for_update(of=("self",))
        .select_related("campaign", "member")
        .get(pk=key)
    )
    return order, campaign, member


def _bump_order_campaign_revision(campaign):
    campaign.revision += 1
    campaign.save(update_fields=["revision", "updated_at"])


def _has_legacy_pickup(order):
    return OrderPickupLegacy.objects.filter(order=order).exists()


def _order_credited_quantities(order, items):
    credits = list(OrderShortfallCredit.objects.filter(order=order))
    by_product = shortfall_credited_quantities(credits)
    return {
        item.pk: by_product.get(str(item.campaign_product_id), 0)
        for item in items
    }


def order_remaining_pickup(order):
    items, totals, credited = _order_items_and_totals(order)
    return sum(
        max(
            getattr(item, "effective_quantity", item.quantity)
            - credited.get(item.pk, 0) - totals.get(item.pk, 0), 0,
        )
        for item in items
    )


def _order_items_and_totals(order):
    items = apply_effective_quantities(list(
        OrderItem.objects.filter(order=order).order_by("pk"),
    ))
    totals = {
        row["order_item_id"]: row["total"] or 0
        for row in OrderPickupLine.objects.filter(pickup__order=order).values(
            "order_item_id",
        ).annotate(total=Sum("quantity_delta"))
    }
    if _has_legacy_pickup(order):
        for item in items:
            totals[item.pk] = totals.get(item.pk, 0) + item.effective_quantity
    credited = _order_credited_quantities(order, items)
    return items, totals, credited


def _pickup_key(raw_key):
    if isinstance(raw_key, bool):
        return None
    if isinstance(raw_key, int):
        return raw_key
    try:
        return int(str(raw_key))
    except (ValueError, TypeError):
        return None


def _pickup_entries(entries, items, *, kind):
    if not isinstance(entries, dict):
        raise ValidationError("Ungültige Mengenangaben.")
    by_id = {item.pk: item for item in items}
    parsed = {}
    for raw_key, raw_value in entries.items():
        key = _pickup_key(raw_key)
        item = by_id.get(key)
        if item is None:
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


def _pickup_details(items, parsed, totals, credited=None):
    credited = credited or {}
    details = []
    for item_id, delta in parsed.items():
        item = next(item for item in items if item.pk == item_id)
        before = totals.get(item.pk, 0)
        after = before + delta
        item_credited = credited.get(item.pk, 0)
        expected = max(getattr(item, "effective_quantity", item.quantity) - item_credited, 0)
        details.append({
            "order_item_id": str(item.pk), "product_name": item.product_name,
            "unit_name": item.unit_name, "unit_abbreviation": item.unit_abbreviation,
            "ordered_quantity": getattr(item, "effective_quantity", item.quantity),
            "original_quantity": item.quantity, "credited_quantity": item_credited,
            "quantity": delta, "quantity_delta": delta,
            "picked_before": before, "picked_after": after,
            "open_after": max(expected - after, 0),
            "over_after": max(after - expected, 0),
        })
    return details


def _pickup_state(order, items, totals, credited=None):
    credited = credited or {}
    return bool(items) and all(
        totals.get(item.pk, 0) + credited.get(item.pk, 0)
        >= getattr(item, "effective_quantity", item.quantity)
        for item in items
    )


def _validate_handover_totals(items, parsed, totals, credited=None):
    credited = credited or {}
    after_totals = dict(totals)
    for item_id, quantity in parsed.items():
        item = next(item for item in items if item.pk == item_id)
        effective = getattr(item, "effective_quantity", item.quantity)
        item_credited = credited.get(item.pk, 0)
        allowed = max(effective - item_credited, 0)
        new_value = totals.get(item.pk, 0) + quantity
        if new_value > allowed:
            raise ValidationError(
                f"Menge für „{item.product_name}“ überschreitet die bestellte Menge "
                f"({allowed} nach Gutschrift). Bitte ausdrückliche Korrektur verwenden.",
            )
        after_totals[item.pk] = new_value
    return after_totals


def _validate_correction_totals(items, parsed, totals, credited=None):
    credited = credited or {}
    after_totals = dict(totals)
    for item_id, delta in parsed.items():
        item = next(item for item in items if item.pk == item_id)
        new_value = totals.get(item.pk, 0) + delta
        if new_value < 0:
            raise ValidationError("Abholmenge darf nicht negativ werden.")
        if new_value > POSITIVE_QUANTITY_MAX:
            raise ValidationError("Abholmenge überschreitet die zulässige Höchstmenge.")
        item_credited = credited.get(item.pk, 0)
        if item_credited:
            effective = getattr(item, "effective_quantity", item.quantity)
            allowed = max(effective - item_credited, 0)
            if new_value > allowed:
                raise ValidationError(
                    f"Abholmenge für „{item.product_name}“ überschreitet die bestellte Menge "
                    f"({allowed} nach Gutschrift).",
                )
        after_totals[item.pk] = new_value
    return after_totals


def _apply_pickup_transition(order, items, after_totals, actor, now, credited=None):
    was_fulfilled = order.status == "fulfilled"
    full = _pickup_state(order, items, after_totals, credited)
    reopened = was_fulfilled and not full
    newly_fulfilled = not was_fulfilled and full
    any_credited = any((credited or {}).values())
    if reopened:
        order.status = "confirmed"
        order.pickup_status = "ready"
        order.fulfilled_by = None
        order.fulfilled_at = None
    elif newly_fulfilled:
        order.status = "fulfilled"
        order.pickup_status = "shortfall" if any_credited else "collected"
        order.fulfilled_by = actor
        order.fulfilled_at = now
    return full, reopened, newly_fulfilled


def _pickup_options(options, *, required_reason=False):
    allowed = {"note", "submission_id", "reason"}
    if not set(options) <= allowed:
        raise TypeError("Ungültige Optionen für die Abholung.")
    if required_reason or "reason" in options:
        reason = _require_reason(options.get("reason"))
    else:
        reason = ""
    return reason, _clean_text(options.get("note", ""), MAX_TEXT, "Notiz ist zu lang."), options.get("submission_id")


def _audit_pickup(actor, campaign, order, action, *, details):
    return _order_audit(actor, action, {
        "order_number": order.order_number, "campaign_title": campaign.title,
        "status": order.status, "pickup_status": order.pickup_status,
        **_member_details(order.member), "actor_is_member": False,
        **details,
    }, campaign=campaign, order=order)


@transaction.atomic
def record_pickup(request, order_id, expected, quantities, **options):
    """Document a partial or full handover; never exceed ordered quantities."""
    actor = _lock_actor(request)
    _reason, note, submission_id = _pickup_options(options)
    order, campaign, _member = _load_pickup_order_locked(request, actor, order_id)
    items, totals, credited = _order_items_and_totals(order)
    parsed = _pickup_entries(quantities, items, kind="handover")
    submission = _required_submission_key(submission_id)
    request_digest = _digest({
        "kind": "handover", "order_id": str(order.pk), "note": note,
        "entries": _entry_payload(parsed),
    })
    existing = OrderPickup.objects.select_for_update().filter(submission_id=submission).first()
    if existing is not None:
        if (
            existing.order_id != order.pk or existing.kind != "handover"
            or not constant_time_compare(bytes(existing.submission_digest), request_digest)
        ):
            raise ValidationError("Vorgang wurde bereits mit anderen Angaben verwendet.")
        return existing
    if order.status != "confirmed" or order.pickup_status != "ready":
        raise ValidationError(
            "Nur abholbereite bestätigte Bestellungen können als abgeholt dokumentiert werden.",
        )
    if type(expected) is not int or expected != order.revision:
        raise ValidationError("Die Bestellung wurde inzwischen geändert. Bitte neu laden.")
    after_totals = _validate_handover_totals(items, parsed, totals, credited)
    now = timezone.now()
    pickup = OrderPickup.objects.create(
        order=order, kind="handover", reason="", note=note,
        submission_id=submission, submission_digest=request_digest, actor=actor,
    )
    with allow_document_child_inserts():
        OrderPickupLine.objects.bulk_create([
            OrderPickupLine(pickup=pickup, order_item_id=item_id, quantity_delta=quantity)
            for item_id, quantity in parsed.items()
        ])
    full, _reopened, _newly = _apply_pickup_transition(
        order, items, after_totals, actor, now, credited,
    )
    order.revision += 1
    order.save()
    _bump_order_campaign_revision(campaign)
    if full:
        close_order_notices_locked(
            order, actor,
            "shortfall" if order.pickup_status == "shortfall" else "pickup_completed",
        )
    open_total = sum(
        max(
            getattr(item, "effective_quantity", item.quantity)
            - credited.get(item.pk, 0) - after_totals.get(item.pk, 0), 0,
        )
        for item in items
    )
    over_total = sum(
        max(
            after_totals.get(item.pk, 0)
            - max(getattr(item, "effective_quantity", item.quantity) - credited.get(item.pk, 0), 0),
            0,
        )
        for item in items
    )
    if full and order.pickup_status == "shortfall":
        action = "order_shortfall_settled"
    else:
        action = "order_collected" if full else "order_partial_pickup"
    _audit_pickup(actor, campaign, order, action, details={
        "completion_reason": "shortfall" if action == "order_shortfall_settled" else "",
        "note": note, "partial": not full,
        "fulfilled_at": _iso(now) if full else None,
        "items": _pickup_details(items, parsed, totals, credited),
        "open_total": open_total,
        "over_total": over_total,
    })
    return pickup


@transaction.atomic
def correct_pickup(request, order_id, expected, deltas, **options):
    """Append an explicit pickup correction; may reduce/reopen or explicitly exceed."""
    actor = _lock_actor(request)
    reason, _note, submission_id = _pickup_options(options, required_reason=True)
    order, campaign, _member = _load_pickup_order_locked(request, actor, order_id)
    items, totals, credited = _order_items_and_totals(order)
    parsed = _pickup_entries(deltas, items, kind="correction")
    submission = _required_submission_key(submission_id)
    request_digest = _digest({
        "kind": "correction", "order_id": str(order.pk), "reason": reason,
        "entries": _entry_payload(parsed),
    })
    existing = OrderPickup.objects.select_for_update().filter(submission_id=submission).first()
    if existing is not None:
        if (
            existing.order_id != order.pk or existing.kind != "correction"
            or not constant_time_compare(bytes(existing.submission_digest), request_digest)
        ):
            raise ValidationError("Vorgang wurde bereits mit anderen Angaben verwendet.")
        return existing
    if order.status not in {"confirmed", "fulfilled"}:
        raise ValidationError("Abholung kann in diesem Bestellstatus nicht korrigiert werden.")
    if order.status == "confirmed" and order.pickup_status != "ready":
        raise ValidationError("Die Bestellung ist noch nicht abholbereit.")
    if type(expected) is not int or expected != order.revision:
        raise ValidationError("Die Bestellung wurde inzwischen geändert. Bitte neu laden.")
    after_totals = _validate_correction_totals(items, parsed, totals, credited)
    would_reopen = order.status == "fulfilled" and not _pickup_state(
        order, items, after_totals, credited,
    )
    if would_reopen and campaign.status in {"completed", "cancelled"}:
        raise ValidationError(
            "Abholung kann nicht wieder geöffnet werden: Die Kampagne ist abgeschlossen "
            "oder storniert. Bitte zuerst Kampagnenstatus und Abrechnung klären.",
        )
    now = timezone.now()
    pickup = OrderPickup.objects.create(
        order=order, kind="correction", reason=reason, note="",
        submission_id=submission, submission_digest=request_digest, actor=actor,
    )
    with allow_document_child_inserts():
        OrderPickupLine.objects.bulk_create([
            OrderPickupLine(pickup=pickup, order_item_id=item_id, quantity_delta=delta)
            for item_id, delta in parsed.items()
        ])
    _full, reopened, newly_fulfilled = _apply_pickup_transition(
        order, items, after_totals, actor, now, credited,
    )
    order.revision += 1
    order.save()
    _bump_order_campaign_revision(campaign)
    if newly_fulfilled:
        close_order_notices_locked(
            order, actor,
            "shortfall" if order.pickup_status == "shortfall" else "pickup_completed",
        )
    open_total = sum(
        max(
            getattr(item, "effective_quantity", item.quantity)
            - credited.get(item.pk, 0) - after_totals.get(item.pk, 0), 0,
        )
        for item in items
    )
    over_total = sum(
        max(
            after_totals.get(item.pk, 0)
            - max(getattr(item, "effective_quantity", item.quantity) - credited.get(item.pk, 0), 0),
            0,
        )
        for item in items
    )
    _audit_pickup(actor, campaign, order, "order_pickup_corrected", details={
        "reason": reason, "reopened": reopened, "newly_fulfilled": newly_fulfilled,
        "fulfilled_at": _iso(order.fulfilled_at) if order.status == "fulfilled" else None,
        "items": _pickup_details(items, parsed, totals, credited),
        "open_total": open_total,
        "over_total": over_total,
    })
    return pickup


def record_full_pickup_locked(order, actor, note=""):
    """Create the full handover record for the existing mark_collected path.

    Caller already holds RoleControl, campaign/member/order locks and has
    checked status, revision and member scope. Order state/audit stay with the
    existing orders service path. Credited shortfalls need no fictional pickup.
    """
    items, totals, credited = _order_items_and_totals(order)
    lines = []
    for item in items:
        remaining = max(
            getattr(item, "effective_quantity", item.quantity)
            - credited.get(item.pk, 0) - totals.get(item.pk, 0), 0,
        )
        if remaining:
            lines.append((item.pk, remaining))
    if not lines:
        details = []
        for item in items:
            item_credited = credited.get(item.pk, 0)
            effective = getattr(item, "effective_quantity", item.quantity)
            if item_credited:
                details.append({
                    "order_item_id": str(item.pk), "product_name": item.product_name,
                    "unit_name": item.unit_name, "unit_abbreviation": item.unit_abbreviation,
                    "ordered_quantity": effective, "original_quantity": item.quantity,
                    "credited_quantity": item_credited,
                    "quantity": 0, "quantity_delta": 0,
                    "picked_before": totals.get(item.pk, 0),
                    "picked_after": totals.get(item.pk, 0),
                    "open_after": 0,
                    "over_after": max(
                        totals.get(item.pk, 0) - max(effective - item_credited, 0), 0,
                    ),
                })
        if not details:
            raise ValidationError("Die Bestellung ist bereits vollständig abgeholt.")
        return None, details
    submission = uuid4()
    digest = _digest({
        "kind": "handover", "order_id": str(order.pk), "note": note,
        "entries": [[str(item_id), quantity] for item_id, quantity in sorted(lines, key=lambda p: str(p[0]))],
    })
    pickup = OrderPickup.objects.create(
        order=order, kind="handover", reason="", note=note,
        submission_id=submission, submission_digest=digest, actor=actor,
    )
    with allow_document_child_inserts():
        OrderPickupLine.objects.bulk_create([
            OrderPickupLine(pickup=pickup, order_item_id=item_id, quantity_delta=quantity)
            for item_id, quantity in lines
        ])
    return pickup, _pickup_details(items, dict(lines), totals, credited)


# --- Order notice closing -----------------------------------------------------

NOTICE_CLOSE_REASONS = {
    "order_cancelled": ("Bestellung storniert", "order_cancelled", "order_cancelled"),
    "pickup_completed": ("Abholung abgeschlossen", "pickup_completed", "pickup_completed"),
    "shortfall": ("Fehlmenge ausgeglichen", "shortfall", "shortfall"),
}


def close_order_notices_locked(order, actor, reason):
    """Close pending pickup notices/jobs when the order is cancelled or fully picked up."""
    if reason not in NOTICE_CLOSE_REASONS:
        raise ValidationError("Ungültiger Abschlussgrund für die Abholmitteilung.")
    label, error_code, close_reason = NOTICE_CLOSE_REASONS[reason]
    candidates = list(
        OrderNotice.objects.filter(order=order, state="pending").values("pk", "mail_event"),
    )
    event_ids = sorted(
        {row["mail_event"] for row in candidates if row["mail_event"] is not None}, key=str,
    )
    # Unified lock order: OutboxMessage first, then OrderNotice (matches retention/maintain).
    locked_jobs = (
        {job.pk: job for job in OutboxMessage.objects.select_for_update().filter(
            pk__in=event_ids,
        ).order_by("pk")}
        if event_ids else {}
    )
    notices = list(
        OrderNotice.objects.select_for_update().filter(order=order, state="pending").order_by("pk"),
    )
    now = timezone.now()
    closed = []
    for notice in notices:
        job_state = ""
        if notice.mail_event:
            job = locked_jobs.get(notice.mail_event)
            if job is not None:
                if job.state in {"pending", "dead", "sending"}:
                    job.state = "cancelled"
                    job.error_code = error_code
                    job.encrypted_payload = ""
                    job.lease_until = None
                    job.lease_token = None
                    job.save(update_fields=[
                        "state", "error_code", "encrypted_payload", "lease_until",
                        "lease_token", "updated_at",
                    ])
                    notice.mail_state = "cancelled"
                    notice.mail_error = error_code
                elif job.state in {"sent", "expired", "uncertain", "cancelled"}:
                    notice.mail_state = job.state
                    notice.mail_error = job.error_code or notice.mail_error
                job_state = job.state
        previous_state, previous_mail_state = notice.state, notice.mail_state
        notice.state = "done"
        notice.completed_by = actor
        notice.completed_at = now
        notice.note = label
        notice.close_reason = close_reason
        notice.revision += 1
        notice.save(update_fields=[
            "state", "completed_by", "completed_at", "note", "revision", "mail_state",
            "mail_error", "close_reason",
        ])
        _order_audit(actor, "order_pickup_notice_closed", {
            "order_number": order.order_number, "campaign_title": order.campaign.title,
            "notice_id": str(notice.pk), "recipient_kind": notice.recipient_kind,
            "reason": reason, "reason_label": label,
            "previous_state": previous_state, "previous_mail_state": previous_mail_state,
            "job_state": job_state, "note": label,
            **_member_details(order.member), "actor_is_member": False,
        }, campaign=order.campaign, order=order)
        closed.append(notice)
    return closed


# --- Manual pickup notice completion -----------------------------------------


def _load_notice_locked(notice_id):
    key = _as_uuid(notice_id)
    if key is None:
        raise PermissionDenied
    event = OrderNotice.objects.filter(pk=key).values_list("mail_event", flat=True).first()
    job = OutboxMessage.objects.select_for_update().filter(pk=event).first() if event else None
    notice = (
        OrderNotice.objects.select_for_update(of=("self",))
        .select_related("order", "order__campaign", "order__member")
        .filter(pk=key)
        .first()
    )
    return notice, job


def _check_manual_job(job):
    if job is None:
        return ""
    if job.state in {"sending", "sent"} or job.kind != "order_pickup_ready":
        raise ValidationError("Der Mailauftrag ist noch aktiv oder wurde bereits angenommen.")
    if job.state in {"uncertain", "cancelled", "expired"}:
        return job.state
    if job.state == "pending" and job.expires_at > timezone.now():
        raise ValidationError("Der Mailauftrag ist noch aktiv.")
    if job.state in {"pending", "dead"}:
        job.state = "cancelled"
        job.error_code = "manual_delivery"
        job.encrypted_payload = ""
        job.save(update_fields=["state", "error_code", "encrypted_payload", "updated_at"])
        return "cancelled"
    return job.state


@transaction.atomic
def complete_manual_notice(request, notice_id, expected, note):
    actor = _lock_actor(request)
    notice, job = _load_notice_locked(notice_id)
    if notice is None:
        raise PermissionDenied
    access.require_campaign(request, actor, notice.order.campaign)
    access.require_member_scope(request, notice.order.member)
    if notice.state != "pending":
        raise ValidationError("Diese Mitteilungsaufgabe ist nicht mehr offen.")
    if type(expected) is not int or expected != notice.revision:
        raise ValidationError("Die Mitteilungsaufgabe wurde inzwischen geändert. Bitte neu laden.")
    note = _clean_text(note, MAX_TEXT, "Nachweis ist zu lang.")
    if not note:
        raise ValidationError("Bitte einen kurzen Nachweis angeben.")
    from . import selectors

    if not selectors.manual_order_notices().filter(pk=notice.pk).exists():
        raise ValidationError("Diese Mitteilungsaufgabe ist nicht mehr offen.")
    job_state = _check_manual_job(job)
    notice.state = "done"
    notice.completed_by = actor
    notice.completed_at = timezone.now()
    notice.note = note
    notice.close_reason = "manual"
    notice.revision += 1
    if job_state == "cancelled":
        notice.mail_state = "cancelled"
        notice.mail_error = "manual_delivery"
    notice.save(update_fields=[
        "state", "completed_by", "completed_at", "note", "revision", "mail_state",
        "mail_error", "close_reason",
    ])
    _order_audit(actor, "order_pickup_notice_handled", {
        "order_number": notice.order.order_number,
        "campaign_title": notice.order.campaign.title,
        "notice_id": str(notice.pk), "recipient_kind": notice.recipient_kind,
        "note": note, **_member_details(notice.order.member), "actor_is_member": False,
    }, campaign=notice.order.campaign, order=notice.order)
    return notice
