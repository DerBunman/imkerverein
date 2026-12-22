"""Request-scoped worklist of manual event notices."""
from uuid import UUID

from django.db.models import CharField, Exists, Func, OuterRef, Q
from django.utils import timezone

from accounts import mfa, policy, role_admin
from accounts.models import DirectPermissionGrant, RoleAssignment, User
from accounts.permissions import PermissionCode
from accounts.request_cache import read_cached
from members.models import Membership, MembershipStatusPeriod
from notifications.models import NotificationPreference, OutboxMessage

from .models import Event, ManualNotice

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


def has_any_events_grant(request):
    """Cheap existence check used only to skip full projections; never auth."""
    return _has_any_events_grant(request)


def _scope_set(request):
    codes = SCOPE_CODES
    if request.method not in {"GET", "HEAD"}:
        actor = mfa.current_account(request)
        if not role_admin.operations_enabled() or actor is None or not role_admin.eligible_account(actor):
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


def with_history_scope():
    return Event.objects.annotate(history_scope=Func(
        "pk", "audience", "revision", function="events_history_scope", output_field=CharField(),
    ))


def historical_events(request):
    """The entire history of each occurrence requires its strictest known scope."""
    scopes = scope_set(request)
    board = _matches(scopes[PermissionCode.EVENTS_READ_BOARD], "pk")
    member = _matches(scopes[PermissionCode.EVENTS_READ_MEMBER], "pk")
    return with_history_scope().filter(
        _matches(scopes[PermissionCode.EVENTS_MANAGE], "pk"),
        Q(history_scope="public") | (Q(history_scope="member") & (member | board))
        | (Q(history_scope="board") & board),
    )


def visible(request):
    now = timezone.now()
    today = timezone.localdate()
    active_job = OutboxMessage.objects.filter(
        Q(state__in=("sending", "sent")) | Q(state="pending", expires_at__gt=now),
        pk=OuterRef("mail_event"),
    )
    effective = Q(valid_until__isnull=True) | Q(valid_until__gt=today)
    has_membership = Exists(
        Membership.objects.filter(
            member_id=OuterRef("registration__member_id"), valid_from__lte=today,
        ).filter(effective),
    )
    has_active_status = Exists(
        MembershipStatusPeriod.objects.filter(
            member_id=OuterRef("registration__member_id"), status="active",
            valid_from__lte=today,
        ).filter(effective),
    )
    reminder_ok = Q(
        kind="reminder", event__starts_at__gt=now,
        registration__member__archived_at__isnull=True,
        registration__member__user__is_active=True,
        reminder_membership=True,
        reminder_active_status=True,
    )
    other_ok = ~Q(kind="reminder") & (
        Q(kind__in=("cancellation", "change")) | Q(event__starts_at__gt=now)
    )
    reminder_opted_out = Exists(NotificationPreference.objects.filter(
        user_id=OuterRef("registration__member__user_id"), events_enabled=False,
    ))
    return ManualNotice.objects.filter(state="pending").exclude(mail_state="sent").annotate(
        reminder_membership=has_membership,
        reminder_active_status=has_active_status,
        reminder_opted_out=reminder_opted_out,
    ).filter(
        (reminder_ok & ~Q(reminder_opted_out=True)) | other_ok,
    ).filter(~Exists(active_job)).filter(
        event_id__in=historical_events(request).values("pk"),
    )


def documented(request):
    return ManualNotice.objects.filter(
        state="done", event_id__in=historical_events(request).values("pk"),
    )


def can_list(request):
    allowed = scope_set(request)[PermissionCode.EVENTS_MANAGE]
    return allowed is None or bool(allowed)


def scopes_for_navigation(request):
    return can_list(request)


def pending_count(request):
    return read_cached(request, "events-manual-notice-count", lambda: visible(request).count())
