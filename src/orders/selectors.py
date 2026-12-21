"""Bounded read projections for collective orders (#53-#57)."""
from types import SimpleNamespace
from uuid import UUID

from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import (
    BigIntegerField,
    Case,
    Exists,
    F,
    IntegerField,
    OuterRef,
    Q,
    Subquery,
    Sum,
    Value,
    When,
)
from django.db.models.functions import Coalesce
from django.utils import timezone

from members import member_admin
from payments import balances
from payments.models import Receivable

from . import access, pricing
from .eligibility import eligibility_reason, member_orders_eligible
from .models import (
    Campaign,
    CampaignProduct,
    Order,
    OrderAudit,
    OrderItem,
    Product,
    ProductCategory,
    Supplier,
    Unit,
)

PAGE_SIZE = 25
AGGREGATION_PAGE_SIZE = 50
MAX_AGGREGATION_ROWS = 500

CATALOG_MODELS = {
    "category": ProductCategory,
    "unit": Unit,
    "supplier": Supplier,
    "product": Product,
}
CATALOG_LABELS = {
    "category": "Kategorien",
    "unit": "Einheiten",
    "supplier": "Lieferanten",
    "product": "Produkte",
}
CATALOG_SINGULAR = {
    "category": "Kategorie",
    "unit": "Einheit",
    "supplier": "Lieferant",
    "product": "Produkt",
}
CATALOG_FIELDS = {
    "category": ("name", "description", "is_active"),
    "unit": ("name", "abbreviation", "is_active"),
    "supplier": ("name", "note", "is_active"),
    "product": ("name", "description", "category", "unit", "supplier", "is_active"),
}
CATALOG_SEARCH_FIELDS = {
    "category": ("name", "description"),
    "unit": ("name", "abbreviation"),
    "supplier": ("name", "note"),
    "product": ("name", "description"),
}


def _as_uuid(value):
    try:
        return UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


def _receivable_open_subquery(ref):
    rows = balances.receivable_rows(Receivable.objects.filter(pk=OuterRef(ref)))
    return Subquery(rows.values("open_cents")[:1], output_field=BigIntegerField())


def _payment_annotation(queryset):
    return queryset.annotate(payment_open_cents=Subquery(
        balances.receivable_rows(
            Receivable.objects.filter(pk=OuterRef("payment_receivable_id")),
        ).values("open_cents")[:1],
        output_field=BigIntegerField(),
    ))


def _payment_state(key, label, tone="neutral", overdue=False):
    return {"key": key, "label": label, "tone": tone, "overdue": overdue}


def effective_payment_status(order):
    """Return label/tone/overdue for an order annotated with payment_open_cents."""
    if order.status == "cancelled":
        key, label = (
            ("cancelled", "Storniert – Forderung reduziert") if order.payment_receivable_id
            else ("none", "Storniert")
        )
        return _payment_state(key, label)
    if order.status == "reserved":
        return _payment_state("reserved", "Keine Forderung (unverbindlich)")
    open_cents = getattr(order, "payment_open_cents", None)
    if open_cents is None:
        key, label, tone, overdue = "unknown", "Unbekannt", "neutral", False
    elif open_cents <= 0:
        key, label, tone, overdue = "paid", "Bezahlt", "success", False
    else:
        overdue = bool(order.due_on and order.due_on < timezone.localdate())
        if overdue:
            key, label, tone = "overdue", "Überfällig", "warning"
        elif order.total_cents is not None and open_cents < order.total_cents:
            key, label, tone = "partial", "Teilweise bezahlt", "warning"
        else:
            key, label, tone = "open", "Offen", "warning"
    return _payment_state(key, label, tone, overdue)


def decorate_order(order):
    order.payment = effective_payment_status(order)
    order.payment_label = order.payment["label"]
    order.payment_tone = order.payment["tone"]
    order.payment_overdue = order.payment["overdue"]
    order.total_label = pricing.money(order.total_cents)
    order.open_label = pricing.money(getattr(order, "payment_open_cents", None))
    return order


def member_scope_projection(request):
    return member_admin.scopes_many(request, member_admin.READ, member_admin.MANAGE)


