"""Registered portal adapters; registration is code-owned, never user data."""

from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace

from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Sum
from django.http import HttpRequest
from django.urls import ResolverMatch, reverse
from django.utils import timezone

from accounts import mfa, policy, role_admin
from accounts.permissions import PermissionCode
from accounts.request_cache import read_cached
from annualcycle import projections as annualcycle_projections
from circulars import access as circulars_access
from equipment import access as equipment_access
from equipment import dashboard as equipment_dashboard
from equipment import selectors as equipment_selectors
from events import access as event_access
from events import batches as event_batches
from events import dashboard as event_dashboard
from events import manual_delivery as event_delivery
from fees import access as fee_access
from fees import account_views as fee_account
from fees import batch as fee_batch
from fees import change_requests as fee_changes
from fees import dashboard as fee_dashboard
from fees import manual_delivery as fee_delivery
from fees import reminders as fee_reminders
from members import (
    applications,
    colonies,
    colony_history,
    import_service,
    member_admin,
    member_directory,
    profile,
    profile_requests,
    protected_documents,
    reporting_clock,
    type_admin,
)
from members import dashboard as members_dashboard
from members.selectors import bound_account_allows, club_membership_summary
from notifications import contact_settings
from orders import access as order_access
from orders import dashboard as order_dashboard
from orders import selectors as order_selectors
from payments import access as payment_access
from payments import dashboard as payment_dashboard

from . import cms, news
from .dashboard import (
    DashboardItem,
    DashboardSection,
    board_member,
    cached_projection,
    policy_projection_scope,
    seed_projection,
)

GROUPS = (
    ("member", "Mitgliederbereich"),
    ("website", "Webseitenverwaltung"),
    ("club", "Vereinsverwaltung"),
    ("administration", "Administration"),
    ("account", "Mein Konto"),
)


@dataclass(frozen=True)
class NavigationAdapter:
    key: str
    group: str
    route: str
    label: str
    allowed: Callable[[HttpRequest], bool]
    matches: Callable[[ResolverMatch], bool]
    kwargs: tuple[tuple[str, str], ...] = ()
    icon: str = "file"


@dataclass(frozen=True)
class TaskSource:
    navigation_key: str
    title: str
    route: str
    count: Callable[[HttpRequest], int]
    description: str = ""
    query: str = ""
    query_for: Callable[[HttpRequest], str] | None = None


NAVIGATION = {}
DASHBOARD = {}
TASKS = {}


def register_task(key, source):
    """Register a code-owned, independently authorized actionable count."""
    if key in TASKS or source.navigation_key not in NAVIGATION:
        raise ValueError(f"Invalid or duplicate portal task adapter: {key}")
    TASKS[key] = source


_BOARD_MEMBER_UNSET = object()


@dataclass
class _PortalReadState:
    request: HttpRequest
    membership_allows: bool | None = None
    navigation: dict | None = None
    member_scopes: dict | None = None
    tasks: tuple | None = None
    equipment_pending: dict | None = None
    orders_pending: dict | None = None
    equipment_scopes: dict | None = None
    bound_member: object = _BOARD_MEMBER_UNSET


_READ_STATE: ContextVar[_PortalReadState | None] = ContextVar(
    "portal_read_state", default=None,
)


def _active_state(request):
    state = _READ_STATE.get()
    return state if state is not None and state.request is request else None


@contextmanager
def read_projection(request):
    """Share one fresh GET/HEAD projection only for this synchronous operation.

    The state lives in a context variable and is reset on exit; it is never
    stored on the request, passed across requests or used for authorization of
    writes/object access. Within this single synchronous render scope, render
    helpers intentionally share one read-only snapshot; callers must not
    mutate authorization facts inside the scope and expect cached render values
    to refresh. Public checks outside the scope are fresh. Current callers are
    synchronous; async tasks must not inherit/reuse the mutable state across
    task boundaries.
    """
    current = _active_state(request)
    if current is not None:
        yield current
        return
    with policy_projection_scope(request):
        token = _READ_STATE.set(_PortalReadState(request=request))
        try:
            yield _READ_STATE.get()
        finally:
            _READ_STATE.reset(token)


