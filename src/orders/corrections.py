"""Confirmed-order amendment previews and correction services for collective orders."""
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from members.models import Member
from members.selectors import active_member, member_rights_suspended
from payments import balances, ledger

from . import pricing, selectors
from .eligibility import member_orders_eligible
from .models import (
    MAX_CENTS,
    MAX_QUANTITY,
    Campaign,
    CampaignProduct,
    OrderAmendment,
    OrderItem,
    OrderItemCorrection,
    allow_confirmed_amendment,
    allow_pending_amendment,
    apply_effective_quantities,
)
from .services_common import (
    _actor_member,
    _audit,
    _bump_campaign_revision,
    _fixed_prices,
    _items_details,
    _load_order_locked,
    _lock_actor,
    _member_details,
    _normalize_items,
    _require_member_scope,
    _require_reason,
)

ORDER_AMENDMENT_SALT = "orders.amendment.preview.v1"
ORDER_AMENDMENT_MAX_AGE = 1800


def _amendment_preview_identity(actor, order, campaign, quantities):
    if order.status == "confirmed":
        allow_positions = campaign.price_mode == Campaign.PriceMode.FIXED
        rows, new_total = _confirmed_target_rows(
            order, quantities, allow_new=allow_positions, allow_remove=True,
        )
        quantities_payload = sorted(
            [
                [str(row["campaign_product_id"]), row["after_quantity"]]
                for row in rows
            ],
            key=lambda value: value[0],
        )
        return {
            "v": 2,
            "actor_id": str(actor.pk),
            "order_id": str(order.pk),
            "order_revision": order.revision,
            "confirmed": True,
            "price_mode": campaign.price_mode,
            "finalized": campaign.prices_finalized_at is not None,
            "quantities": quantities_payload,
            "total_cents": new_total,
            "min_total_cents": new_total,
            "max_total_cents": new_total,
        }, rows
    items = _normalize_items(campaign, quantities)
    quantities_payload = sorted(
        [[str(row.pk), quantity] for row, quantity in items],
        key=lambda value: value[0],
    )
    if campaign.price_mode == Campaign.PriceMode.VARIABLE:
        low_total, high_total = pricing.expected_total_range(items)
        total_cents = None
    else:
        total_cents = _fixed_prices(items)
        low_total = high_total = total_cents
    return {
        "v": 1,
        "actor_id": str(actor.pk),
        "order_id": str(order.pk),
        "order_revision": order.revision,
        "confirmed": False,
        "price_mode": campaign.price_mode,
        "finalized": campaign.prices_finalized_at is not None,
        "quantities": quantities_payload,
        "total_cents": total_cents,
        "min_total_cents": low_total,
        "max_total_cents": high_total,
    }, items


def _verify_amendment_preview(token, identity):
    if not isinstance(token, str) or not token.strip():
        raise ValidationError(
            "Bitte zuerst die Vorschau der geänderten Mengen und Preise berechnen und bestätigen.",
        )
    try:
        submitted = signing.loads(
            token, salt=ORDER_AMENDMENT_SALT, max_age=ORDER_AMENDMENT_MAX_AGE,
        )
    except signing.BadSignature:
        raise ValidationError(
            "Die Vorschau ist abgelaufen oder ungültig. Bitte neu berechnen.",
        ) from None
    if submitted != identity:
        raise ValidationError(
            "Die Vorschau passt nicht zu den aktuellen Angaben oder dem Bestellstand. Bitte neu berechnen.",
        )


@transaction.atomic
def order_amendment_preview(request, order_id, expected, quantities, *, admin=False):
    actor = _lock_actor(request)
    if admin:
        order, campaign, member = _load_order_locked(request, actor, order_id, admin=True)
        _require_member_scope(request, member)
    else:
        member_current = Member.objects.filter(user_id=actor.pk).first()
        if member_current is None or not active_member(member_current, timezone.localdate()):
            raise PermissionDenied
        order, campaign, member = _load_order_locked(request, actor, order_id, admin=False)
        if order.member_id != member_current.pk:
            raise PermissionDenied
        if member_rights_suspended(member):
            raise ValidationError("Mitgliedsrechte ruhen derzeit.")
    if type(expected) is not int or expected != order.revision:
        raise ValidationError("Die Bestellung wurde inzwischen geändert. Bitte neu laden.")
    identity, _data = _amendment_preview_identity(actor, order, campaign, quantities)
    token = signing.dumps(identity, salt=ORDER_AMENDMENT_SALT, compress=True)
    return {"preview_token": token, "identity": identity}


