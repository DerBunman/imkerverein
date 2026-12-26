"""Local-only transactional calendar operations."""
from dataclasses import dataclass
from datetime import date
from uuid import UUID

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from accounts import mfa, policy, role_admin
from accounts.permissions import PermissionCode
from members import member_admin
from members.models import Member
from members.selectors import active_member, member_rights_suspended
from notifications import preferences as notification_preferences
from notifications.models import OutboxMessage
from notifications.outbox import QueueFull

from . import access, manual_delivery, notifications
from .models import Event, EventAudit, GuestRegistration, ManualNotice, Registration

MAX_PROMOTIONS_PER_WRITE = 50
MAX_REMINDER_HOURS = 168


def _normalize_reminder(enabled, hours):
    """Return (enabled, hours) with sensible bounds; disabled means no lead time."""
    if not enabled:
        return False, None
    if type(hours) is not int or not 1 <= hours <= MAX_REMINDER_HOURS:
        raise ValidationError("Bitte einen Vorlauf zwischen 1 und 168 Stunden angeben.")
    return True, hours


def _normalize_guest_email(email):
    if email is None:
        return None
    if not isinstance(email, str):
        raise ValidationError("Ungültige Gast-E-Mail-Adresse.")
    email = email.strip()
    if not email:
        return None
    if len(email) > 254:
        raise ValidationError("Ungültige Gast-E-Mail-Adresse.")
    from django.core.validators import validate_email

    validate_email(email)
    return email.lower()


def _actor(request):
    if not role_admin.operations_enabled():
        raise PermissionDenied
    actor = mfa.current_account(request, lock=True)
    if actor is None or not role_admin.eligible_account(actor):
        raise PermissionDenied
    if mfa.requires_mfa(actor) and not mfa.verified_for(request, actor):
        raise PermissionDenied
    return actor


def _manage(request, actor, event_id):
    if not policy.allows_request(request, PermissionCode.EVENTS_MANAGE, context=policy.AccessContext(
        user_id=actor.pk, active_membership=True, resource="events",
        object_id=str(event_id), object_allowed=True,
    )):
        raise PermissionDenied


def _audience(request, actor, event):
    if not access.audience_allowed(request, actor, event):
        raise PermissionDenied


def _member_scope(request, member):
    if member is None or not (
        member_admin.allowed(request, member, member_admin.READ)
        or member_admin.allowed(request, member, member_admin.MANAGE)
    ):
        raise PermissionDenied


def _locked_event(event_id):
    event = Event.objects.select_for_update().filter(pk=event_id).first()
    if event is None:
        raise PermissionDenied
    return event


def _notice_event(request, actor, event_id):
    event = manual_delivery.with_history_scope().select_for_update().filter(pk=event_id).first()
    if event is None:
        raise PermissionDenied
    _manage(request, actor, event.pk)
    _audience(request, actor, event)
    if not access.scope_allowed(request, actor, event, event.history_scope):
        raise PermissionDenied
    return event


def _open(event):
    if not event.published or event.cancelled or event.starts_at <= timezone.now():
        raise ValidationError("Für diesen Termin ist keine Anmeldung möglich.")


def _audit(event, actor, member, action, details):
    return EventAudit.objects.create(event=event, actor=actor, member=member, action=action, details=details)


def _confirmed_count(event):
    return (event.registrations.filter(state="confirmed").count()
            + event.guests.filter(state="confirmed").count())


def _supersede_notices(event, actor, **filters):
    for notice in ManualNotice.objects.filter(event=event, state="pending", **filters).order_by("pk"):
        notice.state = "superseded"
        notice.save(update_fields=["state"])
        _audit(event, actor, None, "notice_superseded", {
            "notice_id": notice.pk, "state": {"before": "pending", "after": "superseded"},
        })


