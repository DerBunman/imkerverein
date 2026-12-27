"""Authorized admin read projections for campaigns, orders and offline capture."""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from . import access, pricing
from .eligibility import eligibility_reason, member_orders_eligible
from .models import (
    Campaign,
    CampaignProduct,
    Order,
    OrderShortfallCredit,
    apply_effective_quantities,
)
from .selectors_common import (
    _as_uuid,
    _payment_annotation,
    decorate_order,
    member_scope_has_any,
    member_scope_projection,
    visible_members_from_scopes,
)
from .selectors_member import (
    _edit_products_and_quantities,
    campaign_is_orderable,
    campaign_products,
    decorate_campaign_products,
    invoice_projection,
    invoice_ready,
    order_items,
    order_shortfall_credits,
    orderable_campaign_filter,
)
from .selectors_preview import (
    _item_price_labels,
    preview_for_campaign,
    preview_for_order_items,
)


def actionable_campaign_filter(now=None):
    """Campaigns awaiting order close or final variable-price determination."""
    now = now or timezone.now()
    return Q(status="open", order_closes_at__lte=now) | Q(
        status="closed", price_mode="variable", prices_finalized_at__isnull=True,
    )


def admin_campaigns(request, *, search="", status="", action_only=False):
    scope = access.scopes(request)
    if scope is not None and not scope:
        raise PermissionDenied
    rows = Campaign.objects.filter(access.scope_filter(scope))
    if status:
        rows = rows.filter(status=status)
    if action_only:
        rows = rows.filter(actionable_campaign_filter())
    if search:
        rows = rows.filter(Q(title__icontains=search) | Q(description__icontains=search))
    return rows.order_by("-created_at", "-pk")


def admin_campaign(request, campaign_id, *, fresh=True):
    key = _as_uuid(campaign_id)
    if key is None:
        raise PermissionDenied
    campaign = Campaign.objects.filter(pk=key).first()
    if campaign is None or (fresh and not access.can_manage_campaign(request, campaign)):
        raise PermissionDenied
    return campaign


def campaign_for_replay(campaign_id):
    key = _as_uuid(campaign_id)
    return Campaign.objects.filter(pk=key).first() if key else None


def admin_campaign_detail_context(request, campaign_id):
    campaign = admin_campaign(request, campaign_id)
    products = decorate_campaign_products(campaign, list(campaign_products(campaign)))
    for row in products:
        row.tier_text = "\n".join(f"{tier.min_quantity}; {pricing.money(tier.unit_price_cents)}"
                                  for tier in row.tiers_list)
    now = timezone.now()
    return {
        "campaign": campaign, "products": products,
        "can_edit": campaign.status == "draft" and access.can_manage_campaign(request, campaign),
        "can_publish": campaign.status == "draft" and bool(products),
        "can_close": campaign.status == "open",
        "can_finalize": (campaign.status == "closed" and campaign.price_mode == "variable"
                         and campaign.prices_finalized_at is None),
        "can_start_fulfilling": (
            campaign.status == "closed"
            and (campaign.price_mode == "fixed" or campaign.prices_finalized_at is not None)
        ),
        "can_complete": campaign.status == "fulfilling",
        "can_cancel": (
            campaign.status in {"draft", "open", "closed"}
            and campaign.prices_finalized_at is None
        ),
        "can_manage_products": campaign.status == "draft",
        "orderable_now": campaign_is_orderable(campaign, now),
    }


def campaign_joinable_products(campaign):
    return CampaignProduct.objects.filter(campaign=campaign).select_related(
        "product", "product__category", "product__unit", "product__supplier",
    ).prefetch_related("tiers").order_by("position", "pk")


ORDER_FILTER_DEFAULTS = {
    "campaign_id": None,
    "search": "",
    "status": "",
    "payment": "",
    "pickup": "",
}


def _admin_order_base_rows(request, scopes, member_scopes):
    order_scope = access.scopes(request) if scopes is None else scopes
    if order_scope is not None and not order_scope:
        raise PermissionDenied
    if member_scopes is None:
        member_scopes = member_scope_projection(request)
    if not member_scope_has_any(member_scopes):
        raise PermissionDenied
    members = visible_members_from_scopes(member_scopes)
    return _payment_annotation(
        Order.objects.select_related("member", "campaign", "payment_receivable")
        .filter(access.scope_filter(order_scope, field="campaign_id"), member__in=members),
    )