def member_render_scopes(request):
    state = _active_state(request)
    if state is not None:
        if state.member_scopes is None:
            state.member_scopes = cached_projection(
                request, "member-board-scopes",
                lambda: member_admin.scopes_many(
                    request, member_admin.READ, member_admin.MANAGE,
                ),
            )
        return state.member_scopes
    return member_admin.scopes_many(request, member_admin.READ, member_admin.MANAGE)


def render_navigation_permissions(request):
    state = _active_state(request)
    if state is not None:
        if state.navigation is None:
            state.navigation = navigation_permissions(request)
        return state.navigation
    return navigation_permissions(request)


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


def can_view_equipment(request):
    """Member navigation: fresh active-bound-member/MFA check, no cached profile."""
    return equipment_access.current_member(request) is not None


def can_manage_equipment(request):
    """Fresh equipment steward check; never reuse a cached grant projection."""
    return equipment_access.can_manage_any(request)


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


def render_membership_allows(request):
    state = _active_state(request)
    if state is not None:
        if state.membership_allows is None:
            state.membership_allows = bound_account_allows(
                request.user, timezone.localdate(),
            )
        return state.membership_allows
    return bound_account_allows(request.user, timezone.localdate())


def _current_bound_member(request):
    """Fresh verified bound active member; cached only per HTTP render scope."""
    state = _active_state(request)
    if state is not None and state.bound_member is not _BOARD_MEMBER_UNSET:
        return state.bound_member
    value = board_member(request) if request.user.is_authenticated else None
    if state is not None:
        state.bound_member = value
    return value


def board_finance_section(request):
    if _current_bound_member(request) is None:
        return None
    return payment_dashboard.board_section(request)


def board_fee_section(request):
    if _current_bound_member(request) is None:
        return None
    return fee_dashboard.board_section(request)


def board_equipment_section(request):
    if _current_bound_member(request) is None:
        return None
    return equipment_dashboard.board_section(request)


def board_order_section(request):
    if _current_bound_member(request) is None:
        return None
    return order_dashboard.board_section(request)


def board_event_section(request):
    if _current_bound_member(request) is None:
        return None
    return event_dashboard.board_section(request)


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


def register_navigation(adapter):
    """Call from implemented modules at startup; supply trusted policy and route matcher."""
    if adapter.key in NAVIGATION or adapter.group not in dict(GROUPS):
        raise ValueError(f"Invalid or duplicate portal navigation adapter: {adapter.key}")
    NAVIGATION[adapter.key] = adapter


def register_dashboard(key, provider):
    """Provider returns an authorized personal section, or None when not available."""
    if key in DASHBOARD:
        raise ValueError(f"Duplicate dashboard adapter: {key}")
    DASHBOARD[key] = provider


def route_matches(namespace, *names, prefix=None):
    return lambda match: match.namespace == namespace and (
        match.url_name in names or (prefix is not None and (match.url_name or "").startswith(prefix))
    )


def content_route(match, kind):
    if match.namespace != "website":
        return False
    name, key = match.url_name or "", match.kwargs.get("key")
    if kind == "pages" and name in {"cms", "cms_page_create"}:
        return True
    if kind == "news" and name in {"news_admin", "news_create", "news_archive", "news_discard"}:
        return True
    if not name.startswith(("cms_", "media_")):
        return False
    if kind == "theme":
        return key == "theme"
    if kind == "news":
        return cms.is_news(key)
    return cms.is_page(key)


def can_manage_roles(request):
    if request.method in {"GET", "HEAD"} and not mfa.verification_marker(request):
        return False
    try:
        role_admin.current_authority(request)
        return True
    except PermissionDenied:
        return False


def can_manage_pages(request):
    return bool(cms.editable_page_keys(request))


def can_manage_theme(request):
    return any(cms.authorized(request, "theme", publish=publish) for publish in (False, True))


def can_manage_news(request):
    return (any(cms.authorized(request, "news", publish=publish) for publish in (False, True))
            or cms.editor_documents(request).exists())


def authenticated(request):
    return request.user.is_authenticated