def _promote(event, actor):
    if event.cancelled or not event.published or event.starts_at <= timezone.now():
        return
    available = event.capacity - _confirmed_count(event)
    if available <= 0:
        return
    waiting = list(event.registrations.filter(state="waiting", member__rights_suspended=False).select_related(
        "member__user",
    ).order_by("created_at", "pk")[:min(available, MAX_PROMOTIONS_PER_WRITE + 1)])
    if len(waiting) > MAX_PROMOTIONS_PER_WRITE:
        raise ValidationError("Zu viele Nachrückungen auf einmal. Bitte Kapazität schrittweise erhöhen.")
    for registration in waiting:
        registration.state = "confirmed"
        registration.generation += 1
        registration.save(update_fields=["state", "generation"])
        audit = _audit(event, actor, registration.member, "promoted", {
            "state": {"before": "waiting", "after": "confirmed"}, "automatic": True,
        })
        notice = notifications.notify_member(registration, audit, "event_promotion")
        if isinstance(notice, ManualNotice):
            _audit(event, actor, registration.member, "notice_created", {
                "notice_id": notice.pk, "kind": notice.kind, "state": {"before": None, "after": "pending"},
            })


@transaction.atomic
def create_event(request, *, title, starts_at, ends_at, audience, capacity,
                 reminder_enabled=False, reminder_hours=None):
    role_admin.lock_control()
    actor = _actor(request)
    if policy.object_scopes_request(request, PermissionCode.EVENTS_MANAGE, context=policy.AccessContext(
        user_id=actor.pk, active_membership=True, resource="events", object_allowed=True,
    )) is not None:
        raise PermissionDenied
    if timezone.is_naive(starts_at) or timezone.is_naive(ends_at):
        raise ValidationError("Terminzeiten müssen eine Zeitzone enthalten.")
    reminder_enabled, reminder_hours = _normalize_reminder(reminder_enabled, reminder_hours)
    event = Event(title=title.strip(), starts_at=starts_at, ends_at=ends_at,
                  audience=audience, capacity=capacity,
                  reminder_enabled=reminder_enabled, reminder_hours=reminder_hours)
    _manage(request, actor, event.pk)
    _audience(request, actor, event)
    event.full_clean()
    event.save()
    _audit(event, actor, None, "created", {
        "title": event.title, "starts_at": event.starts_at.isoformat(),
        "ends_at": event.ends_at.isoformat(), "audience": event.audience,
        "capacity": event.capacity, "published": False,
        "reminder": {"enabled": reminder_enabled, "hours": reminder_hours},
    })
    return event


@transaction.atomic
def publish_event(request, event_id):
    role_admin.lock_control()
    actor = _actor(request)
    event = _locked_event(event_id)
    _manage(request, actor, event.pk)
    _audience(request, actor, event)
    if event.cancelled or event.starts_at <= timezone.now():
        raise ValidationError("Vergangene oder abgesagte Termine können nicht veröffentlicht werden.")
    if not event.published:
        event.published = True
        event.save(update_fields=["published"])
        _audit(event, actor, None, "published", {"published": {"before": False, "after": True}})
    return event


@transaction.atomic
def set_reminder(request, event_id, *, enabled, hours=None):
    role_admin.lock_control()
    actor = _actor(request)
    event = _locked_event(event_id)
    _manage(request, actor, event.pk)
    _audience(request, actor, event)
    if event.cancelled or event.starts_at <= timezone.now():
        raise ValidationError("Für diesen Termin ist keine Erinnerung mehr möglich.")
    enabled, hours = _normalize_reminder(enabled, hours)
    if event.reminder_enabled == enabled and event.reminder_hours == hours:
        return event
    before = {"enabled": event.reminder_enabled, "hours": event.reminder_hours}
    event.reminder_enabled = enabled
    event.reminder_hours = hours
    event.reminder_version += 1
    event.save(update_fields=["reminder_enabled", "reminder_hours", "reminder_version"])
    _audit(event, actor, None, "reminder_changed", {
        "reminder": {"before": before, "after": {"enabled": enabled, "hours": hours},
                     "version": {"before": event.reminder_version - 1, "after": event.reminder_version}},
    })
    _supersede_notices(event, actor, kind="reminder")
    from notifications import inbox

    inbox.remove_event_reminders(event.pk)
    return event


