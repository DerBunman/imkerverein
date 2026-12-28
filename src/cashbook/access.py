"""Deny-by-default finance access for the cash book and finance exports.

Only global finance permissions are accepted; object-scoped grants never become
club-wide cash-book, dashboard or export access. GET/HEAD reads use the fresh
local policy projection; mutations always recheck actor, MFA, scope and lock
independently.
"""
from django.core.exceptions import PermissionDenied
from django.db import transaction

from accounts import policy, role_admin
from accounts.permissions import PermissionCode
from members import member_admin
from payments import access as payment_access

READ_CODES = payment_access.READ_CODES
MANAGE = PermissionCode.PAYMENTS_MANAGE
READ = PermissionCode.PAYMENTS_READ
EXPORT = PermissionCode.PAYMENTS_EXPORT


def global_permissions(request):
    return payment_access.global_permissions(request)


def can_read(request):
    return bool(global_permissions(request))


def can_manage(request):
    return MANAGE in global_permissions(request)


def require(request, *, manage=False):
    granted = global_permissions(request)
    if not granted or (manage and MANAGE not in granted):
        raise PermissionDenied
    return granted


def actor(request, *, lock=False):
    return member_admin.actor_for(request, lock=lock)


def require_manage(request):
    """Serialize the caller's next transaction with RoleControl and recheck fresh."""
    role_admin.lock_control()
    actor_user = actor(request, lock=True)
    if actor_user is None:
        raise PermissionDenied
    granted = require(request, manage=True)
    return actor_user, granted


def can_export(request):
    try:
        require_export_actor(request)
    except PermissionDenied:
        return False
    return True


def require_export_actor(request):
    """Export requires global finance read/manage plus the separate export grant.

    The POST authorization runs in its own ``RoleControl``-serialized
    transaction (actor, MFA and base plus export grants) and commits before
    the caller opens the export snapshot. Per the agreed "authorization before
    snapshot" contract (Option A), a revocation after this transaction commits
    applies to follow-up requests, not to the export already authorized.
    """
    required = frozenset({READ, MANAGE, EXPORT})
    if request.method in {"GET", "HEAD"}:
        if not payment_access.global_permissions(request):
            raise PermissionDenied
        actor_user = actor(request)
        if actor_user is None:
            raise PermissionDenied
        if EXPORT not in policy.local_collection_navigation_permissions(request, (EXPORT,)):
            raise PermissionDenied
        granted = policy.privileged_global_codes(actor_user, required)
        if EXPORT not in granted or not ({READ, MANAGE} & granted):
            raise PermissionDenied
        return actor_user
    with transaction.atomic():
        role_admin.lock_control()
        actor_user = actor(request, lock=True)
        if actor_user is None:
            raise PermissionDenied
        if not payment_access.global_permissions(request):
            raise PermissionDenied
        context = policy.AccessContext(user_id=actor_user.pk, active_membership=True)
        if not policy.allows_request(request, EXPORT, context=context):
            raise PermissionDenied
        granted = policy.privileged_global_codes(actor_user, required)
        if EXPORT not in granted or not ({READ, MANAGE} & granted):
            raise PermissionDenied
        return actor_user
