"""Authorized portal task counts and pending task projection."""
from django.core.exceptions import ValidationError
from django.db.models import Sum
from django.urls import reverse

from accounts.permissions import PermissionCode
from accounts.request_cache import read_cached
from annualcycle import projections as annualcycle_projections
from equipment import access as equipment_access
from equipment import selectors as equipment_selectors
from events import batches as event_batches
from events import manual_delivery as event_delivery
from fees import access as fee_access
from fees import batch as fee_batch
from fees import change_requests as fee_changes
from fees import manual_delivery as fee_delivery
from fees import reminders as fee_reminders
from members import applications, colonies, member_admin, profile_requests, reporting_clock
from orders import access as order_access
from orders import dashboard as order_dashboard
from orders import selectors as order_selectors
from payments import access as payment_access

from .dashboard import DashboardItem, DashboardSection, cached_projection
from .portal_navigation import render_navigation_permissions
from .portal_registry import TASKS
from .portal_state import (
    _active_state,
    member_render_scopes,
    read_projection,
    render_membership_allows,
)


def pending_profile_count(request):
    scope = member_render_scopes(request)[member_admin.MANAGE]
    if scope is not None and not scope:
        return 0
    members = member_admin.visible_from_scopes(scope, frozenset())
    return profile_requests.actionable(members).count()


def pending_colony_admin_count(request):
    scope = member_render_scopes(request)[member_admin.MANAGE]
    if scope is not None and not scope:
        return 0
    members = member_admin.visible_from_scopes(scope, frozenset())
    return colonies.overdue_years(members, reporting_clock.today()).aggregate(
        total=Sum("missing_count", default=0),
    )["total"]


def pending_annual_count(request):
    if request.method in {"GET", "HEAD"}:
        permissions = render_navigation_permissions(request)
        generate, adjust = permissions.get("annual-generate"), permissions.get("annual-adjust")
    else:
        permissions = fee_access.global_permissions(request, codes=fee_batch.CODES)
        generate, adjust = fee_batch.GENERATE in permissions, fee_batch.ADJUST in permissions
    if not (generate or adjust):
        return 0
    scopes = member_render_scopes(request)
    if all(value is not None and not value for value in scopes.values()):
        return 0
    campaign = colonies.reporting_years().filter(reference_date__lte=reporting_clock.today()).first()
    if campaign is None:
        return 0
    members = member_admin.visible_from_scopes(scopes[member_admin.READ], scopes[member_admin.MANAGE])
    try:
        rows = fee_batch.plan(members, campaign)
    except ValidationError:
        return 0
    return sum(bool((generate and row.status == "ready") or (adjust and row.correction_pending)) for row in rows)


def pending_annual_change_count(request):
    if not render_navigation_permissions(request).get("annual-adjust"):
        return 0
    scopes = member_render_scopes(request)
    if all(value is not None and not value for value in scopes.values()):
        return 0
    members = member_admin.visible_from_scopes(scopes[member_admin.READ], scopes[member_admin.MANAGE])
    return fee_changes.pending(members).count()


def pending_annual_delivery_count(request):
    if not render_navigation_permissions(request).get("annual-adjust"):
        return 0
    scopes = member_render_scopes(request)
    if all(value is not None and not value for value in scopes.values()):
        return 0
    members = member_admin.visible_from_scopes(scopes[member_admin.READ], scopes[member_admin.MANAGE])
    return fee_delivery.count(members)


def pending_fee_reminder_count(request):
    if request.method in {"GET", "HEAD"}:
        allowed = render_navigation_permissions(request).get("finances-manage")
    else:
        allowed = payment_access.MANAGE in payment_access.global_permissions(request)
    return fee_reminders.render_count(request) if allowed else 0


