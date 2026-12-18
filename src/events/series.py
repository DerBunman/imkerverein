"""Bounded recurring occurrences; no implicit changes to past events."""
from calendar import monthrange
from copy import copy
from datetime import date, datetime, time, timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from accounts import role_admin

from . import notifications, services
from .local_time import BERLIN, InvalidLocalTime, resolve_berlin_time
from .models import Event, EventAudit, EventSeries, ManualNotice

MAX_OCCURRENCES = 100


def _resolve(value, occurrence):
    try:
        return resolve_berlin_time(value)
    except InvalidLocalTime:
        if occurrence not in {"earlier", "later"}:
            raise
        return resolve_berlin_time(value, occurrence=occurrence)


def _dates(start, *, frequency, count, until):
    if type(start) is not date or (count is None) == (until is None):
        raise ValidationError("Bitte genau eine Serienanzahl oder ein Enddatum angeben.")
    if frequency not in {"daily", "weekly", "monthly", "yearly"}:
        raise ValidationError("Ungültige Wiederholung.")
    if count is not None and (type(count) is not int or not 1 <= count <= MAX_OCCURRENCES):
        raise ValidationError("Eine Serie darf höchstens 100 Termine enthalten.")
    if until is not None and (type(until) is not date or until < start):
        raise ValidationError("Das Serienende muss am oder nach dem ersten Termin liegen.")
    result = []
    try:
        while count is None or len(result) < count:
            index = len(result)
            if frequency in {"daily", "weekly"}:
                current = start + timedelta(days=index * (1 if frequency == "daily" else 7))
            else:
                months = index * (1 if frequency == "monthly" else 12)
                year, month = divmod(start.year * 12 + start.month - 1 + months, 12)
                month += 1
                if until is not None and (year, month) > (until.year, until.month):
                    break
                if year < 1 or year > 9999:
                    raise ValidationError("Serienende liegt außerhalb des unterstützten Datumsbereichs.")
                current = date(year, month, min(start.day, monthrange(year, month)[1]))
            if until is not None and current > until:
                break
            result.append(current)
            if len(result) > MAX_OCCURRENCES:
                raise ValidationError("Eine Serie darf höchstens 100 Termine enthalten.")
            if (until is not None and frequency in {"daily", "weekly"}
                    and (until - current).days < (1 if frequency == "daily" else 7)):
                break
    except OverflowError as error:
        raise ValidationError("Serienende liegt außerhalb des unterstützten Datumsbereichs.") from error
    return result


@transaction.atomic
def create_weekly(request, *, title, start_date, start_time, end_time, audience, capacity,
                  count=None, until=None, start_occurrence=None, end_occurrence=None,
                  reminder_enabled=False, reminder_hours=None):
    return create_recurring(
        request, title=title, start_date=start_date, start_time=start_time, end_time=end_time,
        audience=audience, capacity=capacity, frequency="weekly", count=count, until=until,
        start_occurrence=start_occurrence, end_occurrence=end_occurrence,
        reminder_enabled=reminder_enabled, reminder_hours=reminder_hours,
    )


@transaction.atomic
def create_recurring(request, *, title, start_date, start_time, end_time, audience, capacity,
                     frequency, count=None, until=None, start_occurrence=None, end_occurrence=None,
                     reminder_enabled=False, reminder_hours=None):
    if type(start_time) is not time or type(end_time) is not time:
        raise ValidationError("Bitte gültige Ortszeiten angeben.")
    if start_time.tzinfo is not None or end_time.tzinfo is not None:
        raise ValidationError("Bitte Ortszeiten ohne Zeitzonenoffset angeben.")
    if start_occurrence not in (None, "earlier", "later") or end_occurrence not in (None, "earlier", "later"):
        raise ValidationError("Ungültige Auswahl für die Zeitumstellung.")
    try:
        intervals = [
            (_resolve(datetime.combine(day, start_time), start_occurrence),
             _resolve(datetime.combine(day, end_time), end_occurrence))
            for day in _dates(start_date, frequency=frequency, count=count, until=until)
        ]
    except InvalidLocalTime as error:
        raise ValidationError(str(error)) from error
    now = timezone.now()
    if any(start <= now or end <= start for start, end in intervals):
        raise ValidationError("Alle Serientermine müssen zukünftig sein und ein gültiges Ende haben.")
    role_admin.lock_control()
    actor = services._actor(request)
    series = EventSeries.objects.create(created_by=actor, frequency=frequency, limit_count=count, until_date=until)
    for position, (start, end) in enumerate(intervals, 1):
        event = services.create_event(
            request, title=title, starts_at=start, ends_at=end, audience=audience, capacity=capacity,
            reminder_enabled=reminder_enabled, reminder_hours=reminder_hours,
        )
        event.series = series
        event.series_position = position
        event.save(update_fields=["series", "series_position"])
        services._audit(event, actor, None, "series_attached", {
            "series_id": str(series.pk), "position": position,
        })
    return series


@transaction.atomic
def change_title(request, event_id, *, scope, title):
    return change(request, event_id, scope=scope, title=title)