def navigation_permissions(request):
    """Batch built-in menu visibility only; registered endpoint policies remain independent."""
    projected = cms.theme_navigation_permissions(request)
    if request.method not in {"GET", "HEAD"}:
        return projected
    projected.update(cms.content_navigation_permissions(request))
    content_scopes = cms.permission_scopes_many(
        request, PermissionCode.CONTENT_EDIT, PermissionCode.CONTENT_PUBLISH,
    )
    projected["circulars"] = any(value is None for value in content_scopes.values())
    codes = {
        "contact-settings": PermissionCode.WEBSITE_MANAGE_CONTACT,
        "member-applications": PermissionCode.MEMBERS_APPLICATIONS,
        "member-import": PermissionCode.MEMBERS_IMPORT,
        "member-export": PermissionCode.MEMBERS_EXPORT,
    }
    granted, equipment_member = policy.local_portal_navigation_projection(
        request, codes.values(),
        global_object_permissions=fee_access.READ_CODES + payment_access.READ_CODES + fee_batch.CODES,
        any_scope_object_permissions=equipment_access.EQUIPMENT_CODES + (order_access.MANAGE,),
    )
    projected["fees"] = bool(granted.intersection(fee_access.READ_CODES))
    projected["annual-generate"] = fee_batch.GENERATE in granted
    projected["annual-adjust"] = fee_batch.ADJUST in granted
    projected["finances"] = bool(granted.intersection(payment_access.READ_CODES))
    projected["finances-manage"] = payment_access.MANAGE in granted
    projected["annual-cycle"] = projected["finances"]
    if projected["finances"]:
        # Prime the cached GET/HEAD projection for the finance-scoped task adapter.
        annualcycle_projections.portal_visible(request, finance=True)
    projected["equipment"] = equipment_member
    projected["member-directory"] = equipment_member
    projected["equipment-admin"] = bool(granted.intersection(set(equipment_access.EQUIPMENT_CODES)))
    projected["orders"] = equipment_member
    projected["orders-admin"] = order_access.MANAGE in granted
    projected["fulfillment-admin"] = order_access.MANAGE in granted
    projected.update({key: code in granted for key, code in codes.items()})
    return projected


def _navigation_context(request):
    match = request.resolver_match
    if not request.user.is_authenticated or not match or not (
        match.namespace == "accounts" or any(adapter.matches(match) for adapter in NAVIGATION.values())
    ):
        return {"portal_groups": [], "show_role_admin": False, "show_cms": False, "show_internal_news": False}

    visible = {}
    groups = {key: [] for key, _ in GROUPS}
    active = "dashboard" if match.namespace == "accounts" and match.url_name == "home" else ""
    restricted = not render_membership_allows(request)
    projected = render_navigation_permissions(request) if not restricted else {}
    tasks = pending_tasks(request) if not restricted else ()
    task_counts = {}
    for _, source, count in tasks:
        task_counts[source.navigation_key] = task_counts.get(source.navigation_key, 0) + count
    for adapter in NAVIGATION.values():
        # Technical role administration is independent of membership, and still
        # requires its own existing explicit authority and MFA checks.
        if restricted and adapter.key not in {"profile", "security", "notifications", "roles"}:
            continue
        if adapter.key in {"member-admin", "colony-admin"}:
            allowed = any(value is None or bool(value) for value in member_render_scopes(request).values())
        else:
            allowed = projected[adapter.key] if adapter.key in projected else adapter.allowed(request)
        if not allowed:
            continue
        visible[adapter.key] = True
        selected = adapter.matches(match) and not active
        if selected:
            active = adapter.key
        groups[adapter.group].append({
            "label": adapter.label,
            "icon": adapter.icon,
            "url": reverse(adapter.route, kwargs=dict(adapter.kwargs)),
            "active": selected,
            "task_count": task_counts.get(adapter.key, 0),
        })
    return {
        "portal_groups": [
            {"key": key, "label": label, "items": groups[key],
             "task_count": sum(item["task_count"] for item in groups[key])}
            for key, label in GROUPS if groups[key]
        ],
        "portal_task_total": sum(task_counts[key] for key in visible if key in task_counts),
        "equipment_counts": {key.removeprefix("equipment-"): count for key, _, count in tasks
                             if key.startswith("equipment-")},
        "profile_task_count": next((count for key, _, count in tasks if key == "profile-requests"), 0),
        "colony_task_count": next((count for key, _, count in tasks if key == "colony-own"), 0),
        "portal_active": active,
        "show_role_admin": visible.get("roles", False),
        "show_pages": visible.get("pages", False),
        "show_theme": visible.get("theme", False),
        "show_news_admin": visible.get("news", False),
        "show_cms": any(visible.get(key) for key in ("pages", "theme", "news")),
        "show_internal_news": visible.get("internal", False),
        "show_member_export": visible.get("member-admin", False) and projected.get("member-export", False),
    }


