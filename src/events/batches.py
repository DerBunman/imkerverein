"""Durable, bounded, resumable delivery for large cancellation/change occasions.

The snapshot (see ``notifications.snapshot_batch``) is created atomically with the
domain state change and never mutated afterwards. Items are materialized into
ordinary ManualNotice/OutboxMessage records in bounded, idempotent, keyset-ordered
steps that are repeatable under transaction locks: a crash, a parallel resume or a
revoked grant can neither lose nor duplicate a delivery obligation. Items are
independent: a full mail queue defers only mail items, never manual ones behind them.
"""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from accounts import role_admin
from accounts.permissions import PermissionCode

from . import notifications, services
from .manual_delivery import _matches, scope_set
from .models import (
    Event,
    EventNoticeBatch,
    EventNoticeBatchItem,
    GuestRegistration,
    ManualNotice,
    Registration,
)

MAX_ITEMS_PER_RUN = 50

KIND = {"event_cancel": "cancellation", "event_change": "change"}


def _item_scope_q(request):
    """Manage + audience filters for EventNoticeBatchItem, matching process_authorized."""
    scopes = scope_set(request)
    manage = _matches(scopes[PermissionCode.EVENTS_MANAGE], field="event_id")
    board = _matches(scopes[PermissionCode.EVENTS_READ_BOARD], field="event_id")
    member = _matches(scopes[PermissionCode.EVENTS_READ_MEMBER], field="event_id")
    audience = Q(event__audience="public") | (
        Q(event__audience="member") & (member | board)
    ) | (Q(event__audience="board") & board)
    return manage, audience


def _mark(item, notice, now):
    item.processed_at = now
    item.notice = notice
    item.save(update_fields=["processed_at", "notice"])
    return notice


def _deliver_member(item, now, audit_actor, automatic):
    """Materialize one member item; returns 'superseded', 'mail', 'manual' or 'deferred'."""
    actor = audit_actor or item.batch.created_by
    occasion = item.batch.occasion
    registration = Registration.objects.select_related("member__user", "event").filter(
        pk=item.registration_id, event_id=item.event_id, generation=item.generation,
        state__in=("confirmed", "waiting"),
    ).first()
    if registration is None:
        _mark(item, None, now)
        return "superseded"
    if occasion == "event_cancel" and not registration.event.cancelled:
        _mark(item, None, now)
        return "superseded"
    if occasion == "event_change" and (
        registration.event.cancelled or not registration.event.published
        or registration.event.revision != item.revision
    ):
        _mark(item, None, now)
        return "superseded"
    try:
        notice, outcome = notifications.deliver_recipient(registration, item.audit, occasion)
    except ValidationError:
        # Queue full or transport not ready: leave the item open, never report it done.
        return "deferred"
    notice.occasion_at = item.batch.created_at
    notice.save(update_fields=["occasion_at"])
    services._audit(registration.event, actor, registration.member, "notice_created", {
        "notice_id": notice.pk, "kind": notice.kind, "state": {"before": None, "after": "pending"},
        **({"automatic": True} if automatic else {}),
    })
    _mark(item, notice, now)
    return outcome


def _deliver_guest(item, now, audit_actor, automatic):
    actor = audit_actor or item.batch.created_by
    guest = GuestRegistration.objects.filter(
        pk=item.guest_id, event_id=item.event_id, state="confirmed",
    ).first()
    if guest is None:
        _mark(item, None, now)
        return "superseded"
    if item.batch.occasion == "event_change" and guest.event.revision != item.revision:
        _mark(item, None, now)
        return "superseded"
    notice = ManualNotice.objects.create(
        event=guest.event, guest=guest, kind=KIND[item.batch.occasion],
        occasion_at=item.batch.created_at,
    )
    services._audit(guest.event, actor, None, "notice_created", {
        "notice_id": notice.pk, "guest_id": str(guest.pk), "kind": notice.kind,
        "state": {"before": None, "after": "pending"},
        **({"automatic": True} if automatic else {}),
    })
    _mark(item, notice, now)
    return "manual"


def _process_item(item, now, audit_actor, automatic):
    if item.registration_id:
        return _deliver_member(item, now, audit_actor, automatic)
    return _deliver_guest(item, now, audit_actor, automatic)


def _finalize_finished():
    open_batches = EventNoticeBatchItem.objects.filter(processed_at__isnull=True).values_list(
        "batch_id", flat=True,
    ).distinct()
    EventNoticeBatch.objects.exclude(pk__in=open_batches).filter(finished_at__isnull=True).update(
        finished_at=timezone.now(),
    )


def _process_open(*, batch=None, limit=MAX_ITEMS_PER_RUN, actor=None, automatic=True):
    """Bounded idempotent processing step; the caller holds RoleControl.

    Returns ``{"processed": int, "deferred": int}``. Deferred items remain open and
    do not block independent manual items behind a temporarily full queue.
    """
    now = timezone.now()
    queryset = EventNoticeBatchItem.objects.select_for_update(
        skip_locked=True, of=("self",),
    ).filter(processed_at__isnull=True)
    if batch is not None:
        queryset = queryset.filter(batch_id=batch)
    items = list(queryset.select_related("batch", "audit").order_by(
        "batch_id", "position", "pk",
    )[:limit])
    processed = 0
    deferred = 0
    for item in items:
        if _process_item(item, now, actor, automatic) == "deferred":
            deferred += 1
            continue
        processed += 1
    _finalize_finished()
    return {"processed": processed, "deferred": deferred}


@transaction.atomic
def schedule_due():
    """Bounded local-worker pass; materializes the snapshot as explicit automation."""
    if not role_admin.local_enabled():
        return {"processed": 0, "deferred": 0}
    role_admin.lock_control()
    return _process_open(actor=None, automatic=True)


@transaction.atomic
def process_authorized(request, batch_id):
    """Authorized bounded retry: fresh MFA, object and audience checks per event."""
    role_admin.lock_control()
    actor = services._actor(request)
    try:
        batch = EventNoticeBatch.objects.select_for_update().filter(pk=batch_id).first()
    except (ValidationError, ValueError):
        raise PermissionDenied from None
    if batch is None:
        raise PermissionDenied
    # A batch spans at most MAX_OCCURRENCES events; re-check each event's current
    # object and audience scope before materializing any of its open items.
    event_ids = list(EventNoticeBatchItem.objects.filter(
        batch=batch, processed_at__isnull=True,
    ).values_list("event_id", flat=True).distinct())
    for event_id in event_ids:
        services._manage(request, actor, event_id)
        event = Event.objects.filter(pk=event_id).first()
        if event is not None:
            services._audience(request, actor, event)
    return _process_open(batch=batch, actor=actor, automatic=False)


def _open_items(request):
    manage, audience = _item_scope_q(request)
    return EventNoticeBatchItem.objects.filter(
        processed_at__isnull=True,
    ).filter(manage).filter(audience)


def open_batches(request):
    """Authorized open batch headers, for the delivery worklist and task count."""
    batch_ids = _open_items(request).values_list("batch_id", flat=True).distinct()
    return EventNoticeBatch.objects.filter(pk__in=batch_ids).order_by("created_at", "pk")


def pending_count(request):
    return _open_items(request).count()
