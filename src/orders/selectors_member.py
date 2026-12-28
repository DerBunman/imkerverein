"""Member campaign, order, shortfall and invoice read projections (#53-#57)."""
from contextlib import contextmanager

from django.core.exceptions import PermissionDenied
from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone

from members.selectors import member_rights_suspended
from payments import balances
from payments.models import Receivable

from . import access, pricing
from .eligibility import eligibility_reason, member_orders_eligible
from .models import (
    Campaign,
    CampaignProduct,
    Order,
    OrderItem,
    OrderShortfallCredit,
    apply_effective_quantities,
)
from .selectors_common import _as_uuid, _payment_annotation, decorate_order
from .selectors_preview import (
    _item_price_labels,
    _snapshot_order_products,
    preview_for_campaign,
    preview_for_order_items,
)


def orderable_campaign_filter(now=None):
    """Open campaign window with prices not yet finalized."""
    now = now or timezone.now()
    return Q(
        status="open", order_opens_at__lte=now,
        order_closes_at__gt=now, prices_finalized_at__isnull=True,
    )


def open_member_campaigns(now=None):
    return Campaign.objects.filter(
        visibility="members",
    ).filter(orderable_campaign_filter(now)).order_by("order_closes_at", "title", "pk")


def member_campaign_access(request):
    member = access.current_member(request)
    if member is None:
        raise PermissionDenied
    reason = eligibility_reason(member, timezone.localdate())
    return member, {"eligible": not reason, "eligibility_reason": reason}


def campaign_products(campaign):
    return CampaignProduct.objects.filter(campaign=campaign).select_related(
        "product", "product__category", "product__unit", "product__supplier",
    ).prefetch_related("tiers").order_by("position", "pk")


def decorate_campaign_products(campaign, products):
    for row in products:
        unit = row.product.unit
        unit_label = f"{unit.name} ({unit.abbreviation})" if unit.abbreviation else unit.name
        if campaign.price_mode == "fixed":
            row.price_label = f"{pricing.money(row.fixed_unit_price_cents)} je {unit_label}"
        elif row.final_unit_price_cents is not None:
            row.price_label = f"{pricing.money(row.final_unit_price_cents)} je {unit_label}"
        else:
            row.price_label = "Staffelpreis nach Bestellschluss"
        tiers = list(row.tiers.all())
        row.tiers_list = tiers
        row.tier_labels = [
            f"ab {tier.min_quantity}: {pricing.money(tier.unit_price_cents)}"
            for tier in tiers
        ]
        row.fixed_price_label = pricing.money(row.fixed_unit_price_cents) if row.fixed_unit_price_cents else "—"
        row.final_price_label = pricing.money(row.final_unit_price_cents) if row.final_unit_price_cents else "—"
        row.max_label = f"Höchstens {row.max_quantity} {unit_label}" if row.max_quantity else ""
        row.min_label = f"Mindestens {row.min_quantity} {unit_label}" if row.min_quantity > 1 else ""
    return products


def member_campaign_detail_queryset(request, campaign_id):
    member, eligibility = member_campaign_access(request)
    if not eligibility["eligible"]:
        raise PermissionDenied
    key = _as_uuid(campaign_id)
    campaign = Campaign.objects.filter(pk=key).first() if key else None
    if campaign is None or campaign.visibility != "members":
        raise PermissionDenied
    now = timezone.now()
    orderable = campaign_is_orderable(campaign, now)
    if not orderable and (
        campaign.status not in {"closed", "fulfilling", "completed"}
        or not Order.objects.filter(member=member, campaign=campaign).exists()
    ):
        raise PermissionDenied
    products = list(campaign_products(campaign))
    return member, eligibility, campaign, products, orderable


def campaign_is_orderable(campaign, now=None):
    now = now or timezone.now()
    return (
        campaign.status == "open"
        and campaign.order_opens_at <= now < campaign.order_closes_at
        and campaign.prices_finalized_at is None
    )


def member_order_editable(order, member, now=None, *, eligible=None):
    """Whether the member may change this order in the open ordering phase."""
    if member is None or order.member_id != member.pk:
        return False
    if member_rights_suspended(member):
        return False
    editable_status = order.status == "reserved" or (
        order.status == "confirmed"
        and order.campaign.price_mode == "fixed"
        and order.pickup_status == "not_ready"
    )
    if not editable_status or not campaign_is_orderable(order.campaign, now or timezone.now()):
        return False
    if eligible is None:
        eligible = member_orders_eligible(order.member, timezone.localdate())
    return bool(eligible)