def navigation_context(request):
    state = _active_state(request)
    if state is not None:
        return _navigation_context(request)
    with read_projection(request):
        return _navigation_context(request)


def _member_dashboard_sections(request, bound_member, today):
    summary = club_membership_summary(today)
    membership_section = DashboardSection(
        "Mitglieder des Vereins", (), "", priority=9, membership_summary=summary,
    )
    history = colony_history.dashboard_history(bound_member, request.user, today)
    colony_section = (
        DashboardSection("Völkerbestand des Vereins", (), "", priority=10,
                         colony_history=history)
        if history is not None else None
    )
    scopes = member_render_scopes(request)
    if members_dashboard.scope_state(scopes)[0] == "global":
        membership_section = replace(
            membership_section,
            links=members_dashboard.membership_links(request),
        )
        if colony_section is not None:
            colony_section = replace(
                colony_section,
                links=members_dashboard.colony_links(request),
            )
    sections = [membership_section]
    if colony_section is not None:
        sections.append(colony_section)
    scoped_section = members_dashboard.board_section(
        request, bound_member, today=today,
    )
    if scoped_section is not None:
        sections.append(scoped_section)
    return sections


def _dashboard_sections(request, *, member=None):
    if not request.user.is_authenticated or not render_membership_allows(request):
        return []
    today = timezone.localdate()
    bound_member = board_member(request) if member is not None else None
    state = _active_state(request)
    if state is not None:
        state.bound_member = bound_member
    # The same response renders navigation below. Prime its grouped content
    # scopes before news providers would separately resolve the principal.
    if request.method in {"GET", "HEAD"}:
        projected = render_navigation_permissions(request)
        seed_projection(request, "board-navigation-flags", projected)
    sections = [section for provider in DASHBOARD.values() if (section := provider(request)) is not None]
    # The dashboard already resolved its own member; skip the extra profile
    # projection entirely for unbound accounts. The provider reauthorizes reads.
    if member is not None:
        if (section := profile_feedback_section(request)) is not None:
            sections.append(section)
        if (section := annual_feedback_section(request)) is not None:
            sections.append(section)
    if bound_member is not None:
        sections.extend(_member_dashboard_sections(request, bound_member, today))
    # Stable ties preserve the provider's domain-specific ordering (e.g. news recency).
    return [
        replace(section, items=tuple(sorted(section.items, key=lambda item: item.priority)))
        for section in sorted(sections, key=lambda section: section.priority)
    ]


def dashboard_sections(request, *, member=None):
    state = _active_state(request)
    if state is not None:
        return _dashboard_sections(request, member=member)
    with read_projection(request):
        return _dashboard_sections(request, member=member)


def colony_information_section(request):
    year = colonies.own_task_summary(request)["unconfirmed_year"]
    if year is None:
        return None
    target = reverse("accounts:colonies") + f"?jahr={year}"
    return DashboardSection("Völkermeldungen", (
        DashboardItem(
            title=f"Völkermeldung {year} möglich", url=target,
            description="Die Meldepflicht ist noch nicht bestätigt. Du kannst deine Völkerzahl bereits melden.",
            status="Meldepflicht ungeklärt",
        ),
    ), "", priority=5)