def _parse_confirmed_quantity(raw, *, allow_zero=False, blank_is_zero=False):
    if raw in (None, ""):
        return 0 if blank_is_zero and allow_zero else None
    value = raw
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            value = int(text)
        except ValueError:
            raise ValidationError("Menge muss eine ganze Zahl sein.") from None
    if type(value) is not int:
        raise ValidationError("Menge muss eine ganze Zahl sein.")
    if value < 0 or value > MAX_QUANTITY:
        raise ValidationError("Menge liegt außerhalb des zulässigen Bereichs.")
    if value == 0 and not allow_zero:
        raise ValidationError("Menge muss eine positive ganze Zahl sein.")
    return value


def _confirmed_target_rows(order, quantities, *, allow_new=False, allow_remove=False):
    if not isinstance(quantities, dict):
        raise ValidationError("Ungültige Mengenangaben.")
    items = apply_effective_quantities(list(
        order.items.select_related(
            "campaign_product", "campaign_product__product",
            "campaign_product__product__unit",
        ).order_by("pk"),
    ))
    if not items:
        raise ValidationError("Bestellung enthält keine Positionen.")
    by_key = {str(item.campaign_product_id): item for item in items}
    normalized = {}
    for raw_key, raw_value in quantities.items():
        key = str(raw_key)
        normalized[key] = raw_value
    new_product_rows = {}
    new_keys = [key for key in normalized if key not in by_key]
    if new_keys:
        if not allow_new:
            for key in new_keys:
                if _parse_confirmed_quantity(normalized[key], allow_zero=True) not in (None, 0):
                    raise ValidationError(
                        "Nach Bestätigung können nur bestehende Positionen in der Menge korrigiert werden; "
                        "neue Produkte sind nicht zulässig.",
                    )
        else:
            product_rows = {
                str(row.pk): row for row in CampaignProduct.objects.filter(
                    campaign=order.campaign,
                ).select_related(
                    "product", "product__category", "product__supplier", "product__unit",
                )
            }
            for key in new_keys:
                quantity = _parse_confirmed_quantity(normalized[key])
                if quantity is None or quantity == 0:
                    continue
                product_row = product_rows.get(key)
                if product_row is None:
                    raise ValidationError("Unbekanntes Produkt für diese Bestellung.")
                new_product_rows[key] = product_row
    rows = []
    lines = []
    for item in items:
        key = str(item.campaign_product_id)
        before = item.effective_quantity
        quantity = before
        if key in normalized:
            parsed = _parse_confirmed_quantity(
                normalized[key], allow_zero=allow_remove, blank_is_zero=allow_remove,
            )
            if parsed is not None:
                quantity = parsed
        product_row = item.campaign_product
        price = item.unit_price_cents
        if type(price) is not int or not 1 <= price <= MAX_CENTS:
            raise ValidationError(f"Einzelpreis für „{item.product_name}“ fehlt.")
        if quantity == 0:
            line_total = 0
        else:
            pricing.validate_quantity(quantity)
            if quantity < product_row.min_quantity:
                raise ValidationError(f"Mindestmenge für „{item.product_name}“: {product_row.min_quantity}.")
            if product_row.max_quantity is not None and quantity > product_row.max_quantity:
                raise ValidationError(f"Höchstmenge für „{item.product_name}“: {product_row.max_quantity}.")
            line_total = pricing.validate_line(quantity, price)
            lines.append((quantity, price))
        delta = quantity - before
        rows.append({
            "item": item, "campaign_product_id": product_row.pk,
            "product_row": product_row,
            "before_quantity": before, "after_quantity": quantity,
            "quantity_delta": delta,
            "unit_price_cents": price, "line_total_cents": line_total,
            "amount_delta_cents": delta * price,
        })
    for key in sorted(
        new_product_rows,
        key=lambda value: (
            new_product_rows[value].position, str(new_product_rows[value].pk),
        ),
    ):
        product_row = new_product_rows[key]
        quantity = _parse_confirmed_quantity(normalized[key])
        if quantity is None or quantity == 0:
            continue
        if quantity < product_row.min_quantity:
            raise ValidationError(
                f"Mindestmenge für „{product_row.product.name}“: {product_row.min_quantity}.",
            )
        if product_row.max_quantity is not None and quantity > product_row.max_quantity:
            raise ValidationError(
                f"Höchstmenge für „{product_row.product.name}“: {product_row.max_quantity}.",
            )
        price = product_row.fixed_unit_price_cents
        if type(price) is not int or not 1 <= price <= MAX_CENTS:
            raise ValidationError(f"Einzelpreis für „{product_row.product.name}“ fehlt.")
        line_total = pricing.validate_line(quantity, price)
        lines.append((quantity, price))
        rows.append({
            "item": None, "campaign_product_id": product_row.pk,
            "product_row": product_row,
            "before_quantity": 0, "after_quantity": quantity,
            "quantity_delta": quantity,
            "unit_price_cents": price, "line_total_cents": line_total,
            "amount_delta_cents": quantity * price,
        })
    new_total = pricing.exact_total(lines)
    return rows, new_total


