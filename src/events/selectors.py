"""Bounded participant projection for the public-audience local service."""
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.utils import timezone

from accounts import mfa, policy, role_admin
from accounts.permissions import PermissionCode
from members.models import Member
from members.selectors import active_member
from website.dashboard import cached_projection

from . import access
from .manual_delivery import _matches, historical_events
from .models import Event, EventAudit

PAGE_LIMIT = 100
EVENT_SCOPE_CODES = (
    PermissionCode.EVENTS_MANAGE,
    PermissionCode.EVENTS_READ_MEMBER,
    PermissionCode.EVENTS_READ_BOARD,
)


def visible_audience_filter(scopes):
    """Audience filter matching the current event read/manage scopes."""
    members = _matches(scopes[PermissionCode.EVENTS_READ_MEMBER], "pk")
    boards = _matches(scopes[PermissionCode.EVENTS_READ_BOARD], "pk")
    return Q(audience="public") | (Q(audience="member") & (members | boards)) | (
        Q(audience="board") & boards
    )


def visible_event_scopes(request):
    """Fresh event scope projection; shared only inside one HTTP render.

    GET/HEAD may use the explicit read-only local projection. POST actions
    (for example notification mark-read) use the non-GET ``object_scopes_batch_request``
    path so they evaluate exactly the same current event scopes without relying
    on a GET-only shortcut.
    """
    if request.method in {"GET", "HEAD"}:
        return cached_projection(
            request, "events-board-scopes",
            lambda: policy.local_object_scopes_batch_request(
                request, EVENT_SCOPE_CODES, resource="events",
            ),
        )
    actor = access.actor(request)
    if actor is None:
        return {code: frozenset() for code in EVENT_SCOPE_CODES}
    return policy.object_scopes_batch_request(
        request,
        EVENT_SCOPE_CODES,
        context=policy.AccessContext(
            user_id=actor.pk, active_membership=True, resource="events", object_allowed=True,
        ),
    )


def visible_events(request):
    actor = access.actor(request)
    if actor is None:
        raise PermissionDenied
    member = access.current_member(actor)
    scopes = visible_event_scopes(request)
    manage = _matches(scopes[PermissionCode.EVENTS_MANAGE], "pk")
    base = Event.objects.filter(visible_audience_filter(scopes))
    if member:
        return base.filter(Q(published=True) | manage).order_by("starts_at", "pk")
    return base.filter(manage).order_by("starts_at", "pk")


def upcoming_published_events(request, *, now=None):
    """Published, non-cancelled upcoming events in the visible audience scope."""
    now = now or timezone.now()
    scopes = visible_event_scopes(request)
    return Event.objects.filter(
        visible_audience_filter(scopes), published=True, cancelled=False, starts_at__gt=now,
    ).order_by("starts_at", "pk")


def event_detail(request, key):
    actor = access.actor(request)
    event = Event.objects.filter(pk=key).first()
    if actor is None or event is None or not access.audience_allowed(request, actor, event):
        raise PermissionDenied
    manager = access.allowed(request, actor, event, PermissionCode.EVENTS_MANAGE)
    member = access.current_member(actor)
    if not manager and (not member or not event.published):
        raise PermissionDenied
    return event, member, manager


def event_audit_queryset(request, *, event=None, series_id=None):
    """Keep authorization and the returned records in the same SQL snapshot."""
    events = historical_events(request)
    if event is not None:
        events = events.filter(pk=event.pk)
    if series_id is not None:
        events = events.filter(series_id=series_id)
    return EventAudit.objects.filter(event_id__in=events.values("pk"))


def participant_projection(request, event_id):
    if not role_admin.operations_enabled():
        raise PermissionDenied
    actor = mfa.current_account(request)
    if (actor is None or not role_admin.eligible_account(actor)
            or (mfa.requires_mfa(actor) and not mfa.verified_for(request, actor))):
        raise PermissionDenied
    event = Event.objects.filter(pk=event_id, published=True).first()
    if event is None or not access.audience_allowed(request, actor, event):
        raise PermissionDenied
    manager = policy.allows_request(request, PermissionCode.EVENTS_MANAGE, context=policy.AccessContext(
        user_id=actor.pk, active_membership=True, resource="events",
        object_id=str(event.pk), object_allowed=True,
    ))
    member = Member.objects.filter(user_id=actor.pk).first()
    if not manager and not active_member(member, timezone.localdate()):
        raise PermissionDenied
    members = list(event.registrations.filter(state="confirmed").select_related(
        "member",
    ).order_by("created_at", "pk")[:PAGE_LIMIT + 1])
    guests = list(event.guests.filter(state="confirmed").order_by("created_at", "pk")[:PAGE_LIMIT + 1])
    own = event.registrations.filter(member=member, state="waiting").exists() if member else False
    waiting = []
    if manager:
        waiting = list(event.registrations.filter(state="waiting").select_related(
            "member",
        ).order_by("created_at", "pk")[:PAGE_LIMIT + 1])
    return {
        "confirmed_members": [item.member.display_name for item in members[:PAGE_LIMIT]],
        "confirmed_guests": [item.name for item in guests[:PAGE_LIMIT]],
        "own_waiting": own,
        "waiting_members": [item.member.display_name for item in waiting[:PAGE_LIMIT]],
        "truncated": any(len(items) > PAGE_LIMIT for items in (members, guests, waiting)),
    }