def member_order_cancellable(order, member, now=None):
    """Whether the member may cancel this binding order in the open ordering phase."""
    if member is None or order.member_id != member.pk:
        return False
    if member_rights_suspended(member) or not member_orders_eligible(order.member, timezone.localdate()):
        return False
    allowed_status = order.status == "reserved" or (
        order.status == "confirmed"
        and order.campaign.price_mode == "fixed"
        and order.pickup_status == "not_ready"
    )
    if not allowed_status:
        return False
    return campaign_is_orderable(order.campaign, now or timezone.now())


def active_member_order(member, campaign):
    """Latest non-cancelled order of a member for one campaign."""
    if member is None or campaign is None:
        return None
    return (
        Order.objects.filter(member=member, campaign=campaign)
        .exclude(status="cancelled")
        .select_related("campaign", "payment_receivable")
        .order_by("-created_at", "-pk")
        .first()
    )


def own_orders(request):
    member = access.current_member(request)
    if member is None:
        raise PermissionDenied
    rows = _payment_annotation(
        Order.objects.filter(member=member).select_related("campaign", "payment_receivable"),
    )
    return rows.order_by("-created_at", "-pk")


def own_order(request, order_id):
    member = access.current_member(request)
    if member is None:
        raise PermissionDenied
    key = _as_uuid(order_id)
    order = _payment_annotation(
        Order.objects.filter(pk=key, member=member).select_related(
            "campaign", "payment_receivable", "created_by", "confirmed_by", "cancelled_by",
            "fulfilled_by", "legacy_pickup",
        ),
    ).first() if key else None
    if order is None:
        raise PermissionDenied
    return decorate_order(order)


def order_items(order):
    return OrderItem.objects.filter(order=order).select_related(
        "campaign_product", "campaign_product__product", "campaign_product__product__unit",
        "campaign_product__product__supplier", "campaign_product__product__category",
    ).prefetch_related("campaign_product__tiers").order_by("pk")


def _decorate_shortfall_credits(credits):
    for credit in credits:
        credit.total_label = pricing.money(credit.total_cents)
        rows = credit.positions if isinstance(credit.positions, list) else []
        credit.short_delivery_reference_label = credit.short_delivery_reference
        credit.legacy_without_evidence_label = (
            "Bestand ohne historischen Nachweis" if credit.legacy_without_evidence else ""
        )
        credit.position_rows = [
            {
                "product_name": row.get("product_name", "Produkt"),
                "quantity": row.get("quantity"),
                "unit_name": row.get("unit_name", ""),
                "unit_abbreviation": row.get("unit_abbreviation", ""),
                "unit_price_cents": row.get("unit_price_cents"),
                "amount_cents": row.get("amount_cents"),
                "unit_price_label": pricing.money(row.get("unit_price_cents")),
                "amount_label": pricing.money(row.get("amount_cents")),
            }
            for row in rows if isinstance(row, dict)
        ]
    return credits


def order_shortfall_credits(order):
    return _decorate_shortfall_credits(list(
        OrderShortfallCredit.objects.filter(order=order)
        .select_related("actor", "adjustment").order_by("created_at", "pk")
    ))


@contextmanager
def _invoice_consistent_read():
    if connection.in_atomic_block:
        yield
        return
    with transaction.atomic():
        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        yield


def invoice_ready(order, items=None):
    if order is None or order.confirmed_at is None or type(order.total_cents) is not int:
        return False
    if order.payment_receivable_id is None:
        return False
    if items is not None:
        return not any(item.unit_price_cents is None for item in items)
    return not order.items.filter(unit_price_cents__isnull=True).exists()


def invoice_projection(order, *, campaign_visible=True):
    with _invoice_consistent_read():
        if order is not None:
            order = Order.objects.select_related(
                "campaign", "member", "payment_receivable",
            ).filter(pk=order.pk).first()
        if (order is None or order.confirmed_at is None
                or type(order.total_cents) is not int or order.payment_receivable_id is None):
            raise PermissionDenied
        return _invoice_projection_snapshot(order, campaign_visible=campaign_visible)