def confirmed_order_preview(order, quantities):
    from types import SimpleNamespace

    allow_new = order.campaign.price_mode == Campaign.PriceMode.FIXED
    try:
        rows, total_cents = _confirmed_target_rows(
            order, quantities, allow_new=allow_new, allow_remove=True,
        )
    except ValidationError as error:
        return {
            "rows": [], "errors": list(error.messages), "has_errors": True,
            "all_priced": False, "total_cents": None, "total_min_cents": None,
            "total_max_cents": None, "total_label": "Bitte Eingaben prüfen",
            "variable_pending": False,
        }
    preview_rows = []
    for row in rows:
        if row["after_quantity"] <= 0:
            continue
        item = row["item"]
        if item is None:
            product_row = row["product_row"]
            product = SimpleNamespace(
                name=product_row.product.name,
                category=SimpleNamespace(name=product_row.product.category.name),
                supplier=SimpleNamespace(name=product_row.product.supplier.name),
                unit=SimpleNamespace(
                    name=product_row.product.unit.name,
                    abbreviation=product_row.product.unit.abbreviation,
                ),
            )
            campaign_product = product_row
        else:
            product = SimpleNamespace(
                name=item.product_name,
                category=SimpleNamespace(name=item.category_name),
                supplier=SimpleNamespace(name=item.supplier_name),
                unit=SimpleNamespace(
                    name=item.unit_name, abbreviation=item.unit_abbreviation,
                ),
            )
            campaign_product = item.campaign_product
        preview_rows.append({
            "campaign_product": campaign_product,
            "product": product,
            "quantity": row["after_quantity"],
            "unit_price_cents": row["unit_price_cents"],
            "unit_price_min_cents": row["unit_price_cents"],
            "unit_price_max_cents": row["unit_price_cents"],
            "unit_price_label": pricing.money(row["unit_price_cents"]),
            "line_total_cents": row["line_total_cents"],
            "line_total_min_cents": row["line_total_cents"],
            "line_total_max_cents": row["line_total_cents"],
            "line_total_label": pricing.money(row["line_total_cents"]),
            "error": "",
        })
    label = pricing.money(total_cents)
    return {
        "rows": preview_rows, "errors": [], "has_errors": False,
        "all_priced": True, "total_cents": total_cents,
        "total_min_cents": total_cents, "total_max_cents": total_cents,
        "total_label": label, "variable_pending": False,
    }


def _new_confirmed_order_item(order, product_row, price):
    product = product_row.product
    return OrderItem.objects.create(
        order=order, campaign_product=product_row,
        product_name=product.name, category_name=product.category.name,
        supplier_name=product.supplier.name, unit_name=product.unit.name,
        unit_abbreviation=product.unit.abbreviation,
        quantity=0, unit_price_cents=price, line_total_cents=0,
    )