def member_scope_has_any(scopes):
    return any(value is None or bool(value) for value in scopes.values())


def visible_members_from_scopes(scopes):
    return member_admin.visible_from_scopes(scopes[member_admin.READ], scopes[member_admin.MANAGE])


# --- Catalog ------------------------------------------------------------------


def catalog_queryset(kind, *, search="", include_inactive=False):
    model = CATALOG_MODELS[kind]
    rows = model.objects.all()
    if kind == "product":
        rows = rows.select_related("category", "unit", "supplier")
    if not include_inactive:
        rows = rows.filter(is_active=True)
    if search:
        query = Q()
        for field in CATALOG_SEARCH_FIELDS[kind]:
            query |= Q(**{f"{field}__icontains": search})
        rows = rows.filter(query)
    order = ("category__name", "name", "pk") if kind == "product" else ("name", "pk")
    return rows.order_by(*order)


# --- Member campaigns ---------------------------------------------------------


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


def _preview_quantity(raw):
    if raw in (None, "", 0, "0"):
        return False, None
    quantity = raw
    if isinstance(quantity, str):
        try:
            quantity = int(quantity)
        except ValueError:
            quantity = None
    return True, quantity


def _preview_quantity_error(product_row, quantity):
    if type(quantity) is not int or quantity < 1:
        return "Menge muss eine positive ganze Zahl sein."
    try:
        pricing.validate_quantity(quantity)
    except ValidationError as exc:
        return " ".join(exc.messages)
    if product_row.max_quantity is not None and quantity > product_row.max_quantity:
        return f"Höchstens {product_row.max_quantity} {product_row.product.unit.name} möglich."
    if quantity < product_row.min_quantity:
        return f"Mindestens {product_row.min_quantity} {product_row.product.unit.name} erforderlich."
    return ""


def _preview_unit_price(campaign, product_row):
    if campaign.price_mode == "fixed":
        return product_row.fixed_unit_price_cents
    if campaign.prices_finalized_at:
        return product_row.final_unit_price_cents
    return None


def _preview_line(campaign, product_row, quantity):
    error = _preview_quantity_error(product_row, quantity)
    if error:
        return error, None, None
    unit_price = _preview_unit_price(campaign, product_row)
    if unit_price is None:
        return "", None, None
    try:
        line_total = pricing.validate_line(quantity, unit_price)
    except ValidationError as exc:
        return " ".join(exc.messages), unit_price, None
    return "", unit_price, line_total


def _preview_total(all_priced, priced_lines, errors):
    if not all_priced:
        return None
    if not priced_lines:
        return 0
    try:
        return pricing.exact_total(priced_lines)
    except ValidationError as exc:
        errors.append(" ".join(exc.messages))
        return None


def preview_for_campaign(campaign, product_rows, quantities):
    """Server-side live preview. Empty selection is allowed (zero rows)."""
    rows = []
    errors = []
    priced_lines = []
    all_priced = True
    for product_row in product_rows:
        selected, quantity = _preview_quantity(quantities.get(str(product_row.pk)))
        if not selected:
            continue
        error, unit_price, line_total = _preview_line(campaign, product_row, quantity)
        if error:
            errors.append(error)
            all_priced = False
        elif unit_price is None:
            all_priced = False
        else:
            priced_lines.append((quantity, unit_price))
        rows.append({
            "campaign_product": product_row,
            "product": product_row.product,
            "quantity": quantity,
            "unit_price_cents": unit_price,
            "unit_price_label": pricing.money(unit_price) if unit_price is not None else "Staffelpreis nach Bestellschluss",
            "line_total_cents": line_total,
            "line_total_label": pricing.money(line_total) if line_total is not None else "—",
            "error": error,
        })
    total_cents = _preview_total(all_priced, priced_lines, errors)
    all_priced = total_cents is not None or not priced_lines and not errors and all_priced
    variable_pending = campaign.price_mode == "variable" and campaign.prices_finalized_at is None
    if total_cents is not None:
        total_label = pricing.money(total_cents)
    elif variable_pending:
        total_label = "Wird nach Bestellschluss festgelegt"
    else:
        total_label = "Bitte Eingaben prüfen"
    return {
        "rows": rows,
        "errors": errors,
        "has_errors": bool(errors),
        "all_priced": all_priced,
        "total_cents": total_cents,
        "total_label": total_label,
        "variable_pending": variable_pending,
    }