@transaction.atomic
def change(request, event_id, *, scope, title, audience=None, capacity=None,
           start_time=None, end_time=None, day_shift=0, start_occurrence=None, end_occurrence=None,
           expected_audit=None):
    """Change explicit future occurrences atomically; preserve their IDs and audit exact deltas."""
    if scope not in {"single", "following", "future"} or not isinstance(title, str) or not title.strip():
        raise ValidationError("Bitte einen Änderungsbereich und gültigen Titel angeben.")
    title = title.strip()
    if len(title) > 200 or audience not in (None, "public", "member", "board"):
        raise ValidationError("Titel oder Zielgruppe ist ungültig.")
    if capacity is not None and (type(capacity) is not int or capacity < 1):
        raise ValidationError("Die Kapazität muss mindestens 1 betragen.")
    if type(day_shift) is not int or not -366 <= day_shift <= 366:
        raise ValidationError("Die Datumsverschiebung muss zwischen -366 und 366 Tagen liegen.")
    if any(value is not None and (type(value) is not time or value.tzinfo is not None)
           for value in (start_time, end_time)):
        raise ValidationError("Bitte gültige Ortszeiten ohne Zeitzonenoffset angeben.")
    if start_occurrence not in (None, "earlier", "later") or end_occurrence not in (None, "earlier", "later"):
        raise ValidationError("Ungültige Auswahl für die Zeitumstellung.")
    role_admin.lock_control()
    actor = services._actor(request)
    selected = services._locked_event(event_id)
    if selected.series_id is None:
        raise ValidationError("Dieser Termin gehört keiner Serie an.")
    services._manage(request, actor, selected.pk)
    services._audience(request, actor, selected)
    if expected_audit is not None and expected_audit != series_audit_revision(selected.series_id):
        raise ValidationError("Die Serie wurde inzwischen geändert. Bitte neu laden.")
    rows = Event.objects.select_for_update().filter(series_id=selected.series_id, starts_at__gt=timezone.now())
    if scope == "single":
        rows = rows.filter(pk=selected.pk)
    elif scope == "following":
        rows = rows.filter(series_position__gte=selected.series_position)
    events = list(rows.order_by("series_position")[:MAX_OCCURRENCES + 1])
    if not events or len(events) > MAX_OCCURRENCES:
        raise ValidationError("Kein zulässiger zukünftiger Serienbereich.")
    planned = []
    now = timezone.now()
    for event in events:
        services._manage(request, actor, event.pk)
        services._audience(request, actor, event)
        if event.cancelled:
            raise ValidationError("Abgesagte Termine werden nicht nachträglich geändert.")
        proposed = copy(event)
        proposed.title = title
        proposed.audience = audience if audience is not None else event.audience
        proposed.capacity = capacity if capacity is not None else event.capacity
        services._audience(request, actor, proposed)
        local_start = event.starts_at.astimezone(BERLIN)
        local_end = event.ends_at.astimezone(BERLIN)
        try:
            if day_shift or start_time is not None:
                day = local_start.date() + timedelta(days=day_shift)
                proposed.starts_at = _resolve(datetime.combine(
                    day, start_time or local_start.time().replace(tzinfo=None),
                ), start_occurrence)
            if day_shift or end_time is not None:
                day = local_end.date() + timedelta(days=day_shift)
                proposed.ends_at = _resolve(datetime.combine(
                    day, end_time or local_end.time().replace(tzinfo=None),
                ), end_occurrence)
        except (InvalidLocalTime, OverflowError) as error:
            raise ValidationError(str(error)) from error
        if proposed.starts_at <= now or proposed.ends_at <= proposed.starts_at:
            raise ValidationError("Alle geänderten Termine müssen zukünftig sein und ein gültiges Ende haben.")
        changed = {}
        for field in ("title", "audience", "capacity", "starts_at", "ends_at"):
            before, after = getattr(event, field), getattr(proposed, field)
            if before != after:
                changed[field] = {
                    "before": before.isoformat() if isinstance(before, datetime) else before,
                    "after": after.isoformat() if isinstance(after, datetime) else after,
                }
        planned.append((event, proposed, changed))
    recipient_sets = []
    for event, proposed, changed in planned:
        if not changed:
            continue
        services._supersede_notices(event, actor, kind="change")
        services._supersede_notices(event, actor, kind="reminder")
        for field in changed:
            setattr(event, field, getattr(proposed, field))
        event.revision += 1
        event.save(update_fields=[*changed, "revision"])
        audit = services._audit(event, actor, None, "series_title_changed" if set(changed) == {"title"}
                                else "series_changed", {"scope": scope, "changes": changed})
        # Promote before snapshotting so a promoted member's change notice uses the
        # fresh generation under the same lock, and both notices are delivered.
        if "capacity" in changed and event.capacity > changed["capacity"]["before"]:
            services._promote(event, actor)
        members_qs = event.registrations.filter(state__in=("confirmed", "waiting")).select_related(
            "member__user", "event",
        ).order_by("pk")
        guests_qs = event.guests.filter(state="confirmed").select_related("event").order_by("pk")
        recipient_sets.append((event, audit, members_qs, guests_qs))
    total = sum(members_qs.count() + guests_qs.count() for _, _, members_qs, guests_qs in recipient_sets)
    if total > services.MAX_PROMOTIONS_PER_WRITE:
        notifications.snapshot_batch(
            actor, occasion="event_change", anchor_event=events[0],
            members=((registration, audit) for _, audit, members_qs, _ in recipient_sets
                     for registration in members_qs.iterator()),
            guests=((guest, audit) for _, audit, _, guests_qs in recipient_sets
                    for guest in guests_qs.iterator()),
        )
    else:
        for event, audit, members_qs, guests_qs in recipient_sets:
            for registration in members_qs:
                notice = notifications.notify_member(registration, audit, "event_change")
                services._audit(event, actor, registration.member, "notice_created", {
                    "notice_id": notice.pk, "kind": notice.kind, "state": {"before": None, "after": "pending"},
                })
            for guest in guests_qs:
                notice = ManualNotice.objects.create(event=event, guest=guest, kind="change")
                services._audit(event, actor, None, "notice_created", {
                    "notice_id": notice.pk, "guest_id": str(guest.pk), "kind": notice.kind,
                    "state": {"before": None, "after": "pending"},
                })
    return events


