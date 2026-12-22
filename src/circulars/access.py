"""Deny-by-default authorization for club circulars (#48).

Content editing requires a fresh global ``content.edit`` grant, confirmation
additionally requires a fresh global ``content.publish`` grant and the explicit
global privileged ``members.circulars.send`` right. All circular permissions
are MFA-bound and local-only; scoped grants never authorize circulars and no
grant is derived from role names or membership.
"""
from django.core.exceptions import PermissionDenied
from django.utils import timezone

from accounts import mfa, policy, role_admin
from accounts.permissions import CATALOG, PermissionCode
from members.selectors import bound_account_allows

EDIT = PermissionCode.CONTENT_EDIT
PUBLISH = PermissionCode.CONTENT_PUBLISH
SEND = PermissionCode.MEMBERS_CIRCULARS_SEND


def actor(request, *, lock=False):
    if not role_admin.operations_enabled():
        return None
    user = mfa.current_account(request, lock=lock)
    if (
        user is None
        or not role_admin.eligible_account(user)
        or not mfa.verified_for(request, user)
        or not bound_account_allows(user, timezone.localdate())
    ):
        return None
    return user


def _content_context(user):
    return policy.AccessContext(
        user_id=user.pk, active_membership=True, resource="content",
        object_id="circulars", object_allowed=True,
    )


def _collection_context(user):
    return policy.AccessContext(user_id=user.pk, active_membership=True)


def global_content_granted(request, user, code):
    rule = CATALOG.get(code)
    if (
        user is None or rule is None or code not in {EDIT, PUBLISH}
        or rule.resource != "content" or not rule.object_required or not rule.privileged
    ):
        return False
    context = _content_context(user)
    # Global collection-style content grants only: object-scoped content grants
    # must never open the circular module.
    if policy.object_scopes_request(request, code, context=context) is not None:
        return False
    return policy.allows_request(request, code, context=context)


def send_granted(request, user):
    rule = CATALOG.get(SEND)
    if user is None or rule is None or rule.resource != "members" or rule.object_required:
        return False
    return policy.allows_request(request, SEND, context=_collection_context(user))


def permissions_for(request, user):
    if user is None:
        return {"edit": False, "publish": False, "send_grant": False, "send": False, "read": False}
    if request.method in {"GET", "HEAD"}:
        scopes = policy.local_object_scopes_batch_request(
            request, (EDIT, PUBLISH), resource="content", require_mfa=True,
        )
        edit = scopes.get(EDIT) is None
        publish = scopes.get(PUBLISH) is None
        send_grant = SEND in policy.local_collection_navigation_permissions(request, (SEND,))
    else:
        edit = global_content_granted(request, user, EDIT)
        publish = global_content_granted(request, user, PUBLISH)
        send_grant = send_granted(request, user)
    return {
        "edit": edit,
        "publish": publish,
        "send_grant": send_grant,
        "send": publish and send_grant,
        "read": edit or publish,
    }


def permissions(request):
    return permissions_for(request, actor(request))


def can_read(request):
    return permissions(request)["read"]


def can_edit(request):
    return permissions(request)["edit"]


def can_send(request):
    return permissions(request)["send"]


def require_for(request, user, action):
    permissions_map = permissions_for(request, user)
    if user is None or not permissions_map.get(action):
        raise PermissionDenied
    return user


def require_read(request):
    user = actor(request)
    return require_for(request, user, "read")


def require_edit(request, *, lock=False):
    user = actor(request, lock=lock)
    return require_for(request, user, "edit")


def require_send(request, *, lock=False):
    user = actor(request, lock=lock)
    return require_for(request, user, "send")


def require_edit_for(request, user):
    return require_for(request, user, "edit")


def require_send_for(request, user):
    return require_for(request, user, "send")
