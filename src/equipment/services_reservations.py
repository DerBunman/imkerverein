"""Equipment reservation and reservation-extension operations (#78)."""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from accounts import role_admin
from members.models import Member
from members.selectors import active_member

from . import access, notifications
from .models import EquipmentAsset, Loan, Reservation, ReservationExtension
from .services_common import (
    MAX_TEXT_LENGTH,
    _actor,
    _audit,
    _check_duration,
    _check_revision,
    _member_scope,
    _require_member_eligible,
    _require_reservation_manage,
    _validated_fields,
)


def _service_module():
    from . import services

    return services


def _require_eligible(reservation):
    _require_member_eligible(reservation.member)
    if reservation.asset.status != "available":
        raise ValidationError("Dieses Gerät ist derzeit nicht verfügbar.")


def _require_unused_reservation(reservation):
    if Loan.objects.filter(reservation_id=reservation.pk).exists():
        raise ValidationError("Diese Reservierung wurde bereits in eine Ausleihe übernommen.")


def _check_extension(reservation):
    _require_unused_reservation(reservation)
    if reservation.status != "confirmed":
        raise ValidationError("Nur bestätigte Reservierungen können verlängert werden.")
    if reservation.ends_at <= timezone.now():
        raise ValidationError("Eine abgelaufene Reservierung kann nicht verlängert werden.")
    _require_eligible(reservation)


def _validate_interval(starts_at, ends_at):
    if starts_at is None or ends_at is None or timezone.is_naive(starts_at) or timezone.is_naive(ends_at):
        raise ValidationError("Bitte gültige Zeitangaben mit Zeitzone übermitteln.")
    if starts_at <= timezone.now():
        raise ValidationError("Der Beginn muss in der Zukunft liegen.")
    if ends_at <= starts_at:
        raise ValidationError("Das Ende muss nach dem Beginn liegen.")


def _supersede_extensions(reservation, actor):
    reservation.notices.filter(state="pending").update(state="superseded")
    for extension in reservation.extensions.filter(status="requested"):
        extension.status = "superseded"
        extension.save(update_fields=["status"])
        _audit(actor, "extension_superseded", {"extension_id": str(extension.pk)}, target=reservation)


@transaction.atomic
def request_reservation(request, *, asset_id, starts_at, ends_at):
    """Ordinary member self-service request for a concrete asset and period."""
    role_admin.lock_control()
    actor = _actor(request)
    member = Member.objects.select_for_update().filter(user_id=actor.pk).first()
    if member is None or not active_member(member, timezone.localdate()):
        raise PermissionDenied
    _require_member_eligible(member)
    asset = EquipmentAsset.objects.select_for_update().select_related("equipment_type").filter(pk=asset_id).first()
    if asset is None:
        raise PermissionDenied
    _validate_interval(starts_at, ends_at)
    if asset.status != "available":
        raise ValidationError("Dieses Gerät ist derzeit nicht verfügbar.")
    _check_duration(asset, starts_at, ends_at)
    reservation = Reservation(
        asset=asset, member=member, starts_at=starts_at, ends_at=ends_at,
        status="requested", source="member", requested_by=actor,
    )
    reservation.full_clean()
    reservation.save()
    _audit(actor, "reservation_requested", {
        "asset": str(asset.pk), "starts_at": starts_at.isoformat(), "ends_at": ends_at.isoformat(),
        "source": "member",
    }, target=reservation)
    return reservation


@transaction.atomic
def create_offline_reservation(request, *, asset_id, member_id, starts_at, ends_at):
    """Steward records a request for an (offline) member within both scopes."""
    role_admin.lock_control()
    actor = _actor(request)
    asset = EquipmentAsset.objects.select_for_update().select_related("equipment_type").filter(pk=asset_id).first()
    if asset is None or not access.can_manage_reservations_for(request, actor, asset):
        raise PermissionDenied
    member = Member.objects.select_for_update().filter(pk=member_id).first()
    _member_scope(request, member)
    _require_member_eligible(member)
    _validate_interval(starts_at, ends_at)
    if asset.status != "available":
        raise ValidationError("Dieses Gerät ist derzeit nicht verfügbar.")
    _check_duration(asset, starts_at, ends_at)
    reservation = Reservation(
        asset=asset, member=member, starts_at=starts_at, ends_at=ends_at,
        status="requested", source="steward", requested_by=actor,
    )
    reservation.full_clean()
    reservation.save()
    _audit(actor, "reservation_recorded", {
        "asset": str(asset.pk), "member": str(member.pk), "starts_at": starts_at.isoformat(),
        "ends_at": ends_at.isoformat(), "source": "steward",
    }, target=reservation)
    return reservation


