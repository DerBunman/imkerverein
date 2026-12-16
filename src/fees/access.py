"""Explicit global fee permissions; menu projections are never write authority."""

from django.core.exceptions import PermissionDenied

from accounts import mfa, policy, role_admin
from accounts.permissions import PermissionCode

MANAGE = PermissionCode.FEES_MANAGE
APPROVE = PermissionCode.FEES_APPROVE
READ_CODES = (MANAGE, APPROVE)


def global_permissions(request, *, codes=READ_CODES):
    if request.method in {"GET", "HEAD"}:
        scopes = policy.local_object_scopes_batch_request(
            request, codes, resource="fees", require_mfa=True,
        )
        return frozenset(code for code in READ_CODES if scopes[code] is None)
    if not role_admin.local_enabled():
        return frozenset()
    actor = mfa.current_account(request)
    if actor is None or not role_admin.eligible_account(actor) or not mfa.verified_for(request, actor):
        return frozenset()
    context = policy.AccessContext(
        user_id=actor.pk, active_membership=True, resource="fees", object_allowed=True,
    )
    return frozenset(code for code in codes
                     if policy.object_scopes_request(request, code, context=context) is None)


def can_list(request):
    return bool(global_permissions(request))


def require_permissions(request, *allowed):
    granted = global_permissions(request)
    if not granted.intersection(allowed):
        raise PermissionDenied
    return granted
