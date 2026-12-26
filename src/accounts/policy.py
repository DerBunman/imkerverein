"""Read-only authorization policy; never derive trust from request fields."""
from dataclasses import dataclass, replace

from django.db.models import BooleanField, Q, Value
from django.utils import timezone

from members.selectors import bound_account_allows, bound_account_state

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


def privileged_global_codes(user, permissions):
    """One-statement global-scope projection for explicit privileged codes.

    Caller is responsible for running this inside the relevant serialization/
    authorization transaction and for separately verifying account/MFA facts.
    """
    codes = frozenset(code for code in permissions
                      if (rule := CATALOG.get(code)) is not None and rule.privileged)
    if not codes or not isinstance(user, User) or user.pk is None or not user.is_authenticated:
        return frozenset()
    eligible = _active_grants(timezone.now()) & Q(scope_resource="", scope_id="")
    roles = RoleAssignment.objects.filter(
        eligible, user_id=user.pk, automatic_member_role=False, role__is_active=True,
        role__permissions__permission__in=codes,
    ).values_list("role__permissions__permission", flat=True)
    direct = DirectPermissionGrant.objects.filter(
        eligible, user_id=user.pk, permission__in=codes,
    ).values_list("permission", flat=True)
    return frozenset(roles.union(direct)) & codes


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
    if not verified and mfa.requires_mfa(user):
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
    if not verified and (rule.privileged or mfa.requires_mfa(user)):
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
    rules = _object_scope_rules(denied, context.resource)
    if not rules:
        return denied
    user = mfa.current_account(request)
    if user is None or context.user_id != user.pk:
        return denied
    return _project_object_scopes(request, user, denied, rules, context.resource)


def local_object_scopes_batch_request(request, permissions, *, resource, require_mfa=False):
    """Fresh local-only GET/HEAD scope projection; no caller-provided identity.

    Combine the synthetic-account adapter and policy checks without loading the
    same principal twice. The caller still owns object selection. Never use
    this API as a write guard or a substitute for direct object authorization.
    """
    denied = {code: frozenset() for code in permissions}
    rules = _object_scope_rules(denied, resource)
    if not rules or request.method not in {"GET", "HEAD"}:
        return denied
    # Without a session marker no privileged read projection can succeed.
    # A present marker still requires the complete fresh account/MFA checks.
    if (require_mfa or all(rule.privileged for rule in rules.values())) and not mfa.verification_marker(request):
        return denied
    # A password-only session is eligible for newly non-privileged read codes.
    # Skip account/membership/MFA loading when no matching grant exists at all;
    # a present grant still takes the complete fresh policy path below.
    if not require_mfa and not mfa.verification_marker(request) and not _has_active_object_grant(
        request, tuple(rules), resource,
    ):
        return denied
    user = _local_read_account(request)
    if user is None:
        return denied
    return _project_object_scopes(request, user, denied, rules, resource, require_mfa=require_mfa)


def _has_active_object_grant(request, codes, resource):
    user = getattr(request, "user", None)
    if user is None or not getattr(user, "is_authenticated", False) or not getattr(user, "pk", None):
        return False
    eligible = _active_object_grants(resource, timezone.now())
    return (
        RoleAssignment.objects.filter(
            eligible, user_id=user.pk, role__is_active=True,
            role__permissions__permission__in=codes,
        ).exists()
        or DirectPermissionGrant.objects.filter(
            eligible, user_id=user.pk, permission__in=codes,
        ).exists()
    )


def _local_read_account(request):
    from . import role_admin

    if request.method not in {"GET", "HEAD"} or not role_admin.operations_enabled():
        return None
    user = mfa.current_account(request)
    return user if user is not None and role_admin.eligible_account(user) else None


def _object_scope_rules(permissions, resource):
    return {code: rule for code in permissions
            if (rule := CATALOG.get(code)) is not None and rule.object_required
            and not rule.owner_only and rule.resource == resource}


def _project_object_scopes(request, user, denied, rules, resource, *, require_mfa=False):
    if not bound_account_allows(user, timezone.localdate()):
        return denied
    verified = mfa.verified_for(request, user)
    if not verified and (require_mfa or mfa.requires_mfa(user)):
        return denied
    now = timezone.now()
    # Privileged codes can never come from the automatic member base role.
    privileged = tuple(code for code, rule in rules.items() if rule.privileged and verified)
    ordinary = tuple(code for code, rule in rules.items() if not rule.privileged)
    if privileged or ordinary:
        denied.update(_object_scopes(user, privileged, ordinary, resource, now))
    return denied


def _active_grants(now):
    return Q(valid_from__lte=now, revoked_at__isnull=True) & (
        Q(valid_until__isnull=True) | Q(valid_until__gt=now)
    )