@transaction.atomic
def confirm_reservation(request, reservation_id, *, expected):
    role_admin.lock_control()
    actor = _actor(request)
    reservation = (
        Reservation.objects.select_for_update().select_related("asset", "asset__equipment_type", "member")
        .filter(pk=reservation_id).first()
    )
    if reservation is None:
        raise PermissionDenied
    _require_reservation_manage(request, actor, reservation.asset)
    _member_scope(request, reservation.member)
    _check_revision(reservation, expected)
    if reservation.status != "requested":
        raise ValidationError("Diese Anfrage ist nicht mehr offen.")
    asset = reservation.asset
    _validate_interval(reservation.starts_at, reservation.ends_at)
    _require_eligible(reservation)
    _check_duration(asset, reservation.starts_at, reservation.ends_at)
    if _service_module().has_confirmed_overlap(
        asset, reservation.starts_at, reservation.ends_at, exclude=reservation.pk,
    ):
        raise ValidationError("Der Zeitraum ist inzwischen belegt.")
    reservation.status = "confirmed"
    reservation.decided_by = actor
    reservation.decided_at = timezone.now()
    reservation.decision_reason = ""
    reservation.revision += 1
    try:
        with transaction.atomic():
            reservation.save(update_fields=["status", "decided_by", "decided_at",
                                            "decision_reason", "revision", "updated_at"])
    except IntegrityError:
        raise ValidationError("Der Zeitraum ist inzwischen belegt.") from None
    audit = _audit(actor, "reservation_confirmed", {
        "state": {"before": "requested", "after": "confirmed"},
    }, target=reservation)
    notice = notifications.notify_member(reservation, audit, "reservation_confirmed")
    _audit(actor, "notice_created", {
        "notice_id": str(notice.pk), "recipient_kind": notice.recipient_kind,
        "mail": notice.mail_event is not None,
    }, target=reservation)
    return reservation


@transaction.atomic
def reject_reservation(request, reservation_id, *, reason, expected):
    role_admin.lock_control()
    actor = _actor(request)
    reservation = (
        Reservation.objects.select_for_update().select_related("asset", "asset__equipment_type", "member")
        .filter(pk=reservation_id).first()
    )
    if reservation is None:
        raise PermissionDenied
    _require_reservation_manage(request, actor, reservation.asset)
    _member_scope(request, reservation.member)
    _check_revision(reservation, expected)
    if reservation.status != "requested":
        raise ValidationError("Diese Anfrage ist nicht mehr offen.")
    reason = (reason or "").strip()
    if not reason or len(reason) > MAX_TEXT_LENGTH:
        raise ValidationError("Bitte einen Ablehnungsgrund angeben.")
    reservation.status = "rejected"
    reservation.decision_reason = reason
    reservation.decided_by = actor
    reservation.decided_at = timezone.now()
    reservation.revision += 1
    reservation.save(update_fields=["status", "decision_reason", "decided_by", "decided_at",
                                    "revision", "updated_at"])
    audit = _audit(actor, "reservation_rejected", {
        "state": {"before": "requested", "after": "rejected"}, "reason": reason,
    }, target=reservation)
    notice = notifications.notify_member(reservation, audit, "reservation_rejected")
    _audit(actor, "notice_created", {
        "notice_id": str(notice.pk), "recipient_kind": notice.recipient_kind,
        "mail": notice.mail_event is not None,
    }, target=reservation)
    return reservation