@transaction.atomic
def set_capacity(request, event_id, capacity):
    role_admin.lock_control()
    actor = _actor(request)
    event = _locked_event(event_id)
    _manage(request, actor, event.pk)
    _audience(request, actor, event)
    _open(event)
    if type(capacity) is not int or capacity < 1:
        raise ValidationError("Die Kapazität muss mindestens 1 betragen.")
    if capacity != event.capacity:
        before = event.capacity
        event.capacity = capacity
        event.save(update_fields=["capacity"])
        _audit(event, actor, None, "capacity_changed", {"capacity": {"before": before, "after": capacity}})
        _promote(event, actor)
    return event


@transaction.atomic
def register_self(request, event_id):
    role_admin.lock_control()
    actor = _actor(request)
    member = Member.objects.select_for_update().filter(user_id=actor.pk).first()
    if not active_member(member, timezone.localdate()):
        raise PermissionDenied
    event = _locked_event(event_id)
    _audience(request, actor, event)
    _open(event)
    if member_rights_suspended(member):
        raise ValidationError(
            "Deine Mitgliedsrechte ruhen derzeit. Eine Anmeldung zu Veranstaltungen ist nicht möglich."
        )
    existing = Registration.objects.filter(event=event, member=member).first()
    if existing is not None and existing.state != "cancelled":
        return existing
    confirmed = _confirmed_count(event)
    state = "confirmed" if confirmed < event.capacity else "waiting"
    if existing:
        existing.state = state
        existing.created_at = timezone.now()
        existing.generation += 1
        existing.save(update_fields=["state", "created_at", "generation"])
        registration = existing
    else:
        registration = Registration.objects.create(event=event, member=member, state=state)
    audit = _audit(event, actor, member, "registered", {
        "state": {"before": "cancelled" if existing else None, "after": state},
    })
    from notifications import inbox

    inbox.notify_member(
        member,
        "event_registration_confirmed" if state == "confirmed" else "event_registration_waiting",
        target_id=str(event.pk), event_key=f"event-registration:{audit.pk}",
    )
    return registration


@transaction.atomic
def confirm_member(request, event_id, member_id, *, allow_overbooking=False):
    role_admin.lock_control()
    actor = _actor(request)
    member = Member.objects.select_for_update().filter(pk=member_id).first()
    _member_scope(request, member)
    if not active_member(member, timezone.localdate()):
        raise PermissionDenied
    event = _locked_event(event_id)
    _manage(request, actor, event.pk)
    _open(event)
    _audience(request, actor, event)
    if member_rights_suspended(member):
        raise ValidationError(
            "Die Mitgliedsrechte dieses Mitglieds ruhen derzeit. "
            "Eine Anmeldung oder Bestätigung zu Veranstaltungen ist nicht möglich."
        )
    registration = Registration.objects.filter(event=event, member=member).first()
    if registration and registration.state == "confirmed":
        return registration
    confirmed = _confirmed_count(event)
    overbooking = confirmed >= event.capacity
    if overbooking and allow_overbooking is not True:
        raise ValidationError("Der Termin ist voll. Überbuchung ausdrücklich bestätigen.")
    before = registration.state if registration else None
    if registration:
        registration.state = "confirmed"
        registration.generation += 1
        registration.save(update_fields=["state", "generation"])
    else:
        registration = Registration.objects.create(event=event, member=member, state="confirmed")
    audit = _audit(event, actor, member, "manual_confirmation", {
        "state": {"before": before, "after": "confirmed"},
        "overbooking": overbooking,
        "waitlist_override": before == "waiting",
        "confirmed_before": confirmed, "capacity": event.capacity,
    })
    notice = notifications.notify_member(registration, audit, "event_confirm")
    if isinstance(notice, ManualNotice):
        _audit(event, actor, member, "notice_created", {
            "notice_id": notice.pk, "kind": notice.kind, "state": {"before": None, "after": "pending"},
        })
    return registration