def profile_feedback_section(request):
    member = profile.render_authorized_member(request)
    if member is None:
        return None
    target = reverse("accounts:profile") + "#profile-requests"
    items = tuple(
        DashboardItem(
            title=item.get_field_display(), url=target,
            published_at=timezone.localtime(item.decided_at).date(),
            status=item.get_outcome_display(),
        )
        for item in profile_requests.recent_decisions(member, request.user)
    )
    if not items:
        return None
    return DashboardSection("Rückmeldungen zu deinen Änderungswünschen", items, "",
                            target, "Meine Änderungswünsche", priority=10)


def annual_feedback_section(request):
    member = profile.render_authorized_member(request)
    if member is None:
        return None
    target = reverse("accounts:colonies")
    items = tuple(
        DashboardItem(
            title=f"Jahresmeldung {item.assessment.campaign_id}",
            url=target + f"?jahr={item.assessment.campaign_id}#annual-change-history",
            status=fee_changes.status_label(item),
            published_at=timezone.localtime(item.feedback_at).date(),
            description=("Die korrigierte Jahresabrechnung steht unter Meine Beiträge bereit."
                         if item.billed_at else "Die Entscheidung ist in deinen Jahresmeldungen dokumentiert."),
        )
        for item in fee_changes.feedback(member)
    )
    if not items:
        return None
    return DashboardSection("Rückmeldungen zu deinen Jahresmeldungen", items, "",
                            target, "Meine Jahresmeldungen", priority=6)


def news_section(request, *, internal):
    if internal and not news.has_reader_access(request):
        return None
    detail_route = "website:news_internal_detail" if internal else "website:news_detail"
    list_route = "website:news_internal" if internal else "website:news_list"
    entries = news.visible(request, internal=internal, limit=5, summary=True)
    items = tuple(
        DashboardItem(
            title=entry["page"]["title"],
            url=reverse(detail_route, kwargs={"key": entry["key"]}),
            description=entry["page"]["description"],
            detail=cms.AUDIENCES[entry["page"]["audience"]] if internal else "",
            published_at=entry["published_at"],
        )
        for entry in entries
    )
    if internal:
        return DashboardSection("Interne Nachrichten", items, "Keine freigegebenen internen Nachrichten vorhanden.",
                                reverse(list_route), "Alle internen Nachrichten")
    return DashboardSection("Öffentliche Nachrichten", items, "Keine veröffentlichten Nachrichten vorhanden.",
                            reverse(list_route), "Alle öffentlichen Nachrichten")


