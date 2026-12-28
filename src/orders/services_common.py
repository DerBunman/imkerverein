"""Shared guards, audit and confirmation primitives for orders domain services.

The low-level authorization, audit, quantity and confirmation helpers live here
so the focused order service modules share one implementation. Existing callers
and tests keep importing them through ``orders.services``.
"""
from datetime import date, timedelta
from uuid import UUID

from django.core.exceptions import PermissionDenied, ValidationError
from django.utils import timezone

from accounts import role_admin
from members import member_admin
from members.models import Member
from payments import ledger

from . import access, pricing
from .models import Campaign, CampaignProduct, Order, OrderAudit, apply_effective_quantities

MAX_TEXT = 10000


def _lock_actor(request):
    role_admin.lock_control()
    actor = access.actor(request, lock=True)
    if actor is None:
        raise PermissionDenied
    return actor


def _require_global(request, actor):
    if access.object_scopes_for(request, actor) is not None:
        raise PermissionDenied


def _require_campaign_scope(request, actor, campaign):
    if not access.can_manage_campaign_for(request, actor, campaign):
        raise PermissionDenied


def _require_member_scope(request, member):
    if not (member_admin.allowed(request, member, member_admin.READ)
            or member_admin.allowed(request, member, member_admin.MANAGE)):
        raise PermissionDenied


def _actor_member(actor, member):
    return bool(actor is not None and member is not None and member.user_id == actor.pk)


def _iso(value):
    if value is None:
        return None
    if isinstance(value, (date,)) and not hasattr(value, "hour"):
        return value.isoformat()
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _member_details(member):
    return {"member_name": member.display_name, "member_number": member.member_number}


def _audit(actor, action, details, *, campaign=None, order=None):
    clean = {}
    for key, value in details.items():
        if value is None or isinstance(value, (str, int, float, bool, dict, list, tuple)):
            clean[key] = value
        else:
            clean[key] = _iso(value)
    return OrderAudit.objects.create(
        actor=actor, action=action, details=clean, campaign=campaign, order=order,
    )


def _clean_text(value, max_length, message):
    value = (value or "").strip()
    if len(value) > max_length:
        raise ValidationError(message)
    return value


def _require_reason(reason, *, required=True, default="", max_length=300):
    value = (reason or "").strip()
    if required and not value:
        raise ValidationError("Bitte einen Grund angeben.")
    if not value:
        value = default
    if len(value) > max_length:
        raise ValidationError("Grund ist zu lang.")
    return value


def _bump_campaign_revision(campaign):
    campaign.revision += 1
    campaign.save(update_fields=["revision", "updated_at"])


def _uuid(value):
    try:
        return UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


_BLANK_QUANTITIES = (None, "", "0", 0)


def _parse_order_quantity(raw):
    if raw in _BLANK_QUANTITIES:
        return None
    quantity = raw
    if isinstance(quantity, str):
        quantity = quantity.strip()
        if not quantity:
            return None
        try:
            quantity = int(quantity)
        except ValueError:
            raise ValidationError("Menge muss eine positive ganze Zahl sein.") from None
    if type(quantity) is not int or quantity < 1:
        raise ValidationError("Menge muss eine positive ganze Zahl sein.")
    return quantity


def _validated_line_quantity(product_row, raw):
    quantity = _parse_order_quantity(raw)
    if quantity is None:
        return None
    pricing.validate_quantity(quantity)
    if quantity < product_row.min_quantity:
        raise ValidationError(f"Mindestmenge für „{product_row.product.name}“: {product_row.min_quantity}.")
    if product_row.max_quantity is not None and quantity > product_row.max_quantity:
        raise ValidationError(f"Höchstmenge für „{product_row.product.name}“: {product_row.max_quantity}.")
    return quantity


def _normalize_items(campaign, quantities):
    if not isinstance(quantities, dict):
        raise ValidationError("Ungültige Mengenangaben.")
    rows = {
        str(row.pk): row for row in CampaignProduct.objects.filter(campaign=campaign).select_related(
            "product", "product__category", "product__unit", "product__supplier",
        ).prefetch_related("tiers")
    }
    selected = []
    for key, raw in quantities.items():
        product_row = rows.get(str(key))
        if product_row is None:
            raise ValidationError("Unbekanntes Produkt für diese Kampagne.")
        quantity = _validated_line_quantity(product_row, raw)
        if quantity is not None:
            selected.append((product_row, quantity))
    if not selected:
        raise ValidationError("Bitte mindestens eine Menge größer als 0 angeben.")
    selected.sort(key=lambda pair: (pair[0].position, str(pair[0].pk)))
    return selected