def _cancel(event, actor, registration, *, notify=False):
    if registration is None or registration.state == "cancelled":
        return registration
    before = registration.state
    _supersede_notices(event, actor, registration=registration)
    from notifications import inbox

    if registration.member.user_id:
        inbox.remove_event_reminders(event.pk, user_id=registration.member.user_id)
    registration.state = "cancelled"
    registration.generation += 1
    registration.save(update_fields=["state", "generation"])
    audit = _audit(event, actor, registration.member, "cancelled_registration", {
        "state": {"before": before, "after": "cancelled"},
    })
    if notify:
        notice = notifications.notify_member(registration, audit, "event_removed")
        if isinstance(notice, ManualNotice):
            _audit(event, actor, registration.member, "notice_created", {
                "notice_id": notice.pk, "kind": notice.kind, "state": {"before": None, "after": "pending"},
            })
    else:
        inbox.notify_member(
            registration.member, "event_registration_cancelled",
            target_id=str(event.pk), event_key=f"event-registration-cancelled:{audit.pk}",
        )
    if before == "confirmed":
        _promote(event, actor)
    return registration


@transaction.atomic
def cancel_self(request, event_id):
    role_admin.lock_control()
    actor = _actor(request)
    member = Member.objects.select_for_update().filter(user_id=actor.pk).first()
    if not active_member(member, timezone.localdate()):
        raise PermissionDenied
    event = _locked_event(event_id)
    _audience(request, actor, event)
    _open(event)
    return _cancel(event, actor, event.registrations.filter(member=member).first())


@transaction.atomic
def cancel_member(request, event_id, member_id):
    role_admin.lock_control()
    actor = _actor(request)
    member = Member.objects.select_for_update().filter(pk=member_id).first()
    _member_scope(request, member)
    event = _locked_event(event_id)
    _manage(request, actor, event.pk)
    _audience(request, actor, event)
    _open(event)
    registration = event.registrations.select_related("member").filter(member=member).first()
    return _cancel(event, actor, registration, notify=True)


@transaction.atomic
def confirm_guest(request, event_id, guest_id, name, *, allow_overbooking=False, email=None):
    role_admin.lock_control()
    actor = _actor(request)
    event = _locked_event(event_id)
    _manage(request, actor, event.pk)
    _open(event)
    _audience(request, actor, event)
    if not isinstance(guest_id, UUID) or not isinstance(name, str):
        raise ValidationError("Ungültige Gastdaten.")
    name = name.strip()
    if not name or len(name) > 200:
        raise ValidationError("Bitte einen gültigen Gastnamen eingeben.")
    email = _normalize_guest_email(email)
    existing = GuestRegistration.objects.filter(pk=guest_id).first()
    if existing:
        if existing.event_id != event.pk or existing.name != name:
            raise ValidationError("Diese Gastkennung wurde bereits verwendet.")
        if existing.state == "confirmed":
            return existing
        raise ValidationError("Für eine erneute Anmeldung bitte eine neue Gastkennung verwenden.")
    confirmed = _confirmed_count(event)
    overbooking = confirmed >= event.capacity
    if overbooking and allow_overbooking is not True:
        raise ValidationError("Der Termin ist voll. Überbuchung ausdrücklich bestätigen.")
    try:
        with transaction.atomic():
            guest = GuestRegistration.objects.create(id=guest_id, event=event, name=name, email=email,
                                                     state="confirmed")
    except IntegrityError:
        if GuestRegistration.objects.filter(pk=guest_id).exists():
            raise ValidationError("Diese Gastkennung wurde bereits verwendet.") from None
        raise
    audit = _audit(event, actor, None, "guest_confirmed", {
        "guest_id": str(guest.pk), "name": name, "state": {"before": None, "after": "confirmed"},
        "overbooking": overbooking, "confirmed_before": confirmed, "capacity": event.capacity,
        "email_recorded": email is not None,
    })
    notice, _ = notifications.notify_guest(guest, audit, "event_guest")
    _audit(event, actor, None, "notice_created", {
        "notice_id": notice.pk, "guest_id": str(guest.pk), "kind": notice.kind,
        "state": {"before": None, "after": "pending"},
    })
    return guest


