"""Import-surface, URL-wiring and patch-seam regressions for the split equipment modules."""
from unittest.mock import patch

from django.urls import URLPattern

from equipment import (
    admin_urls,
    selectors,
    selectors_admin,
    selectors_catalog,
    selectors_common,
    selectors_member,
    selectors_overview,
    selectors_transfers,
    services,
    services_common,
    services_inventory,
    services_loans,
    services_notices,
    services_reservations,
    services_transfers,
    urls,
    views,
    views_admin,
    views_admin_loans,
    views_common,
    views_export,
    views_member,
)

SERVICE_NAMES = (
    "MAX_LOAN_DAYS",
    "MAX_NUMBER_LENGTH",
    "MAX_TEXT_LENGTH",
    "create_type",
    "update_type",
    "create_asset",
    "update_asset",
    "set_asset_status",
    "record_inventory_communication",
    "request_reservation",
    "create_offline_reservation",
    "confirm_reservation",
    "reject_reservation",
    "cancel_own_reservation",
    "cancel_reservation",
    "request_extension",
    "decide_extension",
    "issue_loan",
    "return_loan",
    "request_loan_extension",
    "decide_loan_extension",
    "report_loan_transfer",
    "record_phone_loan_transfer",
    "accept_loan_transfer",
    "confirm_loan_transfer_offline",
    "reject_loan_transfer_by_target",
    "decide_loan_transfer",
    "cancel_loan_transfer",
    "record_manual_notice",
    "has_confirmed_overlap",
    "confirmation_conflicts",
    "confirmed_overlaps",
    "effective_max_loan_days",
)

SELECTOR_NAMES = (
    "PAGE_SIZE",
    "INTERVAL_LIMIT",
    "CONFLICT_LIMIT",
    "OVERVIEW_STATUSES",
    "OVERVIEW_UNKNOWN_STATUS",
    "OVERVIEW_FILTER_STATUSES",
    "OVERVIEW_STATUS_LABELS",
    "OCCUPANCY_STATUS_LABELS",
    "RETURNS_PAGE_SIZE",
    "effective_max_loan_days",
    "asset_scope_filter",
    "type_scope_filter",
    "confirmation_conflicts",
    "catalog_projection",
    "asset_transparency",
    "_reservations_by_asset",
    "own_reservation",
    "own_loan",
    "member_loan_role",
    "eligible_transfer_targets",
    "pending_member_transfer_count_for_user",
    "member_responsibility_intervals",
    "admin_reservation",
    "admin_loan_context",
    "issue_reservations",
    "inventory_assets",
    "audit_queryset",
    "visible_notices",
    "pending_counts",
    "equipment_pending_counts",
    "pending_loan_counts",
    "admin_overview",
    "admin_loans_export",
    "annotate_search_assets",
    "overview_status_counts",
)

VIEW_NAMES = (
    "catalog",
    "inventory_changes",
    "asset_detail",
    "my_reservations",
    "my_loans",
    "my_transfers",
    "member_loan_detail",
    "reservation_detail",
    "admin_index",
    "type_list",
    "type_create",
    "type_detail",
    "asset_list",
    "asset_create",
    "admin_asset_detail",
    "reservation_list",
    "reservation_create",
    "admin_reservation_detail",
    "loan_list",
    "loan_create",
    "admin_loan_detail",
    "inventory_communications",
    "reminder_settings",
    "notice_list",
    "inventory_export",
    "loans_export",
)

VIEW_SEAMS = (
    "PAGE_SIZE",
    "SEARCH_MIN_LENGTH",
    "MEMBER_SEARCH_LIMIT",
    "LOCAL_TIME_CANDIDATES",
    "RESERVATION_OPTION_LIMIT",
    "_member_or_deny",
    "_validation_text",
    "_as_uuid",
    "_extensions_page",
    "_member_at_moment",
)


