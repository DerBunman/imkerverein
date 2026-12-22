"""Explicit, deny-by-default collective-order authorization (#53-#57).

``orders.manage`` is global (all campaigns/catalog) or object-scoped on one
campaign UUID. Managing catalog entries and creating campaigns requires the
global grant. Member identities and offline capture/correction/cancellation
additionally require a fresh member object scope (``members.read`` or
``members.manage``) for the target member. Ordinary members use the member
service without a privileged code but must be active, bound and eligible.
"""
from uuid import UUID

from django.core.exceptions import PermissionDenied
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from accounts import mfa, policy, role_admin
from accounts.models import DirectPermissionGrant, RoleAssignment, User
from accounts.permissions import PermissionCode
from members import member_admin
from members.models import Member
from members.selectors import active_member

MANAGE = PermissionCode.ORDERS_MANAGE


def actor(request, *, lock=False):
    if not role_admin.operations_enabled():
        return None
    user = mfa.current_account(request, lock=lock)
    if user is None or not role_admin.eligible_account(user):
        return None
    if mfa.requires_mfa(user) and not mfa.verified_for(request, user):
        return None
    return user


def context(actor_user, key=""):
    return policy.AccessContext(
        user_id=actor_user.pk, active_membership=True, resource="orders",
        object_id=str(key), object_allowed=True,
    )


def object_scopes_for(request, user, code=MANAGE):
    """Fresh scopes for an already-resolved actor; ``None`` means global."""
    return policy.object_scopes_request(request, code, context=context(user))


def scopes(request):
    """Fresh orders.manage scopes; ``None`` means global, else campaign UUIDs."""
    if request.method in {"GET", "HEAD"}:
        return policy.local_object_scopes_batch_request(
            request, (MANAGE,), resource="orders", require_mfa=True,
        )[MANAGE]
    user = actor(request)
    if user is None:
        return frozenset()
    return object_scopes_for(request, user)


def covers(scope, key):
    if scope is None:
        return True
    return str(key) in scope


def scope_filter(scope, field="pk"):
    if scope is None:
        return Q()
    keys = []
    for value in scope:
        try:
            keys.append(UUID(str(value)))
        except (ValueError, TypeError, AttributeError):
            continue
    return Q(**{f"{field}__in": keys})


def can_manage_any(request):
    if not has_any_grant(request):
        return False
    scope = scopes(request)
    return scope is None or bool(scope)


def can_manage_campaign(request, campaign):
    user = actor(request)
    if user is None or campaign is None:
        return False
    return covers(object_scopes_for(request, user), campaign.pk)


def can_manage_campaign_for(request, user, campaign):
    if user is None or campaign is None:
        return False
    return covers(object_scopes_for(request, user), campaign.pk)


def is_global(request):
    user = actor(request)
    if user is None:
        return False
    return object_scopes_for(request, user) is None


def has_any_grant(request):
    """Cheap existence check used only to skip a full projection; never authorization."""
    if not request.user.is_authenticated or request.user.pk is None:
        return False
    now = timezone.now()
    active = Q(valid_from__lte=now, revoked_at__isnull=True) & (
        Q(valid_until__isnull=True) | Q(valid_until__gt=now)
    )
    scope = Q(scope_resource="", scope_id="") | Q(scope_resource="orders")
    role_grant = RoleAssignment.objects.filter(
        active & scope, user_id=OuterRef("pk"), role__is_active=True,
        role__permissions__permission=MANAGE,
    )
    direct_grant = DirectPermissionGrant.objects.filter(
        active & scope, user_id=OuterRef("pk"), permission=MANAGE,
    )
    return User.objects.filter(pk=request.user.pk).filter(
        Q(Exists(role_grant)) | Q(Exists(direct_grant)),
    ).exists()


def current_member(request):
    user = actor(request)
    if user is None:
        return None
    member = Member.objects.filter(user_id=user.pk).first()
    return member if active_member(member, timezone.localdate()) else None


def can_view_member_area(request):
    return current_member(request) is not None


def can_view_member(request, member):
    user = actor(request)
    if user is None or member is None:
        return False
    return (member_admin.allowed(request, member, member_admin.READ)
            or member_admin.allowed(request, member, member_admin.MANAGE))


def require_global_for(request, user):
    if user is None or object_scopes_for(request, user) is not None:
        raise PermissionDenied