def local_owner_profile_permissions(request, permissions):
    """Fresh, batched GET/HEAD projection of the current member's own profile.

    Only owner-only, nonprivileged profile codes are accepted. Endpoint reads
    and mutations continue to use allows_request independently.
    """
    from members.models import Member
    from members.selectors import active_member

    codes = {code for code in permissions if (
        (rule := CATALOG.get(code)) is not None and rule.resource == "profile"
        and rule.object_required and rule.owner_only and not rule.privileged
    )}
    user = _local_read_account(request)
    if user is None or not codes:
        return None, frozenset()
    member = Member.objects.filter(user_id=user.pk).first()
    if not active_member(member, timezone.localdate()):
        return None, frozenset()
    if not mfa.verified_for(request, user) and mfa.requires_mfa(user):
        return None, frozenset()
    eligible = _active_grants(timezone.now()) & (
        Q(scope_resource="", scope_id="") | Q(scope_resource="profile", scope_id=str(member.pk))
    )
    roles = RoleAssignment.objects.filter(
        eligible, user_id=user.pk, role__is_active=True,
        role__permissions__permission__in=codes,
    )
    granted = set(DirectPermissionGrant.objects.filter(
        eligible, user_id=user.pk, permission__in=codes,
    ).values_list("permission", flat=True))
    automatic = set()
    for code, is_automatic in roles.values_list("role__permissions__permission", "automatic_member_role"):
        if is_automatic:
            automatic.add(code)
        else:
            granted.add(code)
    # Avoid loading automatic-role configuration/evidence when manual and
    # direct grants already suffice, or no automatic assignment exists.
    remaining = automatic - granted
    if remaining:
        scope = member_base_role.grant_scope(user, next(iter(remaining)))
        granted.update(roles.filter(scope, role__permissions__permission__in=remaining).values_list(
            "role__permissions__permission", flat=True,
        ))
    return member, frozenset(granted & codes)


def local_collection_navigation_permissions(request, permissions, *, global_object_permissions=()):
    """GET/HEAD menu projection of privileged global grants for explicit collections.

    Not an endpoint authorization API. Never reuse this result for writes.
    """
    codes = {code for code in permissions
             if (rule := CATALOG.get(code)) is not None and rule.privileged and not rule.object_required}
    codes.update(code for code in global_object_permissions if (rule := CATALOG.get(code)) is not None
                 and rule.privileged and rule.object_required and not rule.owner_only)
    if not codes or request.method not in {"GET", "HEAD"} or not mfa.verification_marker(request):
        return frozenset()
    user = _local_read_account(request)
    if (user is None or not bound_account_allows(user, timezone.localdate())
            or not mfa.verified_for(request, user)):
        return frozenset()
    eligible = _active_grants(timezone.now()) & Q(scope_resource="", scope_id="")
    roles = RoleAssignment.objects.filter(
        eligible, user_id=user.pk, automatic_member_role=False, role__is_active=True,
        role__permissions__permission__in=codes,
    ).values_list("role__permissions__permission", flat=True)
    direct = DirectPermissionGrant.objects.filter(
        eligible, user_id=user.pk, permission__in=codes,
    ).values_list("permission", flat=True)
    return frozenset((set(roles) | set(direct)) & codes)


def local_portal_navigation_projection(
    request, permissions, *, global_object_permissions=(), any_scope_object_permissions=(),
):
    """Fresh GET/HEAD portal projection: menu grants and active bound member.

    Returns ``(granted_codes, active_bound_member)``. The returned codes combine
    privileged global/collection grants with the existence of any active scoped
    or global grant for ``any_scope_object_permissions``. This is a menu display
    projection only, never an endpoint or write authorization guard.
    """
    codes = {code for code in permissions
             if (rule := CATALOG.get(code)) is not None and rule.privileged and not rule.object_required}
    codes.update(code for code in global_object_permissions if (
        (rule := CATALOG.get(code)) is not None and rule.privileged
        and rule.object_required and not rule.owner_only
    ))
    any_scope = {code for code in any_scope_object_permissions if (
        (rule := CATALOG.get(code)) is not None and rule.privileged
        and rule.object_required and not rule.owner_only
    )}
    if request.method not in {"GET", "HEAD"} or not (codes or any_scope):
        return frozenset(), False
    user = _local_read_account(request)
    if user is None:
        return frozenset(), False
    allowed, member_active = bound_account_state(user, timezone.localdate())
    if not allowed:
        return frozenset(), False
    verified = False
    if mfa.verification_marker(request) is not None:
        verified = mfa.verified_for(request, user)
    member_visible = member_active and (verified or not mfa.requires_mfa(user))
    if not verified:
        return frozenset(), member_visible
    resource_by_code = {code: CATALOG[code].resource for code in any_scope}
    eligible_scope = Q(scope_resource="", scope_id="")
    if resource_by_code:
        eligible_scope |= Q(scope_resource__in=set(resource_by_code.values()))
    eligible = _active_grants(timezone.now()) & eligible_scope
    all_codes = codes | any_scope
    role_rows = RoleAssignment.objects.filter(
        eligible, user_id=user.pk, automatic_member_role=False, role__is_active=True,
        role__permissions__permission__in=all_codes,
    ).values_list("role__permissions__permission", "scope_resource", "scope_id")
    direct_rows = DirectPermissionGrant.objects.filter(
        eligible, user_id=user.pk, permission__in=all_codes,
    ).values_list("permission", "scope_resource", "scope_id")
    granted = set()
    for permission, scope_resource, scope_id in (*role_rows, *direct_rows):
        if (
            (permission in codes and scope_resource == "" and scope_id == "")
            or (permission in any_scope and (
                (scope_resource == "" and scope_id == "")
                or (scope_resource == resource_by_code[permission] and bool(scope_id))
            ))
        ):
            granted.add(permission)
    return frozenset(granted), member_visible