def _snapshot_preview_row(item):
    product = SimpleNamespace(
        name=item.product_name,
        category=SimpleNamespace(name=item.category_name),
        supplier=SimpleNamespace(name=item.supplier_name),
        unit=SimpleNamespace(name=item.unit_name, abbreviation=item.unit_abbreviation),
    )
    return SimpleNamespace(
        pk=item.campaign_product_id,
        product=product,
        min_quantity=item.campaign_product.min_quantity,
        max_quantity=item.campaign_product.max_quantity,
        fixed_unit_price_cents=item.campaign_product.fixed_unit_price_cents,
        final_unit_price_cents=item.campaign_product.final_unit_price_cents,
    )


def preview_for_order_items(campaign, items):
    items = list(items)
    quantities = {str(item.campaign_product_id): item.quantity for item in items}
    return preview_for_campaign(campaign, [_snapshot_preview_row(item) for item in items], quantities)


# --- Member orders ------------------------------------------------------------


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
    ).order_by("pk")


def member_order_projection(request, order_or_id):
    order = order_or_id if isinstance(order_or_id, Order) else own_order(request, order_or_id)
    member = access.current_member(request)
    if member is None or order.member_id != member.pk:
        raise PermissionDenied
    items = list(order_items(order))
    for item in items:
        item.unit_price_label = pricing.money(item.unit_price_cents) if item.unit_price_cents is not None else "Offen"
        item.line_total_label = pricing.money(item.line_total_cents) if item.line_total_cents is not None else "Offen"
    campaign = order.campaign
    now = timezone.now()
    can_edit = member_order_editable(order, member, now)
    can_cancel = order.status == "reserved" and campaign_is_orderable(campaign, now)
    can_confirm = (
        order.status == "reserved"
        and campaign.prices_finalized_at is not None
        and campaign.status in {"closed", "fulfilling"}
        and member_orders_eligible(member, timezone.localdate())
    )
    preview = None
    if can_confirm:
        preview = preview_for_order_items(campaign, items)
    campaign_visible = campaign.visibility == "members" and member_orders_eligible(member, timezone.localdate())
    return {
        "order": order, "items": items, "campaign": campaign,
        "campaign_visible": campaign_visible,
        "can_edit": can_edit, "can_cancel": can_cancel, "can_confirm": can_confirm,
        "confirmation_preview": preview,
    }


def member_order_edit_context(request, order_id):
    order = own_order(request, order_id)
    if not member_order_editable(order, order.member):
        raise PermissionDenied
    products = decorate_campaign_products(order.campaign, list(campaign_products(order.campaign)))
    quantities = {str(item.campaign_product_id): item.quantity for item in order.items.all()}
    preview = preview_for_campaign(order.campaign, products, quantities)
    return {"order": order, "campaign": order.campaign, "products": products,
            "quantities": quantities, "preview": preview}


# --- Admin campaigns ----------------------------------------------------------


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


# --- Admin orders -------------------------------------------------------------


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


def admin_order_detail_context(request, order_id):
    order = admin_order(request, order_id)
    items = list(order_items(order))
    for item in items:
        item.unit_price_label = pricing.money(item.unit_price_cents) if item.unit_price_cents is not None else "Offen"
        item.line_total_label = pricing.money(item.line_total_cents) if item.line_total_cents is not None else "Offen"
    campaign = order.campaign
    can_confirm = (
        order.status == "reserved"
        and campaign.prices_finalized_at is not None
        and campaign.status in {"closed", "fulfilling"}
    )
    preview = None
    if can_confirm:
        preview = preview_for_order_items(campaign, items)
    has_pickups = bool(getattr(order, "has_pickups", False))
    cancel_blocked_by_pickup = order.status in {"reserved", "confirmed"} and has_pickups
    return {
        "order": order, "items": items, "campaign": campaign,
        "can_edit": order.status == "reserved" and campaign.prices_finalized_at is None
        and campaign.status in {"open", "closed"},
        "can_cancel": order.status in {"reserved", "confirmed"} and not has_pickups,
        "cancel_blocked_by_pickup": cancel_blocked_by_pickup,
        "can_confirm": can_confirm,
        "can_mark_ready": order.status == "confirmed" and order.pickup_status == "not_ready",
        "can_mark_collected": order.status == "confirmed" and order.pickup_status == "ready",
        "confirmation_preview": preview,
    }