def _item_details(item):
    quantity = getattr(item, "effective_quantity", item.quantity)
    unit_price = item.unit_price_cents
    if quantity != item.quantity and unit_price is not None:
        line_total = quantity * unit_price
    else:
        line_total = item.line_total_cents
    return {
        "product_name": item.product_name, "supplier_name": item.supplier_name,
        "unit_name": item.unit_name, "unit_abbreviation": item.unit_abbreviation,
        "quantity": quantity, "original_quantity": item.quantity,
        "correction_quantity": getattr(item, "correction_quantity", 0),
        "unit_price_cents": unit_price, "line_total_cents": line_total,
    }


def _items_details(order):
    items = apply_effective_quantities(list(order.items.all().order_by("pk")))
    return [_item_details(item) for item in items]


def _calculate_due(campaign, today):
    if campaign.payment_due_mode == Campaign.PaymentDueMode.FIXED_DATE:
        if campaign.payment_due_on is None:
            raise ValidationError("Keine Zahlungsfälligkeit konfiguriert.")
        return campaign.payment_due_on
    if campaign.payment_due_days is None:
        raise ValidationError("Keine Zahlungsfrist konfiguriert.")
    return today + timedelta(days=campaign.payment_due_days)


def _order_description(campaign, order_number):
    return f"Sammelbestellung {campaign.title} ({order_number})"[:180]


def _fixed_prices(items):
    lines = []
    for product_row, quantity in items:
        if product_row.fixed_unit_price_cents is None:
            raise ValidationError(f"Für „{product_row.product.name}“ fehlt ein Fixpreis.")
        lines.append((quantity, product_row.fixed_unit_price_cents))
    return pricing.exact_total(lines)


def _submission_key(submission_id):
    if submission_id is None or isinstance(submission_id, UUID):
        return submission_id
    key = _uuid(submission_id)
    if key is None:
        raise ValidationError("Ungültige Vorgangskennung.")
    return key


def _load_order_locked(request, actor, order_id, *, admin, lock_campaign=True):
    key = _uuid(order_id)
    if key is None:
        raise PermissionDenied
    preview = Order.objects.filter(pk=key).values("campaign_id", "member_id").first()
    if preview is None:
        raise PermissionDenied
    campaign = Campaign.objects.select_for_update().get(pk=preview["campaign_id"]) if lock_campaign else Campaign.objects.get(pk=preview["campaign_id"])
    if admin:
        _require_campaign_scope(request, actor, campaign)
    member = Member.objects.select_for_update().get(pk=preview["member_id"])
    order = Order.objects.select_for_update(of=("self",)).select_related(
        "campaign", "member", "payment_receivable",
    ).get(pk=key)
    return order, campaign, member


def _confirm_reserved_order(order, actor, *, now, reason, source, campaign=None):
    campaign = campaign or order.campaign
    today = timezone.localdate(now)
    items = list(order.items.select_related("campaign_product").order_by("pk"))
    if not items:
        raise ValidationError("Bestellung enthält keine Positionen.")
    priced = []
    lines = []
    for item in items:
        price = item.campaign_product.final_unit_price_cents
        if price is None:
            raise ValidationError(f"Endpreis für „{item.product_name}“ fehlt.")
        line_total = pricing.validate_line(item.quantity, price)
        priced.append((item, price, line_total))
        lines.append((item.quantity, price))
    total_cents = pricing.exact_total(lines)
    due_on = _calculate_due(campaign, today)
    for item, price, line_total in priced:
        item.unit_price_cents = price
        item.line_total_cents = line_total
        item.save(update_fields=["unit_price_cents", "line_total_cents"])
    receivable = ledger.issue_receivable(
        member=order.member, source="orders:order", reference=order.order_number,
        amount_cents=total_cents, description=_order_description(campaign, order.order_number),
        due_on=due_on, actor=actor,
    )
    order.status = "confirmed"
    order.pickup_status = "not_ready"
    order.total_cents = total_cents
    order.due_on = due_on
    order.payment_receivable = receivable
    order.confirmed_by = actor
    order.confirmed_at = now
    order.revision += 1
    order.save()
    _bump_campaign_revision(campaign)
    details = {
        "order_number": order.order_number, "campaign_title": campaign.title,
        "status": order.status, "source": source, "reason": reason,
        "items": _items_details(order), "total_cents": total_cents, "due_on": _iso(due_on),
        "receivable_reference": order.order_number,
        **_member_details(order.member), "actor_is_member": _actor_member(actor, order.member),
    }
    audit = _audit(actor, "order_confirmed", details, campaign=campaign, order=order)
    from notifications import inbox

    inbox.notify_member(
        order.member, "order_confirmed", target_id=str(order.pk),
        event_key=f"order-confirmed:{audit.pk}",
    )
    return order