def _apply_confirmed_correction(
    actor, order, campaign, member, expected, quantities, reason, *,
    source, require_reason, member_orderable, error_prefix, preview_token="",
):
    if order.shortfall_credits.exists():
        raise ValidationError(
            f"{error_prefix}: Für die Bestellung wurde bereits eine Fehlmengen-Gutschrift erfasst.",
        )
    if member_orderable and (
        not member_orders_eligible(member, timezone.localdate())
        or not selectors.campaign_is_orderable(campaign)
    ):
        raise ValidationError("Die Bestellung kann derzeit nicht geändert werden.")
    from fulfillment.models import OrderPickup

    if order.pickup_status != "not_ready" or OrderPickup.objects.filter(order=order).exists():
        raise ValidationError("Bestellung kann nach begonnener Abholung nicht mehr geändert werden.")
    if type(expected) is not int or expected != order.revision:
        raise ValidationError("Die Bestellung wurde inzwischen geändert. Bitte neu laden.")
    if order.payment_receivable_id is None or order.total_cents is None:
        raise ValidationError("Bestellung hat keine verknüpfte Forderung.")
    if balances.assigned(order.payment_receivable) != 0:
        raise ValidationError(
            f"{error_prefix}: Die Forderung ist bereits zugeordnet. Bitte Finanzzuordnungen prüfen; "
            "es erfolgt keine automatische Erstattung.",
        )
    reason = _require_reason(
        reason, required=require_reason,
        default="" if require_reason else "Durch Mitglied geändert",
    )
    allow_positions = campaign.price_mode == Campaign.PriceMode.FIXED
    rows, new_total = _confirmed_target_rows(
        order, quantities, allow_new=allow_positions, allow_remove=True,
    )
    changed = [
        row for row in rows if row["quantity_delta"] != 0 or row["item"] is None
    ]
    if not changed:
        return order
    identity, _target_rows = _amendment_preview_identity(actor, order, campaign, quantities)
    _verify_amendment_preview(preview_token, identity)
    old_total = order.total_cents
    delta = new_total - old_total
    adjustment = None
    if delta:
        try:
            adjustment = ledger.adjust_receivable(
                receivable=order.payment_receivable, source="orders:amend",
                reference=f"{order.order_number}:{order.revision + 1}", delta_cents=delta,
                reason=f"Änderung Bestellung {order.order_number}: {reason}"[:300],
                actor=actor,
            )
        except ValidationError as error:
            raise ValidationError(
                f"{error_prefix}: Die Forderung ist bereits (teilweise) zugeordnet oder "
                "anderweitig verwendet. Bitte Finanzzuordnungen prüfen; es erfolgt keine automatische "
                "Erstattung. " + " ".join(error.messages),
            ) from error
    before = _items_details(order)
    amendment = OrderAmendment.objects.create(
        order=order, actor=actor, source=source, reason=reason,
        total_before_cents=old_total, total_after_cents=new_total, delta_cents=delta,
        adjustment=adjustment,
    )
    correction_details = []
    with allow_confirmed_amendment(order.pk), allow_pending_amendment(amendment.pk):
        for row in changed:
            item = row["item"]
            if item is None:
                item = _new_confirmed_order_item(order, row["product_row"], row["unit_price_cents"])
                row["item"] = item
                row["before_quantity"] = 0
            OrderItemCorrection.objects.create(
                amendment=amendment, order_item=item,
                quantity_delta=row["quantity_delta"], before_quantity=row["before_quantity"],
                after_quantity=row["after_quantity"], unit_price_cents=row["unit_price_cents"],
                amount_delta_cents=row["amount_delta_cents"],
            )
            correction_details.append({
                "order_item_id": str(item.pk), "product_name": item.product_name,
                "quantity_delta": row["quantity_delta"],
                "before_quantity": row["before_quantity"],
                "after_quantity": row["after_quantity"],
                "unit_price_cents": row["unit_price_cents"],
                "amount_delta_cents": row["amount_delta_cents"],
            })
        amendment.ensure_consistent()
        order.total_cents = new_total
        order.revision += 1
        order.save(update_fields=["total_cents", "revision", "updated_at"])
    _bump_campaign_revision(campaign)
    _audit(actor, "order_amended", {
        "order_number": order.order_number, "campaign_title": campaign.title,
        "before": before, "after": _items_details(order), "reason": reason,
        "total_before": old_total, "total_after": new_total,
        "adjustment_id": str(adjustment.pk) if adjustment else None,
        "adjustment_cents": delta if adjustment else 0,
        "receivable_reference": order.order_number if adjustment else None,
        "amendment_id": str(amendment.pk), "corrections": correction_details,
        "source": source, "price_mode": campaign.price_mode,
        **_member_details(member), "actor_is_member": _actor_member(actor, member),
    }, campaign=campaign, order=order)
    return order


def _update_confirmed_fixed_order(
    actor, order, campaign, member, expected, quantities, reason, preview_token="",  # nosec B107 - signed preview, not a password
):
    if campaign.price_mode != "fixed":
        raise ValidationError(
            "Nach der Preisfeststellung können Bestellungen nicht mehr geändert werden.",
        )
    return _apply_confirmed_correction(
        actor, order, campaign, member, expected, quantities, reason,
        source="member", require_reason=False, member_orderable=True,
        error_prefix="Änderung nicht möglich", preview_token=preview_token,
    )


def _update_confirmed_variable_order(
    actor, order, campaign, member, expected, quantities, reason, preview_token="",  # nosec B107 - signed preview, not a password
):
    return _apply_confirmed_correction(
        actor, order, campaign, member, expected, quantities, reason,
        source="verwaltung", require_reason=True, member_orderable=False,
        error_prefix="Korrektur nicht möglich", preview_token=preview_token,
    )