def admin_order_edit_context(request, order_id):
    order = admin_order(request, order_id)
    if order.status != "reserved" or order.campaign.prices_finalized_at is not None:
        raise PermissionDenied
    products = decorate_campaign_products(order.campaign, list(campaign_products(order.campaign)))
    quantities = {str(item.campaign_product_id): item.quantity for item in order.items.all()}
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
        raise ValidationError("Für dieses Mitglied sind Sammelbestellungen derzeit nicht freigegeben.")
    if member.archived_at:
        raise ValidationError("Archivierte Mitglieder können nicht erfasst werden.")
    return member


# --- Aggregation --------------------------------------------------------------


def aggregation_rows(request, *, campaign_id=""):
    """Grouped quantities per campaign/product with paid/unpaid separation.

    B05 is open; the conservative synthetic assumption is that confirmed
    quantities (including still unpaid orders) form the supplier demand while
    unpaid quantities are shown separately. No silent truncation: more than
    MAX_AGGREGATION_ROWS raises an explicit validation error.
    """
    actor = access.actor(request)
    if actor is None:
        raise PermissionDenied
    scope = access.object_scopes_for(request, actor)
    if scope is not None and not scope:
        raise PermissionDenied
    campaign = None
    campaigns = Campaign.objects.filter(access.scope_filter(scope))
    if campaign_id:
        key = _as_uuid(campaign_id)
        if key is None:
            raise ValidationError("Ungültige Kampagnenauswahl.")
        campaigns = campaigns.filter(pk=key)
        campaign = campaigns.first()
        if campaign is None:
            return {"rows": [], "campaign": None, "campaigns": [], "truncated": False}
    campaign_list = list(campaigns.order_by("title", "pk"))
    campaign_ids = [item.pk for item in campaign_list]
    campaign_map = {item.pk: item for item in campaign_list}
    open_subquery = Subquery(
        balances.receivable_rows(
            Receivable.objects.filter(pk=OuterRef("order__payment_receivable_id")),
        ).values("open_cents")[:1],
        output_field=BigIntegerField(),
    )
    item_rows = (
        OrderItem.objects.filter(order__campaign_id__in=campaign_ids)
        .annotate(open_cents=open_subquery)
        .values(
            "order__campaign_id", "campaign_product_id", "product_name", "category_name",
            "supplier_name", "unit_name", "unit_abbreviation",
        )
        .annotate(
            reserved_qty=Coalesce(Sum(Case(
                When(order__status="reserved", then=F("quantity")),
                default=Value(0), output_field=IntegerField(),
            )), Value(0)),
            confirmed_qty=Coalesce(Sum(Case(
                When(order__status__in=("confirmed", "fulfilled"), then=F("quantity")),
                default=Value(0), output_field=IntegerField(),
            )), Value(0)),
            paid_qty=Coalesce(Sum(Case(
                When(order__status__in=("confirmed", "fulfilled"), open_cents__lte=0, then=F("quantity")),
                default=Value(0), output_field=IntegerField(),
            )), Value(0)),
            unpaid_qty=Coalesce(Sum(Case(
                When(order__status__in=("confirmed", "fulfilled"), open_cents__gt=0, then=F("quantity")),
                default=Value(0), output_field=IntegerField(),
            )), Value(0)),
            cancelled_qty=Coalesce(Sum(Case(
                When(order__status="cancelled", then=F("quantity")),
                default=Value(0), output_field=IntegerField(),
            )), Value(0)),
        )
        .order_by(
            "order__campaign_id", "campaign_product_id", "product_name", "category_name",
            "supplier_name", "unit_name", "unit_abbreviation",
        )[:MAX_AGGREGATION_ROWS + 1]
    )
    rows = list(item_rows)
    if len(rows) > MAX_AGGREGATION_ROWS:
        raise ValidationError(
            f"Mehr als {MAX_AGGREGATION_ROWS} Aggregationszeilen. Bitte Kampagne eingrenzen; "
            "es werden keine unvollständigen Teilmengen exportiert.",
        )
    result = []
    for row in rows:
        campaign_row = campaign_map.get(row["order__campaign_id"])
        if campaign_row is None:
            continue
        result.append({
            "campaign": campaign_row,
            "campaign_product_id": row["campaign_product_id"],
            "product": SimpleNamespace(name=row["product_name"]),
            "category": SimpleNamespace(name=row["category_name"]),
            "supplier": SimpleNamespace(name=row["supplier_name"]),
            "unit": SimpleNamespace(name=row["unit_name"], abbreviation=row["unit_abbreviation"]),
            "product_name": row["product_name"], "category_name": row["category_name"],
            "supplier_name": row["supplier_name"], "unit_name": row["unit_name"],
            "unit_abbreviation": row["unit_abbreviation"],
            "reserved": row["reserved_qty"] or 0,
            "confirmed": row["confirmed_qty"] or 0,
            "paid": row["paid_qty"] or 0,
            "unpaid": row["unpaid_qty"] or 0,
            "cancelled": row["cancelled_qty"] or 0,
        })
    return {
        "rows": result,
        "campaign": campaign,
        "campaigns": campaigns,
        "truncated": False,
    }


