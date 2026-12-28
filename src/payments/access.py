"""Collection permissions; no scoped grant is elevated to a club-wide finance grant."""

from django.core.exceptions import PermissionDenied
from django.db import transaction

from accounts import mfa, policy, role_admin
from accounts.permissions import PermissionCode
from members import member_admin

from . import manual

READ = PermissionCode.PAYMENTS_READ
MANAGE = PermissionCode.PAYMENTS_MANAGE
READ_CODES = (READ, MANAGE)


def global_permissions(request):
    if request.method in {"GET", "HEAD"}:
        scopes = policy.local_object_scopes_batch_request(request, READ_CODES, resource="payments", require_mfa=True)
    else:
        actor = member_admin.actor_for(request)
        if actor is None:
            return frozenset()
        context = policy.AccessContext(user_id=actor.pk, active_membership=True,
                                       resource="payments", object_allowed=True)
        scopes = {code: policy.object_scopes_request(request, code, context=context) for code in READ_CODES}
    return frozenset(code for code in READ_CODES if scopes[code] is None)


def can_list(request):
    return bool(global_permissions(request))


def require(request, *, manage=False):
    granted = global_permissions(request)
    if not granted or (manage and MANAGE not in granted):
        raise PermissionDenied
    return granted


def locked_actor(request):
    """Serialize a finance write and recheck actor and global permission."""
    role_admin.lock_control()
    actor = member_admin.actor_for(request, lock=True)
    if actor is None:
        raise PermissionDenied
    require(request, manage=True)
    return actor


def require_fresh(request, actor):
    """Recheck authorization and the central MFA freshness after write locks are held."""
    require(request, manage=True)
    mfa.require_recent(request, actor)


@transaction.atomic
def record(request, booking):
    actor = locked_actor(request)
    if booking.member is not None:
        from . import ledger
        ledger.lock_member(booking.member.pk)
    require_fresh(request, actor)
    return manual.book(actor, booking)