@transaction.atomic
def cancel_own_reservation(request, reservation_id, *, expected):
    """Member cancels their own open reservation before start."""
    role_admin.lock_control()
    actor = _actor(request)
    member = Member.objects.select_for_update().filter(user_id=actor.pk).first()
    if member is None or not active_member(member, timezone.localdate()):
        raise PermissionDenied
    reservation = (
        Reservation.objects.select_for_update().select_related("asset").filter(
            pk=reservation_id, member=member,
        ).first()
    )
    if reservation is None:
        raise PermissionDenied
    _check_revision(reservation, expected)
    _require_unused_reservation(reservation)
    if reservation.status not in ("requested", "confirmed"):
        raise ValidationError("Diese Reservierung kann nicht mehr storniert werden.")
    if reservation.starts_at <= timezone.now():
        raise ValidationError("Eine begonnene Reservierung kann nicht mehr storniert werden.")
    before = reservation.status
    _supersede_extensions(reservation, actor)
    reservation.status = "cancelled"
    reservation.cancelled_by = actor
    reservation.cancelled_at = timezone.now()
    reservation.cancellation_reason = ""
    reservation.revision += 1
    reservation.save(update_fields=["status", "cancelled_by", "cancelled_at", "cancellation_reason",
                                    "revision", "updated_at"])
    audit = _audit(actor, "reservation_cancelled", {
        "state": {"before": before, "after": "cancelled"}, "source": "member",
    }, target=reservation)
    from notifications import inbox

    inbox.notify_member(
        member, "equipment_reservation_cancelled", target_id=str(reservation.pk),
        event_key=f"equipment-reservation-cancelled:{audit.pk}",
    )
    if before == "confirmed":
        notice = notifications.steward_cancellation_notice(reservation, audit)
        _audit(actor, "notice_created", {
            "notice_id": str(notice.pk), "recipient_kind": "steward",
        }, target=reservation)
    return reservation


@transaction.atomic
def cancel_reservation(request, reservation_id, *, reason, expected):
    """Steward cancels an open reservation within asset and member scope."""
    role_admin.lock_control()
    actor = _actor(request)
    reservation = (
        Reservation.objects.select_for_update().select_related("asset", "asset__equipment_type", "member")
        .filter(pk=reservation_id).first()
    )
    if reservation is None:
        raise PermissionDenied
    _require_reservation_manage(request, actor, reservation.asset)
    _member_scope(request, reservation.member)
    _check_revision(reservation, expected)
    _require_unused_reservation(reservation)
    if reservation.status not in ("requested", "confirmed"):
        raise ValidationError("Diese Reservierung kann nicht mehr storniert werden.")
    if reservation.starts_at <= timezone.now():
        raise ValidationError("Eine begonnene Reservierung kann nicht mehr storniert werden.")
    reason = (reason or "").strip()
    if not reason or len(reason) > MAX_TEXT_LENGTH:
        raise ValidationError("Bitte einen Stornierungsgrund angeben.")
    before = reservation.status
    _supersede_extensions(reservation, actor)
    reservation.status = "cancelled"
    reservation.cancelled_by = actor
    reservation.cancelled_at = timezone.now()
    reservation.cancellation_reason = reason
    reservation.revision += 1
    reservation.save(update_fields=["status", "cancelled_by", "cancelled_at", "cancellation_reason",
                                    "revision", "updated_at"])
    audit = _audit(actor, "reservation_cancelled", {
        "state": {"before": before, "after": "cancelled"}, "source": "steward", "reason": reason,
    }, target=reservation)
    if before == "confirmed":
        notice = notifications.notify_member(reservation, audit, "reservation_cancelled")
        _audit(actor, "notice_created", {
            "notice_id": str(notice.pk), "recipient_kind": notice.recipient_kind,
            "mail": notice.mail_event is not None,
        }, target=reservation)
    else:
        from notifications import inbox

        inbox.notify_member(
            reservation.member, "equipment_reservation_cancelled",
            target_id=str(reservation.pk),
            event_key=f"equipment-reservation-cancelled:{audit.pk}",
        )
    return reservation


@transaction.atomic
def request_extension(request, reservation_id, **fields):
    """Member requests an extension on their own confirmed reservation, or a steward in scope."""
    fields = _validated_fields(fields, ("proposed_end", "expected"), ("steward",))
    steward = fields.get("steward", False)
    if type(steward) is not bool:
        raise ValidationError("Ungültige Eingaben.")
    role_admin.lock_control()
    actor = _actor(request)
    reservation = (
        Reservation.objects.select_for_update().select_related("asset", "asset__equipment_type", "member")
        .filter(pk=reservation_id).first()
    )
    if reservation is None:
        raise PermissionDenied
    if steward:
        _require_reservation_manage(request, actor, reservation.asset)
        _member_scope(request, reservation.member)
    elif reservation.member.user_id != actor.pk or not active_member(reservation.member, timezone.localdate()):
        raise PermissionDenied
    _check_revision(reservation, fields["expected"])
    _check_extension(reservation)
    proposed_end = fields["proposed_end"]
    if timezone.is_naive(proposed_end):
        raise ValidationError("Bitte eine gültige Zeitangabe übermitteln.")
    if proposed_end <= reservation.ends_at:
        raise ValidationError("Das vorgeschlagene Ende muss nach dem aktuellen Ende liegen.")
    _check_duration(reservation.asset, reservation.starts_at, proposed_end)
    extension = ReservationExtension(reservation=reservation, proposed_end=proposed_end, requested_by=actor)
    try:
        with transaction.atomic():
            extension.full_clean()
            extension.save()
    except IntegrityError:
        raise ValidationError("Es ist bereits eine offene Verlängerungsanfrage vorhanden.") from None
    reservation.revision += 1
    reservation.save(update_fields=["revision", "updated_at"])
    _audit(actor, "extension_requested", {
        "extension_id": str(extension.pk), "source": "steward" if steward else "member",
        "proposed_end": proposed_end.isoformat(), "current_end": reservation.ends_at.isoformat(),
    }, target=reservation)
    return extension