def pending_event_delivery_count(request):
    """Manual delivery tasks plus open batched snapshots, shared per request."""
    def load():
        scopes = event_delivery.scope_set(request)
        if scopes[PermissionCode.EVENTS_MANAGE] == frozenset():
            return 0  # no manageable events -> no actionable delivery tasks
        return event_delivery.pending_count(request) + event_batches.pending_count(request)

    return read_cached(request, "events-delivery-count", load)


def pending_application_count(request):
    if member_render_scopes(request)[member_admin.MANAGE] is not None:
        return 0
    if request.method in {"GET", "HEAD"}:
        allowed = render_navigation_permissions(request).get("member-applications", False)
    else:
        allowed = member_admin.can_decide(request)
    return applications.pending_decisions().count() if allowed else 0


def _equipment_scopes(request):
    state = _active_state(request)
    if state is not None:
        if state.equipment_scopes is None:
            state.equipment_scopes = cached_projection(
                request, "equipment-board-scopes",
                lambda: equipment_access.render_scopes(request),
            )
        return state.equipment_scopes
    return equipment_access.render_scopes(request)


def _equipment_pending(request):
    state = _active_state(request)
    if state is not None:
        if state.equipment_pending is None:
            state.equipment_pending = equipment_selectors.equipment_pending_counts(
                request, known_grant=True, member_scopes=member_render_scopes(request),
                scopes=_equipment_scopes(request),
            )
        return state.equipment_pending
    return equipment_selectors.equipment_pending_counts(request)


def pending_equipment_request_count(request):
    return _equipment_pending(request)["requests"]


def pending_equipment_extension_count(request):
    return _equipment_pending(request)["extensions"]


def pending_equipment_notice_count(request):
    return _equipment_pending(request)["notices"]


def pending_inventory_count(request):
    return _equipment_pending(request)["inventory"]


def pending_equipment_loan_overdue_count(request):
    return _equipment_pending(request)["loan_overdue"]


def pending_equipment_loan_extension_count(request):
    return _equipment_pending(request)["loan_extensions"]


def pending_equipment_loan_notice_count(request):
    return _equipment_pending(request)["loan_notices"]


def pending_equipment_loan_transfer_count(request):
    return _equipment_pending(request)["loan_transfers"]


def pending_equipment_member_transfer_count(request):
    if request.method in {"GET", "HEAD"} and not render_navigation_permissions(request).get(
        "equipment",
    ):
        return 0
    return equipment_selectors.pending_member_transfer_count_for_user(request.user)


def _order_member_count(request):
    if request.method in {"GET", "HEAD"}:
        if not render_navigation_permissions(request).get("orders"):
            return 0
        return order_selectors.pending_member_count_for_user(request)
    if order_access.current_member(request) is None:
        return 0
    return order_selectors.pending_member_count(request)


_SCOPES_UNSET = object()


def _order_admin_count(request, scopes=_SCOPES_UNSET):
    if request.method in {"GET", "HEAD"} and not render_navigation_permissions(request).get("orders-admin"):
        return 0
    if scopes is _SCOPES_UNSET:
        return order_selectors.pending_admin_count(request)
    return order_selectors.pending_admin_count(request, scopes=scopes)


def _orders_pending(request):
    state = _active_state(request)
    if state is not None:
        if state.orders_pending is None:
            scopes = _SCOPES_UNSET
            if (
                request.method in {"GET", "HEAD"}
                and render_navigation_permissions(request).get("orders-admin")
            ):
                scopes = order_dashboard.board_scopes(request)
            state.orders_pending = {
                "member": _order_member_count(request),
                "admin": _order_admin_count(request, scopes=scopes),
                "scopes": None if scopes is _SCOPES_UNSET else scopes,
                "scopes_resolved": scopes is not _SCOPES_UNSET,
            }
        return state.orders_pending
    return {
        "member": _order_member_count(request),
        "admin": _order_admin_count(request),
    }


def pending_order_member_count(request):
    return _orders_pending(request)["member"]


def pending_order_admin_count(request):
    return _orders_pending(request)["admin"]


