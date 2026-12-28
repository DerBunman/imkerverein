"""Import-surface and pure-helper regressions for the split portal/fulfillment modules."""
from datetime import datetime
from datetime import timezone as dt_timezone
from types import SimpleNamespace
from unittest.mock import patch

from fulfillment import (
    services,
    services_common,
    services_notices,
    services_pickup,
    services_supplier,
)
from website import (
    portal,
    portal_dashboard,
    portal_navigation,
    portal_registry,
    portal_state,
    portal_tasks,
)

PORTAL_PUBLIC_NAMES = (
    "GROUPS",
    "NavigationAdapter",
    "TaskSource",
    "NAVIGATION",
    "DASHBOARD",
    "TASKS",
    "DashboardItem",
    "DashboardSection",
    "register_task",
    "register_navigation",
    "register_dashboard",
    "route_matches",
    "content_route",
    "read_projection",
    "member_render_scopes",
    "render_navigation_permissions",
    "pending_profile_count",
    "pending_colony_admin_count",
    "pending_annual_count",
    "pending_annual_change_count",
    "pending_annual_delivery_count",
    "pending_fee_reminder_count",
    "pending_event_delivery_count",
    "pending_application_count",
    "can_view_equipment",
    "can_manage_equipment",
    "pending_equipment_request_count",
    "pending_equipment_extension_count",
    "pending_equipment_notice_count",
    "pending_inventory_count",
    "pending_equipment_loan_overdue_count",
    "pending_equipment_loan_extension_count",
    "pending_equipment_loan_notice_count",
    "pending_equipment_loan_transfer_count",
    "pending_equipment_member_transfer_count",
    "pending_order_member_count",
    "pending_order_admin_count",
    "pending_fulfillment_notice_count",
    "render_membership_allows",
    "board_finance_section",
    "board_fee_section",
    "board_equipment_section",
    "board_order_section",
    "board_event_section",
    "pending_tasks",
    "task_section",
    "can_manage_roles",
    "can_manage_pages",
    "can_manage_theme",
    "can_manage_news",
    "authenticated",
    "navigation_permissions",
    "navigation_context",
    "dashboard_sections",
    "colony_information_section",
    "profile_feedback_section",
    "annual_feedback_section",
    "news_section",
)

NAVIGATION_KEYS = (
    "internal", "protected-docs", "protected-docs-shared", "protected-docs-admin",
    "fees-own", "colony-own", "member-directory", "events-calendar", "pages", "news",
    "contact-settings", "member-admin", "colony-admin", "member-applications",
    "member-import", "fees", "finances", "annual-cycle", "event-delivery", "circulars",
    "membership-types", "identity", "theme", "roles", "profile", "security",
    "notifications", "equipment", "equipment-admin", "orders", "orders-admin",
    "fulfillment-admin",
)

TASK_KEYS = (
    "equipment-requests", "equipment-extensions", "equipment-notices",
    "equipment-inventory", "equipment-loan_overdue", "equipment-loan_extensions",
    "equipment-loan_notices", "equipment-member_transfers", "equipment-loan_transfers",
    "orders-member", "orders-admin", "fulfillment-notices", "fees-own", "colony-own",
    "colony-admin", "annual-assessments", "annual-changes", "annual-delivery",
    "fee-reminders", "annual-cycle", "event-delivery", "profile-requests",
    "membership-applications",
)

DASHBOARD_SECTION_KEYS = (
    "tasks", "colony-information", "internal-news", "public-news", "board-finances",
    "board-fees", "board-equipment", "board-orders", "board-events",
)

EXPECTED_MAX_TEXT = 300
EXPECTED_MAX_SUPPLIER_ORDER_LINES = 500

SERVICES_PUBLIC_NAMES = (
    "MAX_TEXT",
    "MAX_SUPPLIER_ORDER_LINES",
    "SUPPLIER_ORDER_NUMBER_MAX_LENGTH",
    "NOTICE_CLOSE_REASONS",
    "create_supplier_order",
    "correct_supplier_order",
    "record_goods_receipt",
    "correct_goods_receipt",
    "order_remaining_pickup",
    "record_pickup",
    "correct_pickup",
    "record_full_pickup_locked",
    "close_order_notices_locked",
    "complete_manual_notice",
)


def test_portal_facade_reexports_public_api_and_registries():
    for name in PORTAL_PUBLIC_NAMES:
        assert hasattr(portal, name), name
    assert portal.NAVIGATION is portal_registry.NAVIGATION
    assert portal.DASHBOARD is portal_registry.DASHBOARD
    assert portal.TASKS is portal_registry.TASKS
    assert tuple(portal.NAVIGATION) == NAVIGATION_KEYS
    assert tuple(portal.TASKS) == TASK_KEYS
    assert tuple(portal.DASHBOARD) == DASHBOARD_SECTION_KEYS
    assert portal.TASKS["fulfillment-notices"].count is portal.pending_fulfillment_notice_count
    assert portal.read_projection is portal_state.read_projection
    assert portal.render_navigation_permissions is portal_navigation.render_navigation_permissions
    assert portal.navigation_context is portal_navigation.navigation_context
    assert portal.dashboard_sections is portal_dashboard.dashboard_sections
    assert portal.pending_tasks is portal_tasks.pending_tasks
    assert portal.task_section is portal_tasks.task_section