def _approve_extension(actor, reservation, extension):
    _check_extension(reservation)
    asset = reservation.asset
    proposed_end = extension.proposed_end
    if proposed_end <= reservation.ends_at:
        raise ValidationError("Das vorgeschlagene Ende muss nach dem aktuellen Ende liegen.")
    _check_duration(asset, reservation.starts_at, proposed_end)
    if _service_module().has_confirmed_overlap(
        asset, reservation.starts_at, proposed_end, exclude=reservation.pk,
    ):
        raise ValidationError("Der verlängerte Zeitraum ist inzwischen belegt.")
    before_end = reservation.ends_at
    reservation.ends_at = proposed_end
    reservation.revision += 1
    try:
        with transaction.atomic():
            reservation.save(update_fields=["ends_at", "revision", "updated_at"])
    except IntegrityError:
        raise ValidationError("Der verlängerte Zeitraum ist inzwischen belegt.") from None
    extension.status = "approved"
    extension.decided_by = actor
    extension.decided_at = timezone.now()
    extension.decision_reason = ""
    extension.save(update_fields=["status", "decided_by", "decided_at", "decision_reason"])
    audit = _audit(actor, "extension_approved", {
        "extension_id": str(extension.pk),
        "changes": {"ends_at": {"before": before_end.isoformat(), "after": proposed_end.isoformat()}},
    }, target=reservation)
    return notifications.notify_member(reservation, audit, "extension_approved", extension=extension)


def _reject_extension(actor, reservation, extension, reason):
    reason = (reason or "").strip()
    if not reason or len(reason) > MAX_TEXT_LENGTH:
        raise ValidationError("Bitte einen Ablehnungsgrund angeben.")
    reservation.revision += 1
    reservation.save(update_fields=["revision", "updated_at"])
    extension.status = "rejected"
    extension.decision_reason = reason
    extension.decided_by = actor
    extension.decided_at = timezone.now()
    extension.save(update_fields=["status", "decision_reason", "decided_by", "decided_at"])
    audit = _audit(actor, "extension_rejected", {
        "extension_id": str(extension.pk), "proposed_end": extension.proposed_end.isoformat(),
        "reason": reason,
    }, target=reservation)
    return notifications.notify_member(reservation, audit, "extension_rejected", extension=extension)


@transaction.atomic
def decide_extension(request, extension_id, **fields):
    fields = _validated_fields(fields, ("reservation_id", "approve", "reason", "expected"))
    role_admin.lock_control()
    actor = _actor(request)
    extension = ReservationExtension.objects.select_for_update().filter(
        pk=extension_id, reservation_id=fields["reservation_id"],
    ).first()
    if extension is None:
        raise PermissionDenied
    reservation = (
        Reservation.objects.select_for_update().select_related("asset", "asset__equipment_type", "member")
        .filter(pk=extension.reservation_id).first()
    )
    _require_reservation_manage(request, actor, reservation.asset)
    _member_scope(request, reservation.member)
    _check_revision(reservation, fields["expected"])
    _require_unused_reservation(reservation)
    approve = fields["approve"]
    if type(approve) is not bool:
        raise ValidationError("Bitte eine gültige Entscheidung auswählen.")
    if extension.status != "requested":
        raise ValidationError("Diese Verlängerungsanfrage ist nicht mehr offen.")
    if approve:
        notice = _approve_extension(actor, reservation, extension)
    else:
        notice = _reject_extension(actor, reservation, extension, fields["reason"])
    _audit(actor, "notice_created", {
        "notice_id": str(notice.pk), "recipient_kind": notice.recipient_kind,
        "mail": notice.mail_event is not None,
    }, target=reservation)
    return extension