@transaction.atomic
def cancel_guest(request, event_id, guest_id):
    role_admin.lock_control()
    actor = _actor(request)
    event = _locked_event(event_id)
    _manage(request, actor, event.pk)
    _open(event)
    _audience(request, actor, event)
    guest = event.guests.filter(pk=guest_id).first()
    if guest and guest.state == "confirmed":
        _supersede_notices(event, actor, guest=guest)
        guest.state = "cancelled"
        guest.save(update_fields=["state"])
        audit = _audit(event, actor, None, "guest_cancelled", {
            "guest_id": str(guest.pk), "name": guest.name,
            "state": {"before": "confirmed", "after": "cancelled"},
        })
        notice, _ = notifications.notify_guest(guest, audit, "event_guest_removed")
        _audit(event, actor, None, "notice_created", {
            "notice_id": notice.pk, "guest_id": str(guest.pk), "kind": notice.kind,
            "state": {"before": None, "after": "pending"},
        })
        _promote(event, actor)
    return guest


def _cancel_event_core(request, actor, event):
    """Lock, cancel, supersede and audit; return (audit, members_qs, guests_qs, total)."""
    _open(event)
    members_qs = event.registrations.filter(state__in=("confirmed", "waiting")).select_related(
        "member__user", "event",
    ).order_by("pk")
    guests_qs = event.guests.filter(state="confirmed").select_related("event").order_by("pk")
    total = members_qs.count() + guests_qs.count()
    event.cancelled = True
    event.save(update_fields=["cancelled"])
    audit = _audit(event, actor, None, "event_cancelled", {
        "cancelled": {"before": False, "after": True}, "recipient_count": total,
    })
    _supersede_notices(event, actor)
    from notifications import inbox

    inbox.remove_event_reminders(event.pk)
    return audit, members_qs, guests_qs, total


def _deliver_eager(actor, *, anchor, members, guests, kind):
    """Eagerly notify a small recipient set, falling back to a durable snapshot.

    If enqueueing fails midway, persist the remainder in the same transaction.
    """
    notice_kind = notifications.NOTICE_KIND[kind]
    members = list(members)
    guests = list(guests)
    for index, (registration, audit) in enumerate(members):
        try:
            notice, _ = notifications.deliver_recipient(registration, audit, kind)
        except QueueFull:
            notifications.snapshot_batch(
                actor, occasion=kind, anchor_event=anchor, members=members[index:], guests=guests,
            )
            return
        _audit(registration.event, actor, registration.member, "notice_created", {
            "notice_id": notice.pk, "kind": notice.kind,
            "state": {"before": None, "after": "pending"},
        })
    for guest, _ in guests:
        notice = ManualNotice.objects.create(event=guest.event, guest=guest, kind=notice_kind)
        _audit(guest.event, actor, None, "notice_created", {
            "notice_id": notice.pk, "guest_id": str(guest.pk), "kind": notice.kind,
            "state": {"before": None, "after": "pending"},
        })


def _deliver_cancellation(event, actor, audit, members_qs, guests_qs, total):
    """Eagerly notify up to the limit, otherwise persist a bounded durable snapshot."""
    if total > MAX_PROMOTIONS_PER_WRITE:
        notifications.snapshot_batch(
            actor, occasion="event_cancel", anchor_event=event,
            members=((registration, audit) for registration in members_qs.iterator()),
            guests=((guest, audit) for guest in guests_qs.iterator()),
        )
        return
    _deliver_eager(
        actor, anchor=event,
        members=((registration, audit) for registration in members_qs),
        guests=((guest, audit) for guest in guests_qs),
        kind="event_cancel",
    )


