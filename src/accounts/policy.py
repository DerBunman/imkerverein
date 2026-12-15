"""Read-only authorization policy; never derive trust from request fields."""
from dataclasses import dataclass, replace

from django.db.models import Q
from django.utils import timezone

from members.selectors import bound_account_allows

from . import member_base_role, mfa
from .models import DirectPermissionGrant, RoleAssignment, User
from .permissions import CATALOG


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


def allows(user, permission: str, *, context: AccessContext | None = None) -> bool:
    """Check a catalog code, current account/grants, time, scope and trusted facts.

    This is not Django's has_perm. No framework superuser/staff/group shortcut.
    The future calling service must construct the context after independent
    membership, session/MFA and object authorization checks.
    """
    rule = CATALOG.get(permission)
    if (
        rule is None
        or not isinstance(context, AccessContext)
        or not isinstance(user, User)
        or user.pk is None
        or not user.is_authenticated
        or context.user_id != user.pk
        or context.active_membership is not True
        or (rule.privileged and context.mfa_verified is not True)
        or not User.objects.filter(pk=user.pk, is_active=True).exists()
    ):
        return False

    if rule.object_required:
        if (
            context.resource != rule.resource
            or not isinstance(context.object_id, str)
            or not context.object_id
            or context.object_allowed is not True
            or (rule.owner_only and context.is_owner is not True)
        ):
            return False
    elif context.resource or context.object_id:
        # Collection-level permissions are not reusable for object actions.
        return False

    now = timezone.now()
    active = (
        Q(valid_from__lte=now, revoked_at__isnull=True)
        & (Q(valid_until__isnull=True) | Q(valid_until__gt=now))
    )
    scope = Q(scope_resource="", scope_id="")
    if rule.object_required:
        scope |= Q(scope_resource=context.resource, scope_id=context.object_id)

    return (
        RoleAssignment.objects.filter(
            active & scope & member_base_role.grant_scope(user, permission),
            user_id=user.pk,
            role__is_active=True,
            role__permissions__permission=permission,
        ).exists()
        or DirectPermissionGrant.objects.filter(
            active & scope, user_id=user.pk, permission=permission
        ).exists()
    )


def allows_request(request, permission: str, *, context: AccessContext | None = None) -> bool:
    """Mandatory HTTP policy entry point. Derive MFA from the current session.

    Membership and object facts still require trusted server-side adapters.
    Never accept context from request.POST/JSON; low-level allows() is not an
    endpoint authorization API.
    """
    if not isinstance(context, AccessContext):
        return False
    user = mfa.current_account(request)
    if user is None or not bound_account_allows(user, timezone.localdate()):
        return False
    verified = mfa.verified_for(request, user)
    if mfa.requires_mfa(user) and not verified:
        return False
    return allows(user, permission, context=replace(context, mfa_verified=verified))


def object_scopes_request(request, permission, *, context):
    """Read-only set of allowed object IDs, or None for a global grant.

    Only for listing non-owner-specific resources with trusted membership facts.
    Mutations and direct object reads still use allows_request.
    """
    rule = CATALOG.get(permission)
    user = mfa.current_account(request)
    if (
        rule is None or not rule.object_required or rule.owner_only
        or not isinstance(context, AccessContext) or user is None
        or context.user_id != user.pk or context.active_membership is not True
        or context.object_allowed is not True or context.resource != rule.resource
    ):
        return frozenset()
    if not bound_account_allows(user, timezone.localdate()):
        return frozenset()
    verified = mfa.verified_for(request, user)
    if (rule.privileged or mfa.requires_mfa(user)) and not verified:
        return frozenset()
    return _granted_object_scopes(user, permission, rule, timezone.now())


def object_scopes_batch_request(request, permissions, *, context):
    """Fresh, explicit read projection for several codes of one resource.

    Share principal/session/MFA/membership checks only within this call.
    No request cache; direct reads and mutations still recheck independently.
    """
    denied = {code: frozenset() for code in permissions}
    if request.method not in {"GET", "HEAD"}:
        return {code: object_scopes_request(request, code, context=context) for code in denied}
    if (not isinstance(context, AccessContext) or context.active_membership is not True
            or context.object_allowed is not True):
        return denied
    rules = {code: rule for code in denied
             if (rule := CATALOG.get(code)) is not None and rule.object_required
             and not rule.owner_only and rule.resource == context.resource}
    if not rules:
        return denied
    user = mfa.current_account(request)
    if user is None or context.user_id != user.pk or not bound_account_allows(user, timezone.localdate()):
        return denied
    verified = mfa.verified_for(request, user)
    if not verified and mfa.requires_mfa(user):
        return denied
    now = timezone.now()
    for code, rule in rules.items():
        if verified or not rule.privileged:
            denied[code] = _granted_object_scopes(user, code, rule, now)
    return denied


def _granted_object_scopes(user, permission, rule, now):
    active = Q(valid_from__lte=now, revoked_at__isnull=True) & (
        Q(valid_until__isnull=True) | Q(valid_until__gt=now)
    )
    scope = Q(scope_resource="", scope_id="") | Q(scope_resource=rule.resource)
    roles = RoleAssignment.objects.filter(
        active & scope & member_base_role.grant_scope(user, permission), user_id=user.pk, role__is_active=True,
        role__permissions__permission=permission,
    ).values_list("scope_resource", "scope_id")
    direct = DirectPermissionGrant.objects.filter(
        active & scope, user_id=user.pk, permission=permission,
    ).values_list("scope_resource", "scope_id")
    grants = set(roles) | set(direct)
    if ("", "") in grants:
        return None
    return frozenset(key for resource, key in grants if resource == rule.resource and key)