def test_services_facade_reexports_original_surface():
    for name in SERVICE_NAMES:
        assert hasattr(services, name), name
    assert services.MAX_LOAN_DAYS == 3650
    assert services.MAX_NUMBER_LENGTH == 120
    assert services.MAX_TEXT_LENGTH == 300
    assert services.create_type is services_inventory.create_type
    assert services.set_asset_status is services_inventory.set_asset_status
    assert services.confirm_reservation is services_reservations.confirm_reservation
    assert services.decide_extension is services_reservations.decide_extension
    assert services.issue_loan is services_loans.issue_loan
    assert services.decide_loan_extension is services_loans.decide_loan_extension
    assert services.decide_loan_transfer is services_transfers.decide_loan_transfer
    assert services.record_manual_notice is services_notices.record_manual_notice
    assert services.has_confirmed_overlap is selectors.has_confirmed_overlap
    assert services._actor is services_common._actor
    assert services._audit is services_common._audit


def test_services_facade_keeps_overlap_patch_seam():
    sentinel = object()
    with patch.object(services, "has_confirmed_overlap", sentinel):
        assert services_reservations._service_module().has_confirmed_overlap is sentinel
    assert services.has_confirmed_overlap is selectors_common.has_confirmed_overlap


def test_selectors_facade_reexports_public_api_and_seams():
    for name in SELECTOR_NAMES:
        assert hasattr(selectors, name), name
    assert selectors.PAGE_SIZE == 20
    assert selectors.INTERVAL_LIMIT == 3
    assert selectors.CONFLICT_LIMIT == 5
    assert selectors.RETURNS_PAGE_SIZE == 10
    assert selectors.catalog_projection is selectors_catalog.catalog_projection
    assert selectors.asset_transparency is selectors_catalog.asset_transparency
    assert selectors.member_loan_role is selectors_transfers.member_loan_role
    assert selectors.own_loan is selectors_member.own_loan
    assert selectors.admin_loan_context is selectors_admin.admin_loan_context
    assert selectors.admin_overview is selectors_overview.admin_overview
    assert selectors._reservations_by_asset is selectors_catalog._reservations_by_asset
    assert selectors._member_key is selectors_common._member_key


def test_selectors_facade_keeps_catalog_patch_seam():
    sentinel = object()
    with patch.object(selectors, "_reservations_by_asset", sentinel):
        assert selectors_catalog._selector_module()._reservations_by_asset is sentinel
    assert selectors._reservations_by_asset is selectors_catalog._reservations_by_asset


def test_views_facade_reexports_views_and_urls_stay_wired():
    for name in (*VIEW_NAMES, *VIEW_SEAMS):
        assert hasattr(views, name), name
    assert views.PAGE_SIZE == selectors.PAGE_SIZE == views_common.PAGE_SIZE
    assert views.catalog is views_member.catalog
    assert views.member_loan_detail is views_member.member_loan_detail
    assert views.admin_index is views_admin.admin_index
    assert views.admin_reservation_detail is views_admin.admin_reservation_detail
    assert views.loan_create is views_admin_loans.loan_create
    assert views.admin_loan_detail is views_admin_loans.admin_loan_detail
    assert views.inventory_export is views_export.inventory_export
    assert views.loans_export is views_export.loans_export
    assert views._extensions_page is views_common._extensions_page

    member_routes = {
        pattern.name: pattern.callback
        for pattern in urls.urlpatterns
        if isinstance(pattern, URLPattern)
    }
    admin_routes = {
        pattern.name: pattern.callback
        for pattern in admin_urls.urlpatterns
        if isinstance(pattern, URLPattern)
    }
    assert set(member_routes) == {
        "catalog", "inventory_changes", "my_loans", "member_loan_detail",
        "my_transfers", "my_reservations", "reservation_detail", "asset_detail",
    }
    assert set(admin_routes) == {
        "index", "type_list", "type_create", "type_detail", "asset_list",
        "asset_create", "asset_detail", "reservation_list", "reservation_create",
        "reservation_detail", "loan_list", "loan_create", "loan_detail",
        "notice_list", "reminder_settings", "inventory_export", "loan_export",
        "inventory_communications",
    }
    for callback in (*member_routes.values(), *admin_routes.values()):
        assert callback is getattr(views, callback.__name__), callback.__name__