def test_portal_content_route_preserves_known_matches():
    def match(namespace, url_name, **kwargs):
        return SimpleNamespace(namespace=namespace, url_name=url_name, kwargs=kwargs)

    assert portal.content_route(match("accounts", "home"), "pages") is False
    assert portal.content_route(match("website", "cms"), "pages") is True
    assert portal.content_route(match("website", "cms_page_create"), "pages") is True
    assert portal.content_route(match("website", "news_admin"), "news") is True
    assert portal.content_route(match("website", "news_discard"), "news") is True
    assert portal.content_route(match("website", "cms_edit", key="theme"), "theme") is True
    assert portal.content_route(match("website", "cms_edit", key="theme"), "pages") is False
    assert portal.content_route(match("website", "media_library"), "pages") is False


def test_fulfillment_services_facade_reexports_public_api():
    for name in SERVICES_PUBLIC_NAMES:
        assert hasattr(services, name), name
    assert services.MAX_TEXT == services_common.MAX_TEXT == EXPECTED_MAX_TEXT
    assert services.MAX_SUPPLIER_ORDER_LINES == services_supplier.MAX_SUPPLIER_ORDER_LINES == (
        EXPECTED_MAX_SUPPLIER_ORDER_LINES
    )
    assert services.SUPPLIER_ORDER_NUMBER_MAX_LENGTH == (
        services_supplier.SUPPLIER_ORDER_NUMBER_MAX_LENGTH
    )
    assert services.NOTICE_CLOSE_REASONS is services_notices.NOTICE_CLOSE_REASONS
    assert services.create_supplier_order is services_supplier.create_supplier_order
    assert services.correct_supplier_order is services_supplier.correct_supplier_order
    assert services.record_goods_receipt is services_supplier.record_goods_receipt
    assert services.correct_goods_receipt is services_supplier.correct_goods_receipt
    assert services.order_remaining_pickup is services_pickup.order_remaining_pickup
    assert services.record_pickup is services_pickup.record_pickup
    assert services.correct_pickup is services_pickup.correct_pickup
    assert services.record_full_pickup_locked is services_pickup.record_full_pickup_locked
    assert services.close_order_notices_locked is services_notices.close_order_notices_locked
    assert services.complete_manual_notice is services_notices.complete_manual_notice
    assert services._supplier_order_number.__module__ == "fulfillment.services"


def test_supplier_order_number_facade_uses_patched_uuid_factory(monkeypatch):
    token = "ab" * 32
    now = datetime(2026, 1, 2, 3, 4, 5, tzinfo=dt_timezone.utc)

    class ExistingQuery:
        def exists(self):
            return True

    fake_model = SimpleNamespace(
        objects=SimpleNamespace(filter=lambda **kwargs: ExistingQuery()),
    )
    monkeypatch.setattr(services, "uuid4", lambda: SimpleNamespace(hex=token))
    with patch.object(services_supplier, "SupplierOrder", fake_model):
        number = services._supplier_order_number(now)
    local = services_supplier.timezone.localtime(now)
    prefix = f"LB-{local:%y%m%d}-"
    max_token = services.SUPPLIER_ORDER_NUMBER_MAX_LENGTH - len(prefix)
    assert number == f"{prefix}{token[:max_token].upper()}"
    assert len(number) == services.SUPPLIER_ORDER_NUMBER_MAX_LENGTH


def test_pickup_transition_preserves_status_semantics():
    order = SimpleNamespace(
        status="confirmed", pickup_status="ready", fulfilled_by=None, fulfilled_at=None,
    )
    reopened, newly_fulfilled = services_pickup._apply_pickup_transition(
        order, "actor", "now", True, False,
    )
    assert (reopened, newly_fulfilled) == (False, True)
    assert (order.status, order.pickup_status) == ("fulfilled", "collected")
    assert (order.fulfilled_by, order.fulfilled_at) == ("actor", "now")
    reopened, newly_fulfilled = services_pickup._apply_pickup_transition(
        order, "actor", "later", False, True,
    )
    assert (reopened, newly_fulfilled) == (True, False)
    assert (order.status, order.pickup_status) == ("confirmed", "ready")
    assert (order.fulfilled_by, order.fulfilled_at) == (None, None)
    order.status = "confirmed"
    order.pickup_status = "ready"
    reopened, newly_fulfilled = services_pickup._apply_pickup_transition(
        order, "actor", "now", True, True,
    )
    assert (reopened, newly_fulfilled) == (False, True)
    assert order.pickup_status == "shortfall"
