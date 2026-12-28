"""Import-surface and URL-wiring regressions for the split orders modules."""
from django.urls import URLPattern
from django.utils import timezone

from orders import (
    admin_aggregation_views,
    admin_campaign_views,
    admin_catalog_views,
    admin_order_views,
    admin_urls,
    admin_view_common,
    admin_views,
    selectors,
    selectors_actions,
    selectors_admin,
    selectors_catalog,
    selectors_common,
    selectors_member,
    selectors_preview,
)

SELECTOR_PUBLIC_NAMES = (
    "PAGE_SIZE",
    "AGGREGATION_PAGE_SIZE",
    "MAX_AGGREGATION_ROWS",
    "CATALOG_MODELS",
    "CATALOG_LABELS",
    "CATALOG_SINGULAR",
    "CATALOG_FIELDS",
    "CATALOG_SEARCH_FIELDS",
    "effective_payment_status",
    "decorate_order",
    "member_scope_projection",
    "member_scope_has_any",
    "visible_members_from_scopes",
    "catalog_queryset",
    "catalog_audit",
    "orderable_campaign_filter",
    "open_member_campaigns",
    "member_campaign_access",
    "campaign_products",
    "decorate_campaign_products",
    "member_campaign_detail_queryset",
    "campaign_is_orderable",
    "member_order_editable",
    "member_order_cancellable",
    "active_member_order",
    "preview_for_campaign",
    "preview_for_order_items",
    "own_orders",
    "own_order",
    "order_items",
    "order_shortfall_credits",
    "invoice_ready",
    "invoice_projection",
    "admin_invoice_context",
    "member_invoice_context",
    "member_order_projection",
    "member_order_edit_context",
    "actionable_campaign_filter",
    "admin_campaigns",
    "admin_campaign",
    "campaign_for_replay",
    "admin_campaign_detail_context",
    "campaign_joinable_products",
    "ORDER_FILTER_DEFAULTS",
    "admin_order_queryset",
    "admin_order",
    "admin_order_detail_context",
    "admin_order_edit_context",
    "admin_offline_campaigns",
    "admin_offline_campaign",
    "admin_offline_members",
    "admin_offline_member",
    "aggregation_rows",
    "campaign_audit",
    "order_audit",
    "pending_admin_count",
    "pending_member_count",
    "pending_member_count_for_user",
    "action_campaigns",
)

SELECTOR_SEAMS = (
    "_as_uuid",
    "_receivable_open_subquery",
    "_payment_annotation",
    "_payment_state",
    "_preview_quantity",
    "_preview_quantity_error",
    "_preview_unit_price",
    "_empty_preview_row",
    "_exact_preview_row",
    "_range_preview_row",
    "_preview_exact_line",
    "_preview_range_line",
    "_collect_preview_rows",
    "_variable_preview_totals",
    "_exact_preview_totals",
    "_snapshot_preview_row",
    "_item_price_labels",
    "_snapshot_order_products",
    "_decorate_shortfall_credits",
    "_invoice_consistent_read",
    "_invoice_projection_snapshot",
    "_member_can_confirm_legacy",
    "_edit_products_and_quantities",
    "_admin_order_base_rows",
    "_filter_order_dimensions",
    "_filter_order_search",
    "_filter_order_payment",
    "_validated_order_filters",
    "_admin_can_edit_order",
)

ADMIN_VIEW_NAMES = (
    "index",
    "catalog_list",
    "catalog_create",
    "catalog_edit",
    "campaign_list",
    "campaign_create",
    "campaign_edit",
    "campaign_detail",
    "campaign_product_create",
    "campaign_product_edit",
    "order_list",
    "order_detail",
    "campaign_finalization_preview",
    "invoice",
    "order_edit",
    "order_create",
    "aggregation",
    "aggregation_export",
)

ADMIN_SEAMS = (
    "PAGE_SIZE",
    "DETAIL_PAGE_SIZE",
    "_require_global",
    "_campaign_form_data",
    "_product_form_data",
    "_kind_or_404",
    "_confirmed_form",
    "_run_campaign_status_action",
    "_apply_campaign_action",
    "_shortfall_form",
    "_initial_order_forms",
    "_apply_order_action",
    "_attach_order_actor_labels",
    "_admin_order_detail_context",
    "_edit_preview_token",
    "_offline_selection",
    "_render_offline_members",
    "_offline_cart",
    "_preview_response",
    "_offline_cart_post",
    "_offline_replay_order",
)


def test_selector_facade_reexports_public_api_and_seams():
    for name in (*SELECTOR_PUBLIC_NAMES, *SELECTOR_SEAMS):
        assert hasattr(selectors, name), name
    assert selectors.timezone is timezone
    assert selectors.PAGE_SIZE == admin_view_common.PAGE_SIZE == 25
    assert selectors.AGGREGATION_PAGE_SIZE == 50
    assert selectors.MAX_AGGREGATION_ROWS == 500
    assert selectors.aggregation_rows.__globals__ is vars(selectors)
    assert selectors.decorate_order is selectors_common.decorate_order
    assert selectors.catalog_queryset is selectors_catalog.catalog_queryset
    assert selectors.preview_for_campaign is selectors_preview.preview_for_campaign
    assert selectors.campaign_products is selectors_member.campaign_products
    assert selectors.admin_order is selectors_admin.admin_order
    assert selectors.pending_admin_count is selectors_actions.pending_admin_count


def test_admin_view_facade_reexports_views_and_urls_stay_wired():
    for name in (*ADMIN_VIEW_NAMES, *ADMIN_SEAMS):
        assert hasattr(admin_views, name), name
    assert admin_views.index is admin_campaign_views.index
    assert admin_views.catalog_list is admin_catalog_views.catalog_list
    assert admin_views.order_detail is admin_order_views.order_detail
    assert admin_views.aggregation is admin_aggregation_views.aggregation
    assert admin_views._require_global is admin_view_common._require_global
    assert admin_views.PAGE_SIZE == admin_view_common.PAGE_SIZE == 25
    assert admin_views.DETAIL_PAGE_SIZE == admin_view_common.DETAIL_PAGE_SIZE == 20

    routes = {
        pattern.name: pattern.callback
        for pattern in admin_urls.urlpatterns
        if isinstance(pattern, URLPattern)
    }
    assert set(routes) == set(ADMIN_VIEW_NAMES)
    for name, callback in routes.items():
        assert callback is getattr(admin_views, name), name
