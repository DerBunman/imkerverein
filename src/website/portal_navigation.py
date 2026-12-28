"""Portal navigation visibility, authorization projections and context."""
from django.core.exceptions import PermissionDenied
from django.urls import reverse

from accounts import mfa, policy, role_admin
from accounts.permissions import PermissionCode
from annualcycle import projections as annualcycle_projections
from equipment import access as equipment_access
from fees import access as fee_access
from fees import batch as fee_batch
from orders import access as order_access
from payments import access as payment_access

from . import cms
from .portal_registry import GROUPS, NAVIGATION
from .portal_state import (
    _active_state,
    member_render_scopes,
    read_projection,
    render_membership_allows,
)


def render_navigation_permissions(request):
    state = _active_state(request)
    if state is not None:
        if state.navigation is None:
            state.navigation = navigation_permissions(request)
        return state.navigation
    return navigation_permissions(request)


def can_view_equipment(request):
    """Member navigation: fresh active-bound-member/MFA check, no cached profile."""
    return equipment_access.current_member(request) is not None


def can_manage_equipment(request):
    """Fresh equipment steward check; never reuse a cached grant projection."""
    return equipment_access.can_manage_any(request)


def content_route(match, kind):
    if match.namespace != "website":
        return False
    name, key = match.url_name or "", match.kwargs.get("key")
    if (kind == "pages" and name in {"cms", "cms_page_create"}) or (
        kind == "news" and name in {"news_admin", "news_create", "news_archive", "news_discard"}
    ):
        return True
    if not name.startswith(("cms_", "media_")):
        return False
    if kind == "theme":
        return key == "theme"
    return cms.is_news(key) if kind == "news" else cms.is_page(key)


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

    from .portal_tasks import pending_tasks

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