def _active_object_grants(resource, now):
    return _active_grants(now) & (Q(scope_resource="", scope_id="") | Q(scope_resource=resource))


def _object_scopes(user, privileged_codes, ordinary_codes, resource, now):
    """Two grant queries for mixed privileged/ordinary object scopes.

    Manual roles and direct grants apply to both groups. Automatic member base
    role grants remain limited to explicitly safe, non-privileged codes.
    """
    codes = (*privileged_codes, *ordinary_codes)
    if not codes:
        return {}
    eligible = _active_object_grants(resource, now)
    roles = RoleAssignment.objects.filter(
        eligible, user_id=user.pk, role__is_active=True,
        role__permissions__permission__in=codes,
    ).values_list(
        "role__permissions__permission", "scope_resource", "scope_id", "automatic_member_role",
    )
    direct = DirectPermissionGrant.objects.filter(
        eligible, user_id=user.pk, permission__in=codes,
    ).annotate(
        automatic=Value(False, output_field=BooleanField()),
    ).values_list("permission", "scope_resource", "scope_id", "automatic")
    grants = {code: set() for code in codes}
    ordinary_set = set(ordinary_codes)
    automatic = set()
    # One UNION ALL query keeps mixed role/direct projections to one statement.
    for code, scope_resource, key, auto in roles.union(direct, all=True).iterator():
        if code not in grants:
            continue
        if auto:
            if code in ordinary_set and code in member_base_role.SAFE_CODES:
                automatic.add(code)
        else:
            grants[code].add((scope_resource, key))
    # No automatic grant can contribute when the same code already has global
    # access. Otherwise verify the configured base role and current member once.
    remaining = tuple(code for code in automatic if ("", "") not in grants[code])
    if remaining:
        scope = member_base_role.grant_scope(user, remaining[0])
        verified_roles = RoleAssignment.objects.filter(
            eligible & scope, user_id=user.pk, role__is_active=True,
            automatic_member_role=True, role__permissions__permission__in=remaining,
        )
        for code, scope_resource, key in verified_roles.values_list(
            "role__permissions__permission", "scope_resource", "scope_id",
        ).iterator():
            grants[code].add((scope_resource, key))
    return {code: _scope_result(values, resource) for code, values in grants.items()}


def _scope_result(grants, resource):
    if ("", "") in grants:
        return None
    return frozenset(key for scope_resource, key in grants if scope_resource == resource and key)


def _granted_object_scopes(user, permission, rule, now):
    eligible = _active_object_grants(rule.resource, now)
    roles = RoleAssignment.objects.filter(
        eligible & member_base_role.grant_scope(user, permission), user_id=user.pk, role__is_active=True,
        role__permissions__permission=permission,
    ).values_list("scope_resource", "scope_id")
    direct = DirectPermissionGrant.objects.filter(
        eligible, user_id=user.pk, permission=permission,
    ).values_list("scope_resource", "scope_id")
    return _scope_result(set(roles) | set(direct), rule.resource)


def has_notification_grant(user, permission, *, resource, object_id):
    """Fresh entitlement check for generic notifications, never HTTP authorization.

    A notification has no session and cannot prove recent MFA. Privileged
    entitlements additionally require an enrolled factor; every protected
    destination still independently requires the normal session/MFA policy.
    """
    rule = CATALOG.get(permission)
    if (rule is None or rule.resource != resource or not rule.object_required or rule.owner_only
            or not isinstance(user, User) or not user.pk or not isinstance(object_id, str)
            or not object_id or not User.objects.filter(pk=user.pk, is_active=True).exists()
            or not bound_account_allows(user, timezone.localdate())
            or (rule.privileged and not mfa.has_device(user))):
        return False
    scopes = _granted_object_scopes(user, permission, rule, timezone.now())
    return scopes is None or object_id in scopes


def calendar_feed_scopes(user):
    """Fresh grants for the owner-approved read-only feed, not session authorization."""
    from .permissions import PermissionCode

    codes = (PermissionCode.EVENTS_READ_MEMBER, PermissionCode.EVENTS_READ_BOARD)
    denied = {code: frozenset() for code in codes}
    if (not isinstance(user, User) or not user.pk
            or not User.objects.filter(pk=user.pk, is_active=True).exists()
            or not bound_account_allows(user, timezone.localdate()) or not mfa.has_device(user)):
        return denied
    now = timezone.now()
    return {code: _granted_object_scopes(user, code, CATALOG[code], now) for code in codes}
