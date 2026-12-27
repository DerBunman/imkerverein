"""Bounded read projections for collective orders (#53-#57).

Public and internal top-level names stay importable from this module. Focused
read projections live in the ``orders.selectors_*`` submodules; the aggregation
projection stays here because callers and tests patch
``orders.selectors.MAX_AGGREGATION_ROWS`` on this module.
"""
from types import SimpleNamespace

from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import (
    BigIntegerField,
    Case,
    F,
    IntegerField,
    OuterRef,
    Subquery,
    Sum,
    Value,
    When,
)
from django.db.models.functions import Coalesce
from django.utils import timezone as timezone  # legacy patch target orders.selectors.timezone

from payments import balances
from payments.models import Receivable

from . import access
from . import pricing as pricing
from .models import Campaign, OrderItem, OrderItemCorrection
from .selectors_actions import action_campaigns as action_campaigns
from .selectors_actions import campaign_audit as campaign_audit
from .selectors_actions import order_audit as order_audit
from .selectors_actions import pending_admin_count as pending_admin_count
from .selectors_actions import pending_member_count as pending_member_count
from .selectors_actions import pending_member_count_for_user as pending_member_count_for_user
from .selectors_admin import ORDER_FILTER_DEFAULTS as ORDER_FILTER_DEFAULTS
from .selectors_admin import _admin_can_edit_order as _admin_can_edit_order
from .selectors_admin import _admin_order_base_rows as _admin_order_base_rows
from .selectors_admin import _filter_order_dimensions as _filter_order_dimensions
from .selectors_admin import _filter_order_payment as _filter_order_payment
from .selectors_admin import _filter_order_search as _filter_order_search
from .selectors_admin import _validated_order_filters as _validated_order_filters
from .selectors_admin import actionable_campaign_filter as actionable_campaign_filter
from .selectors_admin import admin_campaign as admin_campaign
from .selectors_admin import admin_campaign_detail_context as admin_campaign_detail_context
from .selectors_admin import admin_campaigns as admin_campaigns
from .selectors_admin import admin_invoice_context as admin_invoice_context
from .selectors_admin import admin_offline_campaign as admin_offline_campaign
from .selectors_admin import admin_offline_campaigns as admin_offline_campaigns
from .selectors_admin import admin_offline_member as admin_offline_member
from .selectors_admin import admin_offline_members as admin_offline_members
from .selectors_admin import admin_order as admin_order
from .selectors_admin import admin_order_detail_context as admin_order_detail_context
from .selectors_admin import admin_order_edit_context as admin_order_edit_context
from .selectors_admin import admin_order_queryset as admin_order_queryset
from .selectors_admin import campaign_for_replay as campaign_for_replay
from .selectors_admin import campaign_joinable_products as campaign_joinable_products
from .selectors_catalog import CATALOG_FIELDS as CATALOG_FIELDS
from .selectors_catalog import CATALOG_LABELS as CATALOG_LABELS
from .selectors_catalog import CATALOG_MODELS as CATALOG_MODELS
from .selectors_catalog import CATALOG_SEARCH_FIELDS as CATALOG_SEARCH_FIELDS
from .selectors_catalog import CATALOG_SINGULAR as CATALOG_SINGULAR
from .selectors_catalog import catalog_audit as catalog_audit
from .selectors_catalog import catalog_queryset as catalog_queryset
from .selectors_common import _as_uuid as _as_uuid
from .selectors_common import _payment_annotation as _payment_annotation
from .selectors_common import _payment_state as _payment_state
from .selectors_common import _receivable_open_subquery as _receivable_open_subquery
from .selectors_common import decorate_order as decorate_order
from .selectors_common import effective_payment_status as effective_payment_status
from .selectors_common import member_scope_has_any as member_scope_has_any
from .selectors_common import member_scope_projection as member_scope_projection
from .selectors_common import visible_members_from_scopes as visible_members_from_scopes
from .selectors_member import _decorate_shortfall_credits as _decorate_shortfall_credits
from .selectors_member import _edit_products_and_quantities as _edit_products_and_quantities
from .selectors_member import _invoice_consistent_read as _invoice_consistent_read
from .selectors_member import _invoice_projection_snapshot as _invoice_projection_snapshot
from .selectors_member import _member_can_confirm_legacy as _member_can_confirm_legacy
from .selectors_member import active_member_order as active_member_order
from .selectors_member import campaign_is_orderable as campaign_is_orderable
from .selectors_member import campaign_products as campaign_products
from .selectors_member import decorate_campaign_products as decorate_campaign_products
from .selectors_member import invoice_projection as invoice_projection
from .selectors_member import invoice_ready as invoice_ready
from .selectors_member import member_campaign_access as member_campaign_access
from .selectors_member import member_campaign_detail_queryset as member_campaign_detail_queryset
from .selectors_member import member_invoice_context as member_invoice_context
from .selectors_member import member_order_cancellable as member_order_cancellable
from .selectors_member import member_order_edit_context as member_order_edit_context
from .selectors_member import member_order_editable as member_order_editable
from .selectors_member import member_order_projection as member_order_projection
from .selectors_member import open_member_campaigns as open_member_campaigns
from .selectors_member import order_items as order_items
from .selectors_member import order_shortfall_credits as order_shortfall_credits
from .selectors_member import orderable_campaign_filter as orderable_campaign_filter
from .selectors_member import own_order as own_order
from .selectors_member import own_orders as own_orders
from .selectors_preview import _collect_preview_rows as _collect_preview_rows
from .selectors_preview import _empty_preview_row as _empty_preview_row
from .selectors_preview import _exact_preview_row as _exact_preview_row
from .selectors_preview import _exact_preview_totals as _exact_preview_totals
from .selectors_preview import _item_price_labels as _item_price_labels
from .selectors_preview import _preview_exact_line as _preview_exact_line
from .selectors_preview import _preview_quantity as _preview_quantity
from .selectors_preview import _preview_quantity_error as _preview_quantity_error
from .selectors_preview import _preview_range_line as _preview_range_line
from .selectors_preview import _preview_unit_price as _preview_unit_price
from .selectors_preview import _range_preview_row as _range_preview_row
from .selectors_preview import _snapshot_order_products as _snapshot_order_products
from .selectors_preview import _snapshot_preview_row as _snapshot_preview_row
from .selectors_preview import _variable_preview_totals as _variable_preview_totals
from .selectors_preview import preview_for_campaign as preview_for_campaign
from .selectors_preview import preview_for_order_items as preview_for_order_items

