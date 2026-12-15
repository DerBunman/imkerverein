"""Read-only authorization policy; never derive trust from request fields."""
from dataclasses import dataclass, replace

from django.db.models import Q
from django.utils import timezone

from members.selectors import bound_account_allows

from . import member_base_role, mfa
from .models import DirectPermissionGrant, RoleAssignment, User
from .permissions import CATALOG
from .request_cache import read_cached


@dataclass(frozen=True)
class AccessContext:
    """Trusted server-side facts for ONE principal and target.

    The membership, MFA and object adapters are future work. Missing facts deny.
    Never construct this from client-submitted booleans, user IDs or object IDs.
    """

    user_id: int
    active_membership: bool = False
    mfa_verified: bool = False
    resource: str = ""
    object_id: str = ""
    object_allowed: bool = False
    is_owner: bool = False


def valid_context(user, rule, context, *, listing=False):
    """Object and membership facts remain mandatory even with a grant snapshot."""
    if (
        rule is None or not isinstance(context, AccessContext)
        or not isinstance(user, User) or user.pk is None or not user.is_authenticated
        or context.user_id != user.pk or context.active_membership is not True
        or (rule.privileged and context.mfa_verified is not True)
    ):
        return False
    if rule.object_required:
        return (
            context.resource == rule.resource and context.object_allowed is True
            and (listing or (isinstance(context.object_id, str) and bool(context.object_id)))
            and (not rule.owner_only or (not listing and context.is_owner is True))
        )
    return not listing and not context.resource and not context.object_id


def active_grants(now):
    return Q(valid_from__lte=now, revoked_at__isnull=True) & (
        Q(valid_until__isnull=True) | Q(valid_until__gt=now)
    )


def allows(user, permission: str, *, context: AccessContext | None = None) -> bool:
    """Fresh low-level authorization; no framework staff/superuser shortcut."""
    rule = CATALOG.get(permission)
    if not valid_context(user, rule, context):
        return False
    if not User.objects.filter(pk=user.pk, is_active=True).exists():
        return False
    active = active_grants(timezone.now())
    scope = Q(scope_resource="", scope_id="")
    if rule.object_required:
        scope |= Q(scope_resource=context.resource, scope_id=context.object_id)
    return (
        RoleAssignment.objects.filter(
            active & scope & member_base_role.grant_scope(user, permission),
            user_id=user.pk, role__is_active=True, role__permissions__permission=permission,
        ).exists()
        or DirectPermissionGrant.objects.filter(
            active & scope, user_id=user.pk, permission=permission,
        ).exists()
    )


def membership_allowed(request, user, day):
    return read_cached(request, ("membership-allowed", user.pk, day),
                       lambda: bound_account_allows(user, day))


def request_context(request, context):
    if not isinstance(context, AccessContext):
        return None, None
    user = mfa.current_account(request)
    if user is None or not membership_allowed(request, user, timezone.localdate()):
        return None, None
    verified = mfa.verified_for(request, user)
    if not verified and read_cached(request, ("requires-mfa", user.pk, user.mfa_epoch),
                                    lambda: mfa.requires_mfa(user)):
        return None, None
    return user, replace(context, mfa_verified=verified)


def grant_scopes(request, user, permission, rule):
    """Global or object scopes for one permission, read-only and request-local.

    Active grant checks are shared only within GET/HEAD. Direct writes use allows().
    Owner and object facts are checked by the caller, not by this projection.
    """
    def load():
        active = active_grants(timezone.now())
        scope = Q(scope_resource="", scope_id="")
        if rule.object_required:
            scope |= Q(scope_resource=rule.resource)
        base = read_cached(request, ("automatic-role-scope", user.pk, permission in member_base_role.SAFE_CODES),
                           lambda: member_base_role.grant_scope(user, permission))
        roles = RoleAssignment.objects.filter(
            active & scope & base, user_id=user.pk, role__is_active=True,
            role__permissions__permission=permission,
        ).values_list("scope_resource", "scope_id")
        direct = DirectPermissionGrant.objects.filter(
            active & scope, user_id=user.pk, permission=permission,
        ).values_list("scope_resource", "scope_id")
        grants = set(roles) | set(direct)
        if ("", "") in grants:
            return None
        return frozenset(key for resource, key in grants if resource == rule.resource and key)

    return read_cached(request, ("grant-scopes", user.pk, permission), load)


def allows_request(request, permission: str, *, context: AccessContext | None = None) -> bool:
    """Mandatory HTTP policy entry point, with no cross-request/write cache."""
    rule = CATALOG.get(permission)
    user, context = request_context(request, context)
    if not valid_context(user, rule, context):
        return False
    if getattr(request, "method", None) not in {"GET", "HEAD"}:
        return allows(user, permission, context=context)
    scopes = grant_scopes(request, user, permission, rule)
    return scopes is None or (rule.object_required and context.object_id in scopes)


def object_scopes_request(request, permission, *, context):
    """Read-only object scopes; never a mutation authorization."""
    rule = CATALOG.get(permission)
    user, context = request_context(request, context)
    if not valid_context(user, rule, context, listing=True):
        return frozenset()
    return grant_scopes(request, user, permission, rule)