# --- Audit & actions ----------------------------------------------------------


def campaign_audit(campaign, *, visible_members=None):
    rows = OrderAudit.objects.filter(campaign=campaign)
    if visible_members is not None:
        rows = rows.filter(~Q(action__startswith="order_") | Q(order__member_id__in=visible_members))
    return rows.select_related("actor").order_by("-created_at", "-id")


def order_audit(order):
    return OrderAudit.objects.filter(order=order).select_related("actor").order_by("-created_at", "-id")


def catalog_audit(kind, entity):
    return OrderAudit.objects.filter(
        action__startswith="catalog_",
        details__entity_kind=kind,
        details__entity_id=str(entity.pk),
    ).select_related("actor").order_by("-created_at", "-id")


def pending_admin_count(request, scopes=None):
    """Actionable campaign obligations in the caller's orders.manage scope."""
    now = timezone.now()
    if scopes is None:
        # GET/HEAD projection; writes/direct checks resolve independently.
        if request.method in {"GET", "HEAD"}:
            scopes = access.scopes(request)
        else:
            user = access.actor(request)
            scopes = frozenset() if user is None else access.object_scopes_for(request, user)
    if scopes is not None and not scopes:
        return 0
    return Campaign.objects.filter(access.scope_filter(scopes)).filter(
        actionable_campaign_filter(now),
    ).count()


def pending_member_count(request, member=None):
    if member is None:
        member = access.current_member(request)
    if member is None:
        return 0
    return Order.objects.filter(
        member=member, status="reserved",
        campaign__status__in=("closed", "fulfilling"),
        campaign__prices_finalized_at__isnull=False,
    ).count()


def pending_member_count_for_user(request):
    """Display count for a GET projection that already verified the bound member."""
    return Order.objects.filter(
        member__user_id=request.user.pk, status="reserved",
        campaign__status__in=("closed", "fulfilling"),
        campaign__prices_finalized_at__isnull=False,
    ).count()


def action_campaigns(request, scopes=None):
    now = timezone.now()
    if scopes is None:
        scopes = access.scopes(request)
    if scopes is not None and not scopes:
        return Campaign.objects.none()
    return Campaign.objects.filter(access.scope_filter(scopes)).filter(
        actionable_campaign_filter(now),
    ).order_by("order_closes_at", "title", "pk")