register_navigation(NavigationAdapter(
    "internal", "member", "website:news_internal", "Nachrichten",
    news.has_reader_access, route_matches("website", prefix="news_internal"),
    icon="news",
))
register_navigation(NavigationAdapter(
    "protected-docs", "member", "protected_docs:own", "Meine Dokumente",
    protected_documents.can_read_own, route_matches("protected_docs", "own"), icon="lock",
))
register_navigation(NavigationAdapter(
    "protected-docs-shared", "member", "protected_docs:shared", "Vereinsdokumente",
    protected_documents.can_read_shared, route_matches("protected_docs", "shared"), icon="file",
))
register_navigation(NavigationAdapter(
    "protected-docs-admin", "club", "protected_docs:admin_index", "Dokumente verwalten",
    protected_documents.can_admin, route_matches("protected_docs", "admin_index", "create", "create_personal", "detail", "preview"),
    icon="file",
))
register_navigation(NavigationAdapter(
    "fees-own", "member", "accounts:fees_own", "Meine Beiträge",
    colonies.can_read_own, route_matches("accounts", "fees_own", "fees_own_detail", "fees_own_pdf"), icon="tag",
))
register_navigation(NavigationAdapter(
    "colony-own", "member", "accounts:colonies", "Meine Jahresmeldungen",
    colonies.can_read_own, route_matches("accounts", "colonies"), icon="calendar",
))
register_navigation(NavigationAdapter(
    "member-directory", "member", "accounts:member_directory", "Mitgliederübersicht",
    member_directory.can_view, route_matches("accounts", "member_directory"), icon="member",
))
register_navigation(NavigationAdapter(
    "events-calendar", "member", "events:calendar", "Termine",
    event_access.can_calendar, route_matches("events", "calendar", "create", "create_series", "detail",
                                            "series_detail", "feed_settings"), icon="calendar",
))
register_navigation(NavigationAdapter(
    "pages", "website", "website:cms", "Seiteninhalte",
    can_manage_pages, lambda match: content_route(match, "pages"),
    icon="pages",
))
register_navigation(NavigationAdapter(
    "news", "website", "website:news_admin", "Nachrichten verwalten",
    can_manage_news, lambda match: content_route(match, "news"),
    icon="news",
))
register_navigation(NavigationAdapter(
    "contact-settings", "website", "website:contact_settings", "Kontakteinstellungen",
    contact_settings.can_manage, route_matches("website", "contact_settings"), icon="website",
))
register_navigation(NavigationAdapter(
    "member-admin", "club", "member_admin:index", "Mitglieder",
    member_admin.can_list, route_matches("member_admin", "index", "detail", "invite", "invite_selected", "lifecycle", "rights", "account_access", "export", "profile_requests", "profile_request_decide", "first_entry", "person_classification"), icon="member",
))
register_navigation(NavigationAdapter(
    "colony-admin", "club", "member_admin:colony_index", "Jahresmeldungen",
    member_admin.can_list, route_matches("member_admin", "colony_index", "colony_member", "colony_year_edit", "colony_batch", "colony_batch_year"), icon="calendar",
))
register_navigation(NavigationAdapter(
    "member-applications", "club", "member_application_admin:index", "Mitgliedsanträge",
    applications.can_review, route_matches("member_application_admin", "index", "decide", "resend"), icon="member",
))
register_navigation(NavigationAdapter(
    "member-import", "club", "member_import:index", "Mitglieder importieren",
    import_service.can_import, route_matches("member_import", "index", "template"), icon="file",
))
register_navigation(NavigationAdapter(
    "fees", "club", "fees:index", "Beitragsverwaltung",
    fee_access.can_list, route_matches("fees", prefix=""), icon="tag",
))
register_navigation(NavigationAdapter(
    "finances", "club", "payments:index", "Finanzen",
    payment_access.can_list,
    lambda match: (route_matches("payments", prefix="")(match)
                   or route_matches("cashbook", prefix="")(match)),
    icon="tag",
))
register_navigation(NavigationAdapter(
    "annual-cycle", "club", "annualcycle:index", "Jahresablauf",
    annualcycle_projections.navigation_allowed,
    route_matches("annualcycle", prefix=""),
    icon="calendar",
))
register_navigation(NavigationAdapter(
    "event-delivery", "club", "events:manual_notices", "Terminbenachrichtigungen",
    event_delivery.can_list, route_matches("events", "manual_notices"), icon="calendar",
))
register_navigation(NavigationAdapter(
    "circulars", "club", "circulars_admin:index", "Rundschreiben",
    circulars_access.can_read, route_matches("circulars_admin", prefix=""), icon="mail",
))
register_navigation(NavigationAdapter(
    "membership-types", "club", "members:types", "Mitgliedschaftstypen",
    type_admin.can_list, route_matches("members", prefix="type"), icon="member",
))
register_navigation(NavigationAdapter(
    "identity", "administration", "website:identity", "Vereinsidentität",
    cms.can_manage_identity, route_matches("website", "identity"),
    icon="website",
))
register_navigation(NavigationAdapter(
    "theme", "administration", "website:cms_edit", "Erscheinungsbild",
    can_manage_theme, lambda match: content_route(match, "theme"), (("key", "theme"),),
    icon="palette",
))
register_navigation(NavigationAdapter(
    "roles", "administration", "accounts:role_admin", "Rollen und Rechte",
    can_manage_roles, route_matches("accounts", prefix="role_"),
    icon="shield",
))
register_navigation(NavigationAdapter(
    "profile", "account", "accounts:profile", "Persönliche Daten",
    authenticated, route_matches("accounts", "profile", "profile_contact", "profile_change_request", "profile_request_withdraw", "public_profile", "public_profile_withdraw", "public_profile_image"),
    icon="user",
))
register_navigation(NavigationAdapter(
    "security", "account", "accounts:security", "Passwort und Sicherheit",
    authenticated, route_matches("accounts", "security", prefix="mfa_"),
    icon="lock",
))
register_navigation(NavigationAdapter(
    "notifications", "account", "accounts:notifications", "Benachrichtigungen",
    authenticated, route_matches("accounts", "notifications", "notification_center"),
    icon="mail",
))
register_navigation(NavigationAdapter(
    "equipment", "member", "equipment:catalog", "Geräte",
    can_view_equipment, route_matches("equipment", prefix=""),
    icon="wrench",
))
register_navigation(NavigationAdapter(
    "equipment-admin", "club", "equipment_admin:index", "Geräteverwaltung",
    can_manage_equipment, route_matches("equipment_admin", prefix=""),
    icon="wrench",
))
register_navigation(NavigationAdapter(
    "orders", "member", "orders:index", "Sammelbestellungen",
    order_access.can_view_member_area, route_matches("orders", prefix=""),
    icon="tag",
))
register_navigation(NavigationAdapter(
    "orders-admin", "club", "orders_admin:index", "Bestellverwaltung",
    order_access.can_manage_any, route_matches("orders_admin", prefix=""),
    icon="tag",
))
register_navigation(NavigationAdapter(
    "fulfillment-admin", "club", "fulfillment_admin:index", "Bestellabwicklung",
    order_access.can_manage_any, route_matches("fulfillment_admin", prefix=""),
    icon="tag",
))
register_task("equipment-requests", TaskSource(
    "equipment-admin", "Offene Geräteanfragen", "equipment_admin:reservation_list",
    pending_equipment_request_count, "Reservierungsanfragen prüfen und entscheiden.", "?status=requested",
))
register_task("equipment-extensions", TaskSource(
    "equipment-admin", "Offene Verlängerungen", "equipment_admin:reservation_list",
    pending_equipment_extension_count, "Verlängerungsanfragen prüfen und entscheiden.", "?erweiterungen=1",
))
register_task("equipment-notices", TaskSource(
    "equipment-admin", "Offene Gerätemitteilungen", "equipment_admin:notice_list",
    pending_equipment_notice_count, "Manuelle Mitteilungen und Stornierungen dokumentieren.",
))
register_task("equipment-inventory", TaskSource(
    "equipment-admin", "Bestandsänderungen mitteilen", "equipment_admin:inventory_communications",
    pending_inventory_count, "Offline-Mitteilung zum Gerätebestand prüfen und dokumentieren.",
))
register_task("equipment-loan_overdue", TaskSource(
    "equipment-admin", "Überfällige Ausleihen", "equipment_admin:loan_list",
    pending_equipment_loan_overdue_count, "Überfällige Ausleihen zurücknehmen oder Erinnerung dokumentieren.",
    "?status=overdue",
))
register_task("equipment-loan_extensions", TaskSource(
    "equipment-admin", "Offene Leihverlängerungen", "equipment_admin:loan_list",
    pending_equipment_loan_extension_count, "Leihverlängerungen prüfen und entscheiden.",
    "?verlaengerungen=1",
))
register_task("equipment-loan_notices", TaskSource(
    "equipment-admin", "Offene Leihmitteilungen", "equipment_admin:notice_list",
    pending_equipment_loan_notice_count, "Manuelle Mitteilungen zu Ausleihen dokumentieren.",
    "?art=leihe",
))
register_task("equipment-member_transfers", TaskSource(
    "equipment", "Offene Geräteübernahmen", "equipment:my_transfers",
    pending_equipment_member_transfer_count,
    "Übernahme einer Weiterverleihung bestätigen oder ablehnen.",
))
register_task("equipment-loan_transfers", TaskSource(
    "equipment-admin", "Offene Weiterverleihungs-Entlastungen", "equipment_admin:loan_list",
    pending_equipment_loan_transfer_count,
    "Bestätigte Übernahmen prüfen und Entlastung entscheiden.",
    "?weiterverleihungen=1",
))
register_task("orders-member", TaskSource(
    "orders", "Bestellreservierungen bestätigen", "orders:my_orders",
    pending_order_member_count,
    "Endpreise prüfen und Altbestellungen ausdrücklich bestätigen.",
    "?status=reserved",
))
register_task("orders-admin", TaskSource(
    "orders-admin", "Bestellkampagnen mit Handlungsbedarf", "orders_admin:campaign_list",
    pending_order_admin_count,
    "Bestellschluss setzen oder Endpreise feststellen.",
    "?action=1",
))
register_task("fulfillment-notices", TaskSource(
    "fulfillment-admin", "Offene Abholmitteilungen", "fulfillment_admin:notice_list",
    pending_fulfillment_notice_count,
    "Manuelle Abholmitteilungen dokumentieren.",
))
register_task("fees-own", TaskSource(
    "fees-own", "Offene Jahresbeiträge", "accounts:fees_own",
    fee_account.pending_count, "Offene Beiträge und Zahlungsinformationen prüfen.",
))
register_task("colony-own", TaskSource(
    "colony-own", "Völkermeldung", "accounts:colonies",
    colonies.pending_own_count, "Offene Jahresmeldungen abgeben – auch nach Ablauf der Meldefrist.",
))
register_task("colony-admin", TaskSource(
    "colony-admin", "Überfällige Völkermeldungen", "member_admin:colony_index",
    pending_colony_admin_count, "Offene Pflichtmeldungen nachhalten oder nacherfassen.", "?status=ueberfaellig",
))
register_task("annual-assessments", TaskSource(
    "colony-admin", "Jahresabrechnungen und Nachmeldungen", "member_admin:colony_batch",
    pending_annual_count, "Offene abrechnungsbereite Meldungen und Nachmeldungen des jüngsten fälligen Meldejahres prüfen.",
))
register_task("annual-changes", TaskSource(
    "colony-admin", "Änderungsanträge zu Jahresmeldungen", "member_admin:colony_batch",
    pending_annual_change_count, "Nachträgliche Völker- und Versicherungsänderungen prüfen.", "?aenderungsantraege=1",
))
register_task("annual-delivery", TaskSource(
    "colony-admin", "Offene Zustellungen zu Jahresmeldungen", "member_admin:colony_batch",
    pending_annual_delivery_count, "Nicht eingeplante oder fehlgeschlagene Versandvorgänge prüfen.", "?zustellung=1",
))
register_task("fee-reminders", TaskSource(
    "finances", "Offene Zahlungserinnerungen", "payments:fee_reminders",
    pending_fee_reminder_count, "Offene Beitragsforderungen vor oder nach Fälligkeit nachhalten.",
))
register_task("annual-cycle", TaskSource(
    "annual-cycle", "Jahresablauf-Fristen", "annualcycle:index",
    annualcycle_projections.task_count,
    "Fällige Jahresprozesse im verantwortlichen Scope prüfen; bestehende Aufgaben bleiben getrennt.",
    query_for=annualcycle_projections.task_query,
))
register_task("event-delivery", TaskSource(
    "event-delivery", "Offene Terminbenachrichtigungen", "events:manual_notices",
    pending_event_delivery_count, "Persönliche Zustellung oder Brief dokumentieren.",
))
register_task("profile-requests", TaskSource(
    "member-admin", "Änderungswünsche", "member_admin:profile_requests",
    pending_profile_count, "Geschützte Stammdaten prüfen und entscheiden.",
))
register_task("membership-applications", TaskSource(
    "member-applications", "Mitgliedsanträge", "member_application_admin:index",
    pending_application_count, "Bestätigte Mitgliedsanträge entscheiden.", "?status=offen",
))
register_dashboard("tasks", task_section)
register_dashboard("colony-information", colony_information_section)
register_dashboard("internal-news", lambda request: news_section(request, internal=True))
register_dashboard("public-news", lambda request: news_section(request, internal=False))
register_dashboard("board-finances", board_finance_section)
register_dashboard("board-fees", board_fee_section)
register_dashboard("board-equipment", board_equipment_section)
register_dashboard("board-orders", board_order_section)
register_dashboard("board-events", board_event_section)