@transaction.atomic
def cancel(request, event_id, *, scope, expected_audit=None):
    """Cancel the selected future occurrences atomically using the normal outbox path."""
    if scope not in {"single", "following", "future"}:
        raise ValidationError("Ungültiger Serienbereich.")
    role_admin.lock_control()
    actor = services._actor(request)
    selected = services._locked_event(event_id)
    if selected.series_id is None:
        raise ValidationError("Dieser Termin gehört keiner Serie an.")
    services._manage(request, actor, selected.pk)
    services._audience(request, actor, selected)
    if expected_audit is not None and expected_audit != series_audit_revision(selected.series_id):
        raise ValidationError("Die Serie wurde inzwischen geändert. Bitte neu laden.")
    rows = Event.objects.select_for_update().filter(series_id=selected.series_id, starts_at__gt=timezone.now())
    if scope == "single":
        rows = rows.filter(pk=selected.pk)
    elif scope == "following":
        rows = rows.filter(series_position__gte=selected.series_position)
    events = list(rows.order_by("series_position")[:MAX_OCCURRENCES + 1])
    if not events or len(events) > MAX_OCCURRENCES:
        raise ValidationError("Kein zulässiger zukünftiger Serienbereich.")
    for event in events:
        services._manage(request, actor, event.pk)
        services._audience(request, actor, event)
        if not event.published:
            raise ValidationError("Alle ausgewählten Termine müssen veröffentlicht sein.")
    results = []
    for event in events:
        if event.cancelled:
            continue
        audit, members_qs, guests_qs, total = services._cancel_event_core(request, actor, event)
        results.append((event, audit, members_qs, guests_qs, total))
    overall = sum(total for _, _, _, _, total in results)
    if overall > services.MAX_PROMOTIONS_PER_WRITE:
        notifications.snapshot_batch(
            actor, occasion="event_cancel", anchor_event=events[0],
            members=((registration, audit) for _, audit, members_qs, _, _ in results
                     for registration in members_qs.iterator()),
            guests=((guest, audit) for _, audit, _, guests_qs, _ in results
                    for guest in guests_qs.iterator()),
        )
    else:
        for event, audit, members_qs, guests_qs, total in results:
            services._deliver_cancellation(event, actor, audit, members_qs, guests_qs, total)
    return events


def series_audit_revision(series_id):
    return EventAudit.objects.filter(event__series_id=series_id).aggregate(latest=Max("pk"))["latest"] or 0


@transaction.atomic
def publish(request, event_id, *, scope, expected_audit=None):
    if scope not in {"single", "following", "future"}:
        raise ValidationError("Ungültiger Serienbereich.")
    role_admin.lock_control()
    actor = services._actor(request)
    selected = services._locked_event(event_id)
    if selected.series_id is None:
        raise ValidationError("Dieser Termin gehört keiner Serie an.")
    services._manage(request, actor, selected.pk)
    services._audience(request, actor, selected)
    if expected_audit is not None and expected_audit != series_audit_revision(selected.series_id):
        raise ValidationError("Die Serie wurde inzwischen geändert. Bitte neu laden.")
    rows = Event.objects.select_for_update().filter(series_id=selected.series_id, starts_at__gt=timezone.now())
    if scope == "single":
        rows = rows.filter(pk=selected.pk)
    elif scope == "following":
        rows = rows.filter(series_position__gte=selected.series_position)
    events = list(rows.order_by("series_position")[:MAX_OCCURRENCES + 1])
    if not events or len(events) > MAX_OCCURRENCES:
        raise ValidationError("Kein zulässiger zukünftiger Serienbereich.")
    for event in events:
        services._manage(request, actor, event.pk)
        services._audience(request, actor, event)
        if event.cancelled:
            raise ValidationError("Abgesagte Termine können nicht veröffentlicht werden.")
    for event in events:
        services.publish_event(request, event.pk)
    return events
