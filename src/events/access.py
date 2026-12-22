"""Audience access is an explicit current scoped permission, never a role name."""
from django.utils import timezone

from accounts import mfa, policy, role_admin
from accounts.permissions import PermissionCode
from accounts.request_cache import read_cached
from members.models import Member
from members.selectors import active_member


def actor(request):
    if not role_admin.operations_enabled():
        return None
    user = mfa.current_account(request)
    if user is None or not role_admin.eligible_account(user):
        return None
    if mfa.requires_mfa(user) and not mfa.verified_for(request, user):
        return None
    return user


def allowed(request, user, event, code):
    return policy.allows_request(request, code, context=policy.AccessContext(
        user_id=user.pk, active_membership=True, resource="events",
        object_id=str(event.pk), object_allowed=True,
    ))


def audience_allowed(request, user, event):
    return scope_allowed(request, user, event, event.audience)


def scope_allowed(request, user, event, audience):
    if audience == "public":
        return True
    if audience == "board":
        return allowed(request, user, event, PermissionCode.EVENTS_READ_BOARD)
    if audience == "member":
        return (allowed(request, user, event, PermissionCode.EVENTS_READ_MEMBER)
                or allowed(request, user, event, PermissionCode.EVENTS_READ_BOARD))
    return False


def notification_audience_allowed(user, event):
    """Check current entitlement without claiming a session or granting access."""
    if event.audience == "public":
        return True
    board = policy.has_notification_grant(
        user, PermissionCode.EVENTS_READ_BOARD, resource="events", object_id=str(event.pk),
    )
    if event.audience == "board":
        return board
    if event.audience == "member":
        return board or policy.has_notification_grant(
            user, PermissionCode.EVENTS_READ_MEMBER, resource="events", object_id=str(event.pk),
        )
    return False


def current_member(user):
    member = Member.objects.filter(user_id=user.pk).first()
    return member if active_member(member, timezone.localdate()) else None


def can_calendar(request):
    def check():
        from members import profile

        from .manual_delivery import scopes_for_navigation

        if scopes_for_navigation(request):
            return True
        return profile.render_access(request)[0] is not None
    if request.method in {"GET", "HEAD"}:
        return read_cached(request, "events-can-calendar", check)
    return check()