@transaction.atomic
def cancel_event(request, event_id):
    role_admin.lock_control()
    actor = _actor(request)
    event = _locked_event(event_id)
    _manage(request, actor, event.pk)
    _audience(request, actor, event)
    if event.cancelled:
        return event
    audit, members_qs, guests_qs, total = _cancel_event_core(request, actor, event)
    _deliver_cancellation(event, actor, audit, members_qs, guests_qs, total)
    return event


def _validate_delivery_date(notice, occurred_on):
    occasion_at = notice.occasion_at or notice.created_at
    if type(occurred_on) is not date or not timezone.localtime(occasion_at).date() <= occurred_on <= timezone.localdate():
        raise ValidationError("Bitte ein gültiges Zustelldatum zwischen Erstellung und heute angeben.")


def _require_current_reminder_preference(notice):
    if notice.kind != "reminder":
        return
    if notice.registration_id is None or not notification_preferences.optional_category_enabled(
        notice.registration.member, "events",
    ):
        raise ValidationError("Diese optionale Terminerinnerung ist nicht mehr aktiv.")


@transaction.atomic
def record_manual_notice(request, notice_id, *, method, note, occurred_on):
    role_admin.lock_control()
    actor = _actor(request)
    notice = ManualNotice.objects.select_related("event").filter(pk=notice_id).first()
    if notice is None:
        raise PermissionDenied
    event = _notice_event(request, actor, notice.event_id)
    job = OutboxMessage.objects.select_for_update().filter(pk=notice.mail_event).first() if notice.mail_event else None
    notice = ManualNotice.objects.select_for_update(of=("self",)).select_related(
        "registration__member__user",
    ).get(pk=notice.pk)
    _require_current_reminder_preference(notice)
    if notice.mail_state == "sent":
        raise ValidationError("Der Mailauftrag wurde bereits angenommen.")
    if job and job.state == "pending" and job.expires_at <= timezone.now():
        job.state = "expired"
        job.encrypted_payload = ""
        job.error_code = "expired"
        job.save(update_fields=["state", "encrypted_payload", "error_code", "updated_at"])
    if job and job.state in {"pending", "sending", "sent"}:
        raise ValidationError("Der Mailauftrag ist noch aktiv oder wurde bereits angenommen.")
    if notice.kind in {"promotion", "reminder"} and event.starts_at <= timezone.now():
        raise ValidationError("Dieser Hinweis ist nicht mehr aktuell.")
    if method not in {"personal", "post", "phone"} or not isinstance(note, str) or not note.strip() or len(note.strip()) > 300:
        raise ValidationError("Bitte Zustellweg und einen kurzen tatsächlichen Nachweis angeben.")
    _validate_delivery_date(notice, occurred_on)
    if notice.state == "done" and (notice.delivered_by_id, notice.method, notice.note, notice.occurred_on) == (
        actor.pk, method, note.strip(), occurred_on,
    ):
        return notice
    if notice.state != "pending":
        raise ValidationError("Dieser Zustellvorgang ist nicht mehr offen.")
    if job and job.state == "dead":
        # A dead connect job is still explicitly retryable; recording manual evidence
        # must atomically retire it so no later retry re-sends the message.
        job.state = "cancelled"
        job.error_code = "manual_delivery"
        job.encrypted_payload = ""
        job.save(update_fields=["state", "error_code", "encrypted_payload", "updated_at"])
    notice.state = "done"
    notice.delivered_by = actor
    notice.delivered_at = timezone.now()
    notice.occurred_on = occurred_on
    notice.method = method
    notice.note = note.strip()
    notice.save(update_fields=["state", "delivered_by", "delivered_at", "occurred_on", "method", "note"])
    _audit(event, actor, None, "notice_delivered", {
        "notice_id": notice.pk, "state": {"before": "pending", "after": "done"},
        "method": method, "note": notice.note, "occurred_on": occurred_on.isoformat(),
        "recorded_at": notice.delivered_at.isoformat(),
    })
    return notice