def _filter_order_dimensions(rows, *, campaign_id, status, pickup):
    if campaign_id:
        key = _as_uuid(campaign_id)
        if key is None:
            raise ValidationError("Ungültige Kampagnenauswahl.")
        rows = rows.filter(campaign_id=key)
    if status:
        if status not in dict(Order.Status.choices):
            raise ValidationError("Unbekannter Bestellstatus.")
        rows = rows.filter(status=status)
    if pickup:
        if pickup not in dict(Order.PickupStatus.choices):
            raise ValidationError("Unbekannter Abholstatus.")
        rows = rows.filter(pickup_status=pickup)
    return rows


def _filter_order_search(rows, search):
    for term in search.split():
        rows = rows.filter(
            Q(order_number__icontains=term)
            | Q(campaign__title__icontains=term)
            | Q(member__member_number__icontains=term)
            | Q(member__given_names__icontains=term)
            | Q(member__family_name__icontains=term)
            | Q(member__organization_name__icontains=term),
        )
    return rows


def _filter_order_payment(rows, payment):
    if not payment or payment == "all":
        return rows
    if payment == "paid":
        return rows.filter(status__in=("confirmed", "fulfilled"), payment_open_cents__lte=0)
    if payment == "open":
        return rows.filter(status__in=("confirmed", "fulfilled"), payment_open_cents__gt=0)
    if payment == "overdue":
        return rows.filter(
            status__in=("confirmed", "fulfilled"), payment_open_cents__gt=0,
            due_on__lt=timezone.localdate(),
        )
    if payment == "reserved":
        return rows.filter(status="reserved")
    raise ValidationError("Unbekannter Zahlungsfilter.")


def _validated_order_filters(filters):
    if not set(filters) <= set(ORDER_FILTER_DEFAULTS):
        raise TypeError("Unbekannter Bestellfilter.")
    return {**ORDER_FILTER_DEFAULTS, **filters}


def admin_order_queryset(request, scopes=None, member_scopes=None, **filters):
    values = _validated_order_filters(filters)
    rows = _admin_order_base_rows(request, scopes, member_scopes)
    rows = _filter_order_dimensions(
        rows, campaign_id=values["campaign_id"], status=values["status"], pickup=values["pickup"],
    )
    rows = _filter_order_search(rows, values["search"])
    rows = _filter_order_payment(rows, values["payment"])
    return rows.order_by("-created_at", "-pk")

def admin_order(request, order_id):
    actor = access.actor(request)
    key = _as_uuid(order_id)
    if actor is None or key is None:
        raise PermissionDenied
    from fulfillment.models import OrderPickup

    order = _payment_annotation(
        Order.objects.select_related(
            "member", "campaign", "payment_receivable", "created_by", "confirmed_by",
            "cancelled_by", "fulfilled_by", "legacy_pickup",
        ).annotate(
            has_pickups=Exists(OrderPickup.objects.filter(order_id=OuterRef("pk"))),
        ).filter(pk=key),
    ).first()
    if order is None:
        raise PermissionDenied
    if not access.can_manage_campaign_for(request, actor, order.campaign):
        raise PermissionDenied
    if not access.can_view_member(request, order.member):
        raise PermissionDenied
    return decorate_order(order)


def _admin_can_edit_order(order, campaign, *, has_credits):
    if has_credits:
        return False
    if order.status == "reserved":
        return campaign.prices_finalized_at is None and campaign.status in {"open", "closed"}
    is_finalized_variable = (
        campaign.price_mode == "variable" and campaign.prices_finalized_at is not None
    )
    return bool(
        order.status == "confirmed"
        and campaign.status in {"open", "closed", "fulfilling"}
        and (campaign.price_mode == "fixed" or is_finalized_variable)
        and order.pickup_status == "not_ready"
        and not getattr(order, "has_pickups", False)
    )


