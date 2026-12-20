"""Fresh permissions and responsibility checks for the annual plan (#124)."""
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.utils import timezone

from accounts import policy, role_admin
from accounts.models import RoleAssignment
from accounts.permissions import CATALOG, PermissionCode
from members import member_admin
from members.selectors import bound_account_allows
from payments import access as payment_access

READ_CODES = payment_access.READ_CODES
MANAGE = PermissionCode.PAYMENTS_MANAGE
PRIVILEGED_CODES = tuple(code for code, rule in CATALOG.items() if rule.privileged)


def finance_permissions(request):
    return payment_access.global_permissions(request)


def responsible_identity(request):
    """Return (active manual role IDs, global privileged permission codes)."""
    actor = member_admin.actor_for(request)
    if (
        actor is None or not role_admin.eligible_account(actor)
        or not bound_account_allows(actor, timezone.localdate())
    ):
        return frozenset(), frozenset()
    from accounts import mfa

    if not mfa.verified_for(request, actor):
        return frozenset(), frozenset()
    now = timezone.now()
    role_ids = RoleAssignment.objects.filter(
        user_id=actor.pk, revoked_at__isnull=True, scope_resource="", scope_id="",
        automatic_member_role=False, role__is_active=True,
        valid_from__lte=now,
    ).filter(
        Q(valid_until__isnull=True) | Q(valid_until__gt=now),
    ).values_list("role_id", flat=True)
    return frozenset(role_ids), policy.privileged_global_codes(actor, PRIVILEGED_CODES)


def require_read(request):
    granted = finance_permissions(request)
    if not granted:
        raise PermissionDenied
    return granted


def require_manage(request, *, lock=False):
    if lock:
        role_admin.lock_control()
    actor = member_admin.actor_for(request, lock=lock)
    if actor is None:
        raise PermissionDenied
    granted = finance_permissions(request)
    if MANAGE not in granted:
        raise PermissionDenied
    return actor, granted