PAGE_SIZE = 25
AGGREGATION_PAGE_SIZE = 50
MAX_AGGREGATION_ROWS = 500


def aggregation_rows(request, *, campaign_id=""):
    """Grouped quantities per campaign/product with paid/unpaid separation.

    Orders are binding from submission; after price finalization they are
    automatically confirmed and form the supplier demand including still unpaid
    orders, while unpaid quantities are shown separately. Open binding orders
    before price finalization stay in their own bucket. No silent truncation:
    more than MAX_AGGREGATION_ROWS raises an explicit validation error.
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
    correction_subquery = Subquery(
        OrderItemCorrection.objects.filter(order_item_id=OuterRef("pk"))
        .values("order_item_id").annotate(total=Sum("quantity_delta")).values("total")[:1],
        output_field=IntegerField(),
    )
    item_rows = (
        OrderItem.objects.filter(order__campaign_id__in=campaign_ids)
        .annotate(
            correction_delta=Coalesce(correction_subquery, Value(0), output_field=IntegerField()),
        )
        .annotate(effective_quantity=F("quantity") + F("correction_delta"))
        .annotate(open_cents=open_subquery)
        .values(
            "order__campaign_id", "campaign_product_id", "product_name", "category_name",
            "supplier_name", "unit_name", "unit_abbreviation",
        )
        .annotate(
            reserved_qty=Coalesce(Sum(Case(
                When(order__status="reserved", order__binding=True, then=F("effective_quantity")),
                default=Value(0), output_field=IntegerField(),
            )), Value(0)),
            legacy_reserved_qty=Coalesce(Sum(Case(
                When(order__status="reserved", order__binding=False, then=F("effective_quantity")),
                default=Value(0), output_field=IntegerField(),
            )), Value(0)),
            confirmed_qty=Coalesce(Sum(Case(
                When(order__status__in=("confirmed", "fulfilled"), then=F("effective_quantity")),
                default=Value(0), output_field=IntegerField(),
            )), Value(0)),
            paid_qty=Coalesce(Sum(Case(
                When(
                    order__status__in=("confirmed", "fulfilled"), open_cents__lte=0,
                    then=F("effective_quantity"),
                ),
                default=Value(0), output_field=IntegerField(),
            )), Value(0)),
            unpaid_qty=Coalesce(Sum(Case(
                When(
                    order__status__in=("confirmed", "fulfilled"), open_cents__gt=0,
                    then=F("effective_quantity"),
                ),
                default=Value(0), output_field=IntegerField(),
            )), Value(0)),
            cancelled_qty=Coalesce(Sum(Case(
                When(order__status="cancelled", then=F("effective_quantity")),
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
            "legacy_reserved": row["legacy_reserved_qty"] or 0,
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