def admin_order_detail_context(request, order_id):
    order = admin_order(request, order_id)
    campaign = order.campaign
    items = apply_effective_quantities(list(order_items(order)))
    price_preview = preview_for_order_items(campaign, items) if order.status == "reserved" else None
    items = _item_price_labels(items, preview=price_preview)
    credits = order_shortfall_credits(order)
    has_pickups = bool(getattr(order, "has_pickups", False))
    cancel_blocked_by_pickup = order.status in {"reserved", "confirmed"} and has_pickups
    can_confirm = bool(
        order.status == "reserved"
        and not order.binding
        and campaign.price_mode == "variable"
        and campaign.prices_finalized_at is not None
        and campaign.status in {"closed", "fulfilling"}
    )
    confirmation_preview = preview_for_order_items(campaign, items) if can_confirm else None
    return {
        "order": order, "items": items, "campaign": campaign,
        "can_edit": _admin_can_edit_order(order, campaign, has_credits=bool(credits)),
        "can_cancel": (
            order.status in {"reserved", "confirmed"} and not has_pickups and not credits
        ),
        "cancel_blocked_by_pickup": cancel_blocked_by_pickup,
        "can_confirm": can_confirm,
        "confirmation_preview": confirmation_preview,
        "can_mark_ready": order.status == "confirmed" and order.pickup_status == "not_ready",
        "can_mark_collected": order.status == "confirmed" and order.pickup_status == "ready",
        "price_preview": price_preview,
        "shortfall_credits": credits,
        "can_view_invoice": invoice_ready(order, items=items),
        "can_credit_shortfall": (
            campaign.status == "fulfilling"
            and order.status in {"confirmed", "fulfilled"}
            and order.payment_receivable_id is not None
        ),
    }


def admin_order_edit_context(request, order_id):
    order = admin_order(request, order_id)
    credits = list(OrderShortfallCredit.objects.filter(order=order).values_list("pk", flat=True))
    if not _admin_can_edit_order(order, order.campaign, has_credits=bool(credits)):
        raise PermissionDenied
    items = apply_effective_quantities(list(order_items(order)))
    products, quantities = _edit_products_and_quantities(order, items)
    preview = preview_for_campaign(order.campaign, products, quantities)
    return {"order": order, "campaign": order.campaign, "products": products,
            "quantities": quantities, "preview": preview}


def admin_offline_campaigns(request):
    actor = access.actor(request)
    if actor is None:
        raise PermissionDenied
    scope = access.object_scopes_for(request, actor)
    if scope is not None and not scope:
        raise PermissionDenied
    return Campaign.objects.filter(access.scope_filter(scope)).filter(
        orderable_campaign_filter(),
    ).order_by("order_closes_at", "title", "pk")


def admin_offline_campaign(request, campaign_id):
    actor = access.actor(request)
    key = _as_uuid(campaign_id)
    if actor is None or key is None:
        raise PermissionDenied
    campaign = Campaign.objects.filter(pk=key).first()
    if campaign is None or not access.can_manage_campaign_for(request, actor, campaign):
        raise PermissionDenied
    if not campaign_is_orderable(campaign):
        raise ValidationError("Diese Kampagne ist derzeit nicht bestellbar.")
    return campaign


def admin_offline_members(request, search=""):
    if access.actor(request) is None:
        raise PermissionDenied
    member_scopes = member_scope_projection(request)
    if not member_scope_has_any(member_scopes):
        raise PermissionDenied
    rows = visible_members_from_scopes(member_scopes).exclude(archived_at__isnull=False)
    if search:
        rows = rows.filter(
            Q(member_number__icontains=search) | Q(given_names__icontains=search)
            | Q(family_name__icontains=search) | Q(organization_name__icontains=search),
        )
    return rows.order_by("family_name", "given_names", "pk")


def admin_offline_member(request, member_id):
    actor = access.actor(request)
    key = _as_uuid(member_id)
    if actor is None or key is None:
        raise PermissionDenied
    from members.models import Member

    member = Member.objects.filter(pk=key).first()
    if member is None or not access.can_view_member(request, member):
        raise PermissionDenied
    if not member_orders_eligible(member, timezone.localdate()):
        reason = eligibility_reason(member, timezone.localdate())
        raise ValidationError(
            f"{reason} Sammelbestellungen sind für dieses Mitglied derzeit nicht freigegeben."
            if reason else "Für dieses Mitglied sind Sammelbestellungen derzeit nicht freigegeben.",
        )
    if member.archived_at:
        raise ValidationError("Archivierte Mitglieder können nicht erfasst werden.")
    return member


def admin_invoice_context(request, order_id):
    return invoice_projection(admin_order(request, order_id))