def _invoice_projection_snapshot(order, *, campaign_visible=True):
    all_items = apply_effective_quantities(list(order_items(order)))
    if any(item.unit_price_cents is None for item in all_items):
        raise PermissionDenied
    original_rows = []
    original_total = 0
    for item in all_items:
        if item.quantity <= 0:
            continue
        line_total = item.quantity * item.unit_price_cents
        original_total += line_total
        original_rows.append({
            "product_name": item.product_name,
            "supplier_name": item.supplier_name,
            "unit_name": item.unit_name,
            "unit_abbreviation": item.unit_abbreviation,
            "quantity": item.quantity,
            "unit_price_cents": item.unit_price_cents,
            "unit_price_label": pricing.money(item.unit_price_cents),
            "line_total_cents": line_total,
            "line_total_label": pricing.money(line_total),
        })
    current_rows = []
    current_total = 0
    for item in all_items:
        quantity = getattr(item, "effective_quantity", item.quantity)
        if quantity <= 0:
            continue
        line_total = quantity * item.unit_price_cents
        current_total += line_total
        current_rows.append({
            "product_name": item.product_name,
            "supplier_name": item.supplier_name,
            "unit_name": item.unit_name,
            "unit_abbreviation": item.unit_abbreviation,
            "quantity": quantity,
            "original_quantity": item.quantity,
            "correction_quantity": getattr(item, "correction_quantity", 0),
            "unit_price_cents": item.unit_price_cents,
            "unit_price_label": pricing.money(item.unit_price_cents),
            "line_total_cents": line_total,
            "line_total_label": pricing.money(line_total),
        })
    if current_total != order.total_cents:
        raise PermissionDenied
    amendments = list(
        order.amendments.select_related("actor")
        .prefetch_related("item_corrections__order_item")
        .order_by("created_at", "pk")
    )
    amendment_rows = []
    for amendment in amendments:
        corrections = []
        for correction in amendment.item_corrections.all():
            item = correction.order_item
            corrections.append({
                "product_name": item.product_name,
                "unit_name": item.unit_name,
                "unit_abbreviation": item.unit_abbreviation,
                "quantity_delta": correction.quantity_delta,
                "before_quantity": correction.before_quantity,
                "after_quantity": correction.after_quantity,
                "unit_price_cents": correction.unit_price_cents,
                "unit_price_label": pricing.money(correction.unit_price_cents),
                "amount_delta_cents": correction.amount_delta_cents,
                "amount_delta_label": pricing.money(correction.amount_delta_cents),
            })
        amendment_rows.append({
            "created_at": amendment.created_at,
            "reason": amendment.reason,
            "source": amendment.get_source_display(),
            "total_before_cents": amendment.total_before_cents,
            "total_before_label": pricing.money(amendment.total_before_cents),
            "total_after_cents": amendment.total_after_cents,
            "total_after_label": pricing.money(amendment.total_after_cents),
            "delta_cents": amendment.delta_cents,
            "delta_label": pricing.money(amendment.delta_cents),
            "corrections": corrections,
        })
    if amendments and amendments[0].total_before_cents != original_total:
        raise PermissionDenied
    credits = order_shortfall_credits(order)
    credits_total = sum(credit.total_cents for credit in credits)
    ledger_row = (
        balances.receivable_rows(
            Receivable.objects.filter(pk=order.payment_receivable_id),
        ).values(
            "amount_cents", "adjustment_total", "assignment_total", "release_total", "open_cents",
        ).first()
    )
    if ledger_row is None:
        raise PermissionDenied
    liability_cents = ledger_row["amount_cents"] + (ledger_row["adjustment_total"] or 0)
    assigned_cents = (ledger_row["assignment_total"] or 0) - (ledger_row["release_total"] or 0)
    outstanding_cents = ledger_row["open_cents"]
    amendments_delta = order.total_cents - original_total
    expected_liability = order.total_cents - credits_total
    other_adjustment_cents = liability_cents - expected_liability
    cancelled = order.status == "cancelled"
    credit_fully_settled = bool(credits) and liability_cents <= 0
    if cancelled:
        status_key, status_label = "cancelled", "Storniert"
    elif credit_fully_settled:
        status_key, status_label = "credited", "Durch Gutschrift ausgeglichen"
    elif liability_cents <= 0:
        status_key, status_label = "zero", "Keine Forderung"
    elif outstanding_cents <= 0:
        status_key, status_label = "paid", "Bezahlt"
    elif assigned_cents > 0:
        status_key, status_label = "partial", "Teilweise bezahlt"
    else:
        status_key, status_label = "open", "Offen / unbezahlt"
    if credits and liability_cents > 0 and not cancelled:
        status_label = f"Teilweise gutgeschrieben · {status_label}"
    due_label = order.due_on.strftime("%d.%m.%Y") if order.due_on else "—"
    if cancelled:
        current_due_label = "Keine Zahlungsfälligkeit (storniert)"
    elif liability_cents <= 0:
        current_due_label = (
            "Keine Zahlungsfälligkeit (durch Gutschrift ausgeglichen)"
            if credits else "Keine Zahlungsfälligkeit"
        )
    elif outstanding_cents <= 0:
        current_due_label = "Keine offene Fälligkeit (bezahlt)"
    else:
        current_due_label = due_label
    if cancelled:
        document_label = "Stornierter Rechnungsbeleg"
    elif credit_fully_settled:
        document_label = "Rechnungsbeleg (durch Gutschrift ausgeglichen)"
    else:
        document_label = "Rechnung"
    return {
        "order": order,
        "campaign": order.campaign,
        "campaign_title": order.campaign.title if campaign_visible else "Geschützte Kampagne",
        "campaign_visible": campaign_visible,
        "member": order.member,
        "items": current_rows,
        "original_items": original_rows,
        "amendments": amendment_rows,
        "shortfall_credits": credits,
        "original_total_cents": original_total,
        "original_total_label": pricing.money(original_total),
        "total_cents": order.total_cents,
        "total_label": pricing.money(order.total_cents),
        "amendments_delta_cents": amendments_delta,
        "amendments_delta_label": pricing.money(amendments_delta),
        "credits_total_cents": credits_total,
        "credits_total_label": pricing.money(credits_total),
        "other_adjustment_cents": other_adjustment_cents,
        "other_adjustment_label": pricing.money(other_adjustment_cents),
        "liability_cents": liability_cents,
        "liability_label": pricing.money(liability_cents),
        "assigned_cents": assigned_cents,
        "assigned_label": pricing.money(assigned_cents),
        "outstanding_cents": outstanding_cents,
        "outstanding_label": pricing.money(outstanding_cents),
        "due_on_label": due_label,
        "current_due_label": current_due_label,
        "status_key": status_key,
        "status_label": status_label,
        "document_label": document_label,
        "confirmed_label": order.confirmed_at.strftime("%d.%m.%Y %H:%M") if order.confirmed_at else "",
        "revision_label": f"Revision {order.revision}",
    }


