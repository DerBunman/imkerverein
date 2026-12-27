"""Registered portal adapters; registration is code-owned, never user data.

This module is the stable public facade. The implementation is split by
responsibility into focused ``portal_*`` submodules; their public and private
names stay re-exported here so existing imports, registries and test seams
remain compatible. Built-in adapters are registered once when this facade is
imported.
"""
from .dashboard import DashboardItem as DashboardItem
from .dashboard import DashboardSection as DashboardSection
from .dashboard import board_member as board_member
from .dashboard import cached_projection as cached_projection
from .dashboard import policy_projection_scope as policy_projection_scope
from .dashboard import seed_projection as seed_projection
from .portal_dashboard import _dashboard_sections as _dashboard_sections
from .portal_dashboard import _member_dashboard_sections as _member_dashboard_sections
from .portal_dashboard import annual_feedback_section as annual_feedback_section
from .portal_dashboard import board_equipment_section as board_equipment_section
from .portal_dashboard import board_event_section as board_event_section
from .portal_dashboard import board_fee_section as board_fee_section
from .portal_dashboard import board_finance_section as board_finance_section
from .portal_dashboard import board_order_section as board_order_section
from .portal_dashboard import colony_information_section as colony_information_section
from .portal_dashboard import dashboard_sections as dashboard_sections
from .portal_dashboard import news_section as news_section
from .portal_dashboard import profile_feedback_section as profile_feedback_section
from .portal_navigation import _navigation_context as _navigation_context
from .portal_navigation import authenticated as authenticated
from .portal_navigation import can_manage_equipment as can_manage_equipment
from .portal_navigation import can_manage_news as can_manage_news
from .portal_navigation import can_manage_pages as can_manage_pages
from .portal_navigation import can_manage_roles as can_manage_roles
from .portal_navigation import can_manage_theme as can_manage_theme
from .portal_navigation import can_view_equipment as can_view_equipment
from .portal_navigation import content_route as content_route
from .portal_navigation import navigation_context as navigation_context
from .portal_navigation import navigation_permissions as navigation_permissions
from .portal_navigation import render_navigation_permissions as render_navigation_permissions
from .portal_registration import register_builtin_adapters as _register_builtin_adapters
from .portal_registry import DASHBOARD as DASHBOARD
from .portal_registry import GROUPS as GROUPS
from .portal_registry import NAVIGATION as NAVIGATION
from .portal_registry import TASKS as TASKS
from .portal_registry import NavigationAdapter as NavigationAdapter
from .portal_registry import TaskSource as TaskSource
from .portal_registry import register_dashboard as register_dashboard
from .portal_registry import register_navigation as register_navigation
from .portal_registry import register_task as register_task
from .portal_registry import route_matches as route_matches
from .portal_state import _BOARD_MEMBER_UNSET as _BOARD_MEMBER_UNSET
from .portal_state import _active_state as _active_state
from .portal_state import _current_bound_member as _current_bound_member
from .portal_state import _PortalReadState as _PortalReadState
from .portal_state import member_render_scopes as member_render_scopes
from .portal_state import read_projection as read_projection
from .portal_state import render_membership_allows as render_membership_allows
from .portal_tasks import _SCOPES_UNSET as _SCOPES_UNSET
from .portal_tasks import _equipment_pending as _equipment_pending
from .portal_tasks import _equipment_scopes as _equipment_scopes
from .portal_tasks import _order_admin_count as _order_admin_count
from .portal_tasks import _order_member_count as _order_member_count
from .portal_tasks import _orders_pending as _orders_pending
from .portal_tasks import _shows_dashboard_task_section as _shows_dashboard_task_section
from .portal_tasks import _task_url as _task_url
from .portal_tasks import _tasks_for_state as _tasks_for_state
from .portal_tasks import pending_annual_change_count as pending_annual_change_count
from .portal_tasks import pending_annual_count as pending_annual_count
from .portal_tasks import pending_annual_delivery_count as pending_annual_delivery_count
from .portal_tasks import pending_application_count as pending_application_count
from .portal_tasks import pending_colony_admin_count as pending_colony_admin_count
from .portal_tasks import pending_equipment_extension_count as pending_equipment_extension_count
from .portal_tasks import (
    pending_equipment_loan_extension_count as pending_equipment_loan_extension_count,
)
from .portal_tasks import pending_equipment_loan_notice_count as pending_equipment_loan_notice_count
from .portal_tasks import (
    pending_equipment_loan_overdue_count as pending_equipment_loan_overdue_count,
)
from .portal_tasks import (
    pending_equipment_loan_transfer_count as pending_equipment_loan_transfer_count,
)
from .portal_tasks import (
    pending_equipment_member_transfer_count as pending_equipment_member_transfer_count,
)
from .portal_tasks import pending_equipment_notice_count as pending_equipment_notice_count
from .portal_tasks import pending_equipment_request_count as pending_equipment_request_count
from .portal_tasks import pending_event_delivery_count as pending_event_delivery_count
from .portal_tasks import pending_fee_reminder_count as pending_fee_reminder_count
from .portal_tasks import pending_fulfillment_notice_count as pending_fulfillment_notice_count
from .portal_tasks import pending_inventory_count as pending_inventory_count
from .portal_tasks import pending_order_admin_count as pending_order_admin_count
from .portal_tasks import pending_order_member_count as pending_order_member_count
from .portal_tasks import pending_profile_count as pending_profile_count
from .portal_tasks import pending_tasks as pending_tasks
from .portal_tasks import task_section as task_section

_register_builtin_adapters()
