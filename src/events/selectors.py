"""Bounded participant projection for the public-audience local service."""
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.utils import timezone

from accounts import mfa, policy, role_admin
from accounts.permissions import PermissionCode
from members.models import Member
from members.selectors import active_member

from . import access
from .manual_delivery import _matches, scope_set
from .models import Event, EventAudit

PAGE_LIMIT = 100


def visible_events(request):
    actor = access.actor(request)
    if actor is None:
        raise PermissionDenied
    member = access.current_member(actor)
    codes = (PermissionCode.EVENTS_MANAGE, PermissionCode.EVENTS_READ_MEMBER, PermissionCode.EVENTS_READ_BOARD)
    scopes = policy.local_object_scopes_batch_request(request, codes, resource="events")
    manage = _matches(scopes[PermissionCode.EVENTS_MANAGE], "pk")
    members = _matches(scopes[PermissionCode.EVENTS_READ_MEMBER], "pk")
    boards = _matches(scopes[PermissionCode.EVENTS_READ_BOARD], "pk")
    audience = Q(audience="public") | (Q(audience="member") & (members | boards)) | (
        Q(audience="board") & boards
    )
    base = Event.objects.filter(audience)
    if member:
        return base.filter(Q(published=True) | manage).order_by("starts_at", "pk")
    return base.filter(manage).order_by("starts_at", "pk")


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
    """Audit rows within the current manage scope, audience and MFA session."""
    scopes = scope_set(request)
    manage = _matches(scopes[PermissionCode.EVENTS_MANAGE], "event_id")
    board = _matches(scopes[PermissionCode.EVENTS_READ_BOARD], "event_id")
    member = _matches(scopes[PermissionCode.EVENTS_READ_MEMBER], "event_id")
    audience = Q(event__audience="public") | (Q(event__audience="member") & (member | board)) | (
        Q(event__audience="board") & board
    )
    rows = EventAudit.objects.filter(manage, audience)
    if event is not None:
        rows = rows.filter(event=event)
    if series_id is not None:
        rows = rows.filter(event__series_id=series_id)
    return rows


def participant_projection(request, event_id):
    if not role_admin.local_enabled():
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