def member_invoice_context(request, order_id):
    order = own_order(request, order_id)
    campaign_visible = (
        order.campaign.visibility == "members"
        and member_orders_eligible(order.member, timezone.localdate())
    )
    return invoice_projection(order, campaign_visible=campaign_visible)


def _member_can_confirm_legacy(order, campaign, member):
    return bool(
        order.status == "reserved"
        and not order.binding
        and campaign.price_mode == "variable"
        and campaign.prices_finalized_at is not None
        and campaign.status in {"closed", "fulfilling"}
        and member_orders_eligible(member, timezone.localdate())
    )


def member_order_projection(request, order_or_id):
    order = order_or_id if isinstance(order_or_id, Order) else own_order(request, order_or_id)
    member = access.current_member(request)
    if member is None or order.member_id != member.pk:
        raise PermissionDenied
    campaign = order.campaign
    items = apply_effective_quantities(list(order_items(order)))
    price_preview = preview_for_order_items(campaign, items) if order.status == "reserved" else None
    items = _item_price_labels(items, preview=price_preview)
    credits = order_shortfall_credits(order)
    now = timezone.now()
    can_edit = member_order_editable(order, member, now) and not credits
    can_cancel = member_order_cancellable(order, member, now) and not credits
    can_confirm = _member_can_confirm_legacy(order, campaign, member)
    confirmation_preview = preview_for_order_items(campaign, items) if can_confirm else None
    campaign_visible = campaign.visibility == "members" and member_orders_eligible(member, timezone.localdate())
    return {
        "order": order, "items": items, "campaign": campaign,
        "campaign_visible": campaign_visible,
        "can_edit": can_edit, "can_cancel": can_cancel,
        "can_confirm": can_confirm, "confirmation_preview": confirmation_preview,
        "price_preview": price_preview, "shortfall_credits": credits,
        "can_view_invoice": invoice_ready(order, items=items),
    }


def _edit_products_and_quantities(order, items):
    if order.status == "confirmed":
        products = _snapshot_order_products(items)
        quantities = {str(item.campaign_product_id): item.effective_quantity for item in items}
        if order.campaign.price_mode == "fixed":
            existing_keys = {str(item.campaign_product_id) for item in items}
            extra = [
                row for row in campaign_products(order.campaign)
                if str(row.pk) not in existing_keys
            ]
            products = [*products, *decorate_campaign_products(order.campaign, extra)]
        return products, quantities
    products = decorate_campaign_products(order.campaign, list(campaign_products(order.campaign)))
    quantities = {str(item.campaign_product_id): item.quantity for item in items}
    return products, quantities


def member_order_edit_context(request, order_id):
    order = own_order(request, order_id)
    if not member_order_editable(order, order.member):
        raise PermissionDenied
    items = apply_effective_quantities(list(order_items(order)))
    products, quantities = _edit_products_and_quantities(order, items)
    preview = preview_for_campaign(order.campaign, products, quantities)
    return {"order": order, "campaign": order.campaign, "products": products,
            "quantities": quantities, "preview": preview}
