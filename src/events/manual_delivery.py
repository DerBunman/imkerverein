"""Request-scoped worklist of manual event notices."""
from uuid import UUID

from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from accounts import mfa, policy, role_admin
from accounts.models import DirectPermissionGrant, RoleAssignment, User
from accounts.permissions import PermissionCode
from accounts.request_cache import read_cached
from notifications.models import OutboxMessage

from .models import ManualNotice

SCOPE_CODES = (PermissionCode.EVENTS_MANAGE, PermissionCode.EVENTS_READ_MEMBER, PermissionCode.EVENTS_READ_BOARD)


def _has_any_events_grant(request):
    """Cheap single-query existence check for any active events grant.

    A definitive "no grants" result is equivalent to an empty object scope for
    every code, regardless of membership or MFA, so callers may skip the full
    membership/MFA/scope projection. Automatic member-role assignments are
    included (never filtered out) so a present automatic grant still falls
    through to the authoritative projection instead of being missed here.
    """
    if not request.user.is_authenticated or request.user.pk is None:
        return False
    now = timezone.now()
    active = Q(valid_from__lte=now, revoked_at__isnull=True) & (
        Q(valid_until__isnull=True) | Q(valid_until__gt=now)
    )
    scope = Q(scope_resource="", scope_id="") | Q(scope_resource="events")
    role_grant = RoleAssignment.objects.filter(
        active & scope, user_id=OuterRef("pk"), role__is_active=True,
        role__permissions__permission__in=SCOPE_CODES,
    )
    direct_grant = DirectPermissionGrant.objects.filter(
        active & scope, user_id=OuterRef("pk"), permission__in=SCOPE_CODES,
    )
    return User.objects.filter(pk=request.user.pk).filter(
        Q(Exists(role_grant)) | Q(Exists(direct_grant)),
    ).exists()


def _scope_set(request):
    codes = SCOPE_CODES
    if request.method not in {"GET", "HEAD"}:
        actor = mfa.current_account(request)
        if not role_admin.local_enabled() or actor is None or not role_admin.eligible_account(actor):
            return {code: frozenset() for code in codes}
        return {code: policy.object_scopes_request(request, code, context=policy.AccessContext(
            user_id=actor.pk, active_membership=True, resource="events", object_allowed=True,
        )) for code in codes}
    if not _has_any_events_grant(request):
        return {code: frozenset() for code in codes}
    return policy.local_object_scopes_batch_request(
        request, codes, resource="events", require_mfa=True,
    )


def scope_set(request):
    if request.method not in {"GET", "HEAD"}:
        return _scope_set(request)
    return read_cached(request, "events-manage-scopes", lambda: _scope_set(request))


def _matches(allowed, field="event_id"):
    if allowed is None:
        return Q(**{f"{field}__isnull": False})
    valid = []
    for value in allowed:
        try:
            valid.append(UUID(value))
        except (ValueError, TypeError, AttributeError):
            continue
    return Q(**{f"{field}__in": valid})


def visible(request):
    scopes = scope_set(request)
    board = _matches(scopes[PermissionCode.EVENTS_READ_BOARD])
    member = _matches(scopes[PermissionCode.EVENTS_READ_MEMBER])
    audience = Q(event__audience="public") | (Q(event__audience="member") & (member | board)) | (
        Q(event__audience="board") & board
    )
    active_job = OutboxMessage.objects.filter(
        Q(state__in=("sending", "sent")) | Q(state="pending", expires_at__gt=timezone.now()),
        pk=OuterRef("mail_event"),
    )
    return ManualNotice.objects.filter(state="pending").exclude(mail_state="sent").filter(
        Q(kind__in=("cancellation", "change")) | Q(event__starts_at__gt=timezone.now()),
    ).filter(~Exists(active_job)).filter(
        _matches(scopes[PermissionCode.EVENTS_MANAGE]), audience,
    )


def documented(request):
    """Documented manual notices in the current authorized manage/audience scope."""
    scopes = scope_set(request)
    board = _matches(scopes[PermissionCode.EVENTS_READ_BOARD])
    member = _matches(scopes[PermissionCode.EVENTS_READ_MEMBER])
    audience = Q(event__audience="public") | (Q(event__audience="member") & (member | board)) | (
        Q(event__audience="board") & board
    )
    return ManualNotice.objects.filter(state="done").filter(
        _matches(scopes[PermissionCode.EVENTS_MANAGE]), audience,
    )


def can_list(request):
    allowed = scope_set(request)[PermissionCode.EVENTS_MANAGE]
    return allowed is None or bool(allowed)


def scopes_for_navigation(request):
    return can_list(request)


def pending_count(request):
    return read_cached(request, "events-manual-notice-count", lambda: visible(request).count())
