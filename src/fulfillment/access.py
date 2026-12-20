"""Explicit, deny-by-default fulfillment authorization (#64/#65).

``orders.manage`` remains the sole privileged code (global or scoped to one
campaign UUID, MFA required). Supplier orders and goods receipts need the
campaign scope; order pickup, pickup notices and member-specific projections
additionally require a fresh member object scope (``members.read`` or
``members.manage``). ``payments.*`` is never required or implied: pickup and
receipts do not touch the ledger, and payment status is display-only.
"""
from uuid import UUID

from django.core.exceptions import PermissionDenied

from members import member_admin
from orders import access as order_access

MANAGE = order_access.MANAGE


def actor(request, *, lock=False):
    return order_access.actor(request, lock=lock)


def scopes(request):
    return order_access.scopes(request)


def object_scopes_for(request, user):
    return order_access.object_scopes_for(request, user)


def scope_filter(scope, field="pk"):
    return order_access.scope_filter(scope, field=field)


def can_manage_any(request):
    return order_access.can_manage_any(request)


def can_manage_campaign(request, campaign):
    return order_access.can_manage_campaign(request, campaign)


def can_manage_campaign_for(request, user, campaign):
    return order_access.can_manage_campaign_for(request, user, campaign)


def require_any_manage(request):
    if not can_manage_any(request):
        raise PermissionDenied
    scope = scopes(request)
    if scope is not None and not scope:
        raise PermissionDenied
    return scope


def require_campaign(request, actor_user, campaign):
    if actor_user is None or campaign is None:
        raise PermissionDenied
    if not can_manage_campaign_for(request, actor_user, campaign):
        raise PermissionDenied


def can_view_member(request, member):
    return order_access.can_view_member(request, member)


def require_member_scope(request, member):
    if member is None or not can_view_member(request, member):
        raise PermissionDenied


def member_scope_projection(request):
    return member_admin.scopes_many(request, member_admin.READ, member_admin.MANAGE)


def member_scope_has_any(scopes):
    return any(value is None or bool(value) for value in scopes.values())


def visible_members(scope_projection):
    return member_admin.visible_from_scopes(
        scope_projection[member_admin.READ], scope_projection[member_admin.MANAGE],
    )


def as_uuid(value):
    try:
        return value if isinstance(value, UUID) else UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None