@dataclass(frozen=True)
class ManualNoticeCorrection:
    """Typed input for correcting a documented manual delivery.

    ``method``/``note``/``occurred_on`` carry the new evidence, ``reason`` the
    mandatory correction reason and ``expected_*`` the state loaded from the page
    used for fail-closed conflict detection.
    """

    method: str
    note: str
    occurred_on: date
    reason: str
    expected_method: str | None = None
    expected_note: str | None = None
    expected_occurred_on: date | None = None


@transaction.atomic
def correct_manual_notice(request, notice_id, correction):
    """Correct a documented manual delivery without losing prior audit evidence.

    ``correction`` is a :class:`ManualNoticeCorrection`; missing ``expected_*``
    values fail closed, and a concurrent correction that changed the notice in
    the meantime raises a conflict instead of silently overwriting the other
    actor's evidence.
    """
    role_admin.lock_control()
    actor = _actor(request)
    reference = ManualNotice.objects.select_related("event").filter(pk=notice_id).first()
    if reference is None:
        raise PermissionDenied
    event = _notice_event(request, actor, reference.event_id)
    notice = ManualNotice.objects.select_for_update().get(pk=reference.pk)
    if notice.state != "done":
        raise ValidationError("Nur dokumentierte Zustellnachweise können korrigiert werden.")
    method = correction.method
    note = correction.note
    occurred_on = correction.occurred_on
    reason = correction.reason
    expected = (correction.expected_method, correction.expected_note, correction.expected_occurred_on)
    if None in expected:
        raise ValidationError("Bitte den zuletzt angezeigten Nachweisstand übermitteln (Formular neu laden).")
    if method not in {"personal", "post", "phone"}:
        raise ValidationError("Bitte einen zulässigen Zustellweg angeben.")
    if not isinstance(note, str) or not note.strip() or len(note.strip()) > 300:
        raise ValidationError("Bitte einen kurzen tatsächlichen Nachweis angeben.")
    if not isinstance(reason, str) or not reason.strip() or len(reason.strip()) > 300:
        raise ValidationError("Bitte einen Grund für die Korrektur angeben.")
    note = note.strip()
    reason = reason.strip()
    _validate_delivery_date(notice, occurred_on)
    current = (notice.method, notice.note, notice.occurred_on)
    target = (method, note, occurred_on)
    if current not in (target, expected):
        raise ValidationError("Der Zustellnachweis wurde inzwischen geändert. Bitte neu laden und erneut prüfen.")
    changes = _notice_changes(notice, method, note, occurred_on)
    if not changes:
        previous = EventAudit.objects.filter(
            event=event, action="notice_corrected", details__notice_id=notice.pk,
        ).order_by("-pk").first()
        if previous is not None and previous.details.get("reason") == reason:
            return notice
        raise ValidationError("Die Angaben entsprechen bereits dem dokumentierten Nachweis.")
    notice.method = method
    notice.note = note
    notice.occurred_on = occurred_on
    notice.save(update_fields=["method", "note", "occurred_on"])
    _audit(event, actor, None, "notice_corrected", {
        "notice_id": notice.pk, "changes": changes, "reason": reason,
        "recorded_at": timezone.now().isoformat(),
    })
    return notice


def _notice_changes(notice, method, note, occurred_on):
    changes = {}
    if notice.method != method:
        changes["method"] = {"before": notice.method, "after": method}
    if notice.note != note:
        changes["note"] = {"before": notice.note, "after": note}
    if notice.occurred_on != occurred_on:
        changes["occurred_on"] = {
            "before": notice.occurred_on.isoformat() if notice.occurred_on else None,
            "after": occurred_on.isoformat(),
        }
    return changes