def pending_fulfillment_notice_count(request):
    is_read = request.method in {"GET", "HEAD"}
    if is_read and not render_navigation_permissions(request).get("fulfillment-admin"):
        return 0
    from fulfillment import selectors as fulfillment_selectors

    state = _active_state(request)
    scopes_resolved = False
    scopes = None
    if state is not None:
        if state.orders_pending is None and is_read:
            _orders_pending(request)
        if state.orders_pending is not None:
            scopes_resolved = bool(state.orders_pending.get("scopes_resolved"))
            scopes = state.orders_pending.get("scopes")
    member_scopes = member_render_scopes(request) if is_read else None
    return fulfillment_selectors.pending_manual_notice_count(
        request, known_grant=is_read, scopes=scopes, scopes_resolved=scopes_resolved,
        member_scopes=member_scopes,
    )


def _shows_dashboard_task_section(request):
    match = getattr(request, "resolver_match", None)
    return match is None or (match.namespace == "accounts" and match.url_name == "home")


def _tasks_for_state(request, state):
    if state.tasks is not None:
        return state.tasks
    if not request.user.is_authenticated or not render_membership_allows(request):
        state.tasks = ()
        return state.tasks
    is_read = request.method in {"GET", "HEAD"}
    equipment_enabled = True
    equipment_member_enabled = True
    if is_read:
        # The shared navigation projection already answered this fresh;
        # skip all equipment task queries when no matching grant exists.
        navigation = render_navigation_permissions(request)
        equipment_enabled = bool(navigation.get("equipment-admin"))
        equipment_member_enabled = bool(navigation.get("equipment"))
    projected = render_navigation_permissions(request) if is_read else {}
    orders_member_enabled = projected.get("orders", True) if is_read else True
    orders_admin_enabled = projected.get("orders-admin", True) if is_read else True
    fulfillment_admin_enabled = projected.get("fulfillment-admin", True) if is_read else True
    annual_cycle_enabled = projected.get("annual-cycle", True) if is_read else True
    if is_read and not annual_cycle_enabled and _shows_dashboard_task_section(request):
        # Responsible non-finance roles get their own due plan tasks in the dashboard
        # task list; on other pages the annual-cycle navigation entry is finance-scoped.
        annual_cycle_enabled = annualcycle_projections.portal_visible(request, finance=False)
    if is_read and equipment_enabled:
        _equipment_pending(request)
    if is_read and (orders_member_enabled or orders_admin_enabled):
        _orders_pending(request)
    state.tasks = tuple(
        (key, source, count) for key, source in TASKS.items()
        if not (
            is_read and key.startswith("equipment-")
            and not key.startswith("equipment-member")
            and not equipment_enabled
        )
        and not (
            is_read and key.startswith("equipment-member")
            and not equipment_member_enabled
        )
        and not (is_read and key == "orders-member" and not orders_member_enabled)
        and not (is_read and key == "orders-admin" and not orders_admin_enabled)
        and not (is_read and key == "fulfillment-notices" and not fulfillment_admin_enabled)
        and not (is_read and key == "annual-cycle" and not annual_cycle_enabled)
        and (count := source.count(request)) > 0
    )
    return state.tasks


def pending_tasks(request):
    """Fresh task projection; share only inside one synchronous evaluation.

    Never stores a request cache and never authorizes writes.
    """
    state = _active_state(request)
    if state is not None:
        return _tasks_for_state(request, state)
    with read_projection(request) as state:
        return _tasks_for_state(request, state)


def _task_url(request, source):
    query = source.query_for(request) if source.query_for is not None else source.query
    return reverse(source.route) + query


def task_section(request):
    items = tuple(
        DashboardItem(
            title=source.title, url=_task_url(request, source),
            description=source.description, task_count=count,
        )
        for _, source, count in pending_tasks(request)
    )
    return DashboardSection("Offene Aufgaben", items, "", priority=0) if items else None
