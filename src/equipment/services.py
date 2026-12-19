"""Local-only transactional equipment operations (#78).

Every write is serialized under ``RoleControl`` and re-checks authorization,
object scope and revision inside the transaction. Concurrency is additionally
guarded by the PostgreSQL exclusion constraint: exactly one of several parallel
confirmations/approvals wins, the others fail cleanly as validation errors.
"""
from datetime import timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from accounts import mfa, role_admin
from members import member_admin
from members.models import Member
from members.selectors import active_member
from notifications.models import OutboxMessage

from . import access, notifications
from .eligibility import member_loans_eligible
from .models import (
    EquipmentAsset,
    EquipmentAudit,
    EquipmentNotice,
    EquipmentType,
    Reservation,
    ReservationExtension,
)
from .selectors import effective_max_loan_days, has_confirmed_overlap

MAX_LOAN_DAYS = 3650
MAX_NUMBER_LENGTH = 120
MAX_TEXT_LENGTH = 300


def _validated_fields(fields, required, optional=()):
    names = set(required) | set(optional)
    if not set(required) <= set(fields) or not set(fields) <= names:
        raise ValidationError("Ungültige oder unvollständige Eingaben.")
    return fields


def _actor(request):
    if not role_admin.local_enabled():
        raise PermissionDenied
    actor = mfa.current_account(request, lock=True)
    if actor is None or not role_admin.eligible_account(actor):
        raise PermissionDenied
    if mfa.requires_mfa(actor) and not mfa.verified_for(request, actor):
        raise PermissionDenied
    return actor


def _require_reservation_manage(request, actor, asset):
    if not access.can_manage_reservations_for(request, actor, asset):
        raise PermissionDenied


def _member_scope(request, member):
    if member is None or not (
        member_admin.allowed(request, member, member_admin.READ)
        or member_admin.allowed(request, member, member_admin.MANAGE)
    ):
        raise PermissionDenied


def _audit(actor, action, details, target=None, *, communicated_change=None):
    type_ = asset = reservation = None
    if isinstance(target, Reservation):
        reservation = target
        asset_target = target.asset
    else:
        asset_target = target if isinstance(target, EquipmentAsset) else None
        asset = asset_target
        type_ = target if isinstance(target, EquipmentType) else None
    if asset_target:
        details.update(type_name=asset_target.equipment_type.name,
                       inventory_number=asset_target.inventory_number)
    if type_:
        details["type_name"] = type_.name
    if reservation:
        details.update(
            revision=reservation.revision, member_name=reservation.member.display_name,
            starts_at=reservation.starts_at.isoformat(), effective_end=reservation.ends_at.isoformat(),
        )
    # Store only a stable account ID for unrelated actors; borrower names
    # are rendered solely under current member and reservation scopes.
    if reservation and reservation.member.user_id == actor.pk:
        details["actor_is_member"] = True
    return EquipmentAudit.objects.create(
        actor=actor, action=action, details=details,
        equipment_type=type_, asset=asset, reservation=reservation,
        communicated_change=communicated_change,
    )


def _check_revision(reservation, expected):
    if type(expected) is not int or reservation.revision != expected:
        raise ValidationError("Die Reservierung wurde inzwischen geändert. Bitte neu laden.")


def _require_eligible(reservation):
    if not member_loans_eligible(reservation.member, timezone.localdate()):
        raise ValidationError("Für dieses Mitglied ist die Geräteausleihe derzeit nicht freigegeben.")
    if reservation.asset.status != "available":
        raise ValidationError("Dieses Gerät ist derzeit nicht verfügbar.")


def _check_extension(reservation):
    if reservation.status != "confirmed":
        raise ValidationError("Nur bestätigte Reservierungen können verlängert werden.")
    if reservation.ends_at <= timezone.now():
        raise ValidationError("Eine abgelaufene Reservierung kann nicht verlängert werden.")
    _require_eligible(reservation)


def _validate_max_loan_days(value):
    if value is None or value == "":
        return None
    if type(value) is not int or not 1 <= value <= MAX_LOAN_DAYS:
        raise ValidationError("Die Höchstleihdauer muss zwischen 1 und 3650 Tagen liegen.")
    return value


def _checked_name(value, message):
    value = (value or "").strip()
    if not value or len(value) > MAX_NUMBER_LENGTH:
        raise ValidationError(message)
    return value


def _validate_interval(starts_at, ends_at):
    if starts_at is None or ends_at is None or timezone.is_naive(starts_at) or timezone.is_naive(ends_at):
        raise ValidationError("Bitte gültige Zeitangaben mit Zeitzone übermitteln.")
    if starts_at <= timezone.now():
        raise ValidationError("Der Beginn muss in der Zukunft liegen.")
    if ends_at <= starts_at:
        raise ValidationError("Das Ende muss nach dem Beginn liegen.")


def _check_duration(asset, starts_at, ends_at):
    max_days = effective_max_loan_days(asset)
    if max_days is not None and (ends_at - starts_at) > timedelta(days=max_days):
        raise ValidationError(f"Die Höchstleihdauer beträgt {max_days} Tage.")


def _supersede_extensions(reservation, actor):
    reservation.notices.filter(state="pending").update(state="superseded")
    for extension in reservation.extensions.filter(status="requested"):
        extension.status = "superseded"
        extension.save(update_fields=["status"])
        _audit(actor, "extension_superseded", {"extension_id": str(extension.pk)}, target=reservation)


# --- Inventory -----------------------------------------------------------------


@transaction.atomic
def create_type(request, *, name, description, max_loan_days):
    role_admin.lock_control()
    actor = _actor(request)
    if not access.global_inventory_for(request, actor):
        raise PermissionDenied
    name = _checked_name(name, "Bitte einen gültigen Namen angeben.")
    max_loan_days = _validate_max_loan_days(max_loan_days)
    type_ = EquipmentType(name=name, description=(description or "").strip(), max_loan_days=max_loan_days)
    try:
        with transaction.atomic():
            type_.full_clean()
            type_.save()
    except IntegrityError:
        raise ValidationError("Dieser Gerätetyp existiert bereits.") from None
    _audit(actor, "type_created", {
        "name": type_.name, "description": type_.description, "max_loan_days": type_.max_loan_days,
    }, target=type_)
    return type_


@transaction.atomic
def update_type(request, type_id, **fields):
    fields = _validated_fields(
        fields, ("expected", "name", "description", "max_loan_days"),
    )
    role_admin.lock_control()
    actor = _actor(request)
    type_ = EquipmentType.objects.select_for_update().filter(pk=type_id).first()
    if type_ is None or not access.can_manage_type_for(request, actor, type_):
        raise PermissionDenied
    if type_.revision != fields["expected"]:
        raise ValidationError("Der Datensatz wurde inzwischen geändert. Bitte neu laden.")
    name = _checked_name(fields["name"], "Bitte einen gültigen Namen angeben.")
    max_loan_days = _validate_max_loan_days(fields["max_loan_days"])
    description = (fields["description"] or "").strip()
    changes = {}
    if type_.name != name:
        changes["name"] = {"before": type_.name, "after": name}
    if type_.description != description:
        changes["description"] = {"before": type_.description, "after": description}
    if type_.max_loan_days != max_loan_days:
        changes["max_loan_days"] = {"before": type_.max_loan_days, "after": max_loan_days}
    if not changes:
        return type_
    type_.name = name
    type_.description = description
    type_.max_loan_days = max_loan_days
    type_.revision += 1
    try:
        with transaction.atomic():
            type_.full_clean()
            type_.save()
    except IntegrityError:
        raise ValidationError("Dieser Gerätetyp existiert bereits.") from None
    _audit(actor, "type_updated", {"changes": changes}, target=type_)
    return type_


@transaction.atomic
def create_asset(request, **fields):
    fields = _validated_fields(fields, (
        "equipment_type_id", "inventory_number", "description", "condition",
        "accessories", "storage_location", "max_loan_days",
    ))
    role_admin.lock_control()
    actor = _actor(request)
    type_ = EquipmentType.objects.select_for_update().filter(pk=fields["equipment_type_id"]).first()
    if type_ is None:
        raise PermissionDenied
    scope = access.object_scopes_for(request, actor, access.INVENTORY_MANAGE)
    if scope is not None and str(type_.pk) not in scope:
        raise PermissionDenied
    inventory_number = _checked_name(
        fields["inventory_number"], "Bitte eine gültige Inventarnummer angeben.",
    )
    max_loan_days = _validate_max_loan_days(fields["max_loan_days"])
    asset = EquipmentAsset(
        equipment_type=type_, inventory_number=inventory_number,
        description=(fields["description"] or "").strip(),
        condition=(fields["condition"] or "").strip(),
        accessories=(fields["accessories"] or "").strip(),
        storage_location=(fields["storage_location"] or "").strip(),
        max_loan_days=max_loan_days,
    )
    try:
        with transaction.atomic():
            asset.full_clean()
            asset.save()
    except IntegrityError:
        raise ValidationError("Diese Inventarnummer existiert bereits.") from None
    _audit(actor, "asset_created", {
        "type": str(type_.pk), "type_name": type_.name, "inventory_number": asset.inventory_number,
        "description": asset.description, "accessories": asset.accessories,
        "storage_location": asset.storage_location, "status": asset.status,
        "condition": asset.condition, "max_loan_days": asset.max_loan_days,
    }, target=asset)
    return asset


@transaction.atomic
def update_asset(request, asset_id, **fields):
    fields = _validated_fields(fields, (
        "expected", "inventory_number", "description", "condition", "accessories",
        "storage_location", "max_loan_days",
    ))
    role_admin.lock_control()
    actor = _actor(request)
    asset = EquipmentAsset.objects.select_for_update().select_related("equipment_type").filter(pk=asset_id).first()
    if asset is None or not access.can_manage_asset_for(request, actor, asset):
        raise PermissionDenied
    if asset.revision != fields["expected"]:
        raise ValidationError("Der Datensatz wurde inzwischen geändert. Bitte neu laden.")
    inventory_number = _checked_name(
        fields["inventory_number"], "Bitte eine gültige Inventarnummer angeben.",
    )
    max_loan_days = _validate_max_loan_days(fields["max_loan_days"])
    values = {
        "inventory_number": inventory_number,
        "description": (fields["description"] or "").strip(),
        "condition": (fields["condition"] or "").strip(),
        "accessories": (fields["accessories"] or "").strip(),
        "storage_location": (fields["storage_location"] or "").strip(),
        "max_loan_days": max_loan_days,
    }
    changes = {
        key: {"before": getattr(asset, key), "after": value}
        for key, value in values.items() if getattr(asset, key) != value
    }
    if not changes:
        return asset
    for key, value in values.items():
        setattr(asset, key, value)
    asset.revision += 1
    try:
        with transaction.atomic():
            asset.full_clean()
            asset.save()
    except IntegrityError:
        raise ValidationError("Diese Inventarnummer existiert bereits.") from None
    _audit(actor, "asset_updated", {"changes": changes}, target=asset)
    return asset


def _checked_status(asset, status, reason):
    if status not in ("available", "maintenance", "retired"):
        raise ValidationError("Ungültiger Gerätestatus.")
    if asset.status == "retired" and status != "retired":
        raise ValidationError("Ein ausgemustertes Gerät kann nicht wieder aktiviert werden.")
    reason = (reason or "").strip()
    if status in ("maintenance", "retired") and not reason:
        raise ValidationError("Bitte einen Grund für die Wartung bzw. Ausmusterung angeben.")
    return "" if status == "available" else reason


@transaction.atomic
def set_asset_status(request, asset_id, **fields):
    """Set maintenance/available/retired with reason and condition; retirement is final."""
    fields = _validated_fields(fields, ("expected", "status", "reason", "condition"))
    role_admin.lock_control()
    actor = _actor(request)
    asset = EquipmentAsset.objects.select_for_update().select_related("equipment_type").filter(pk=asset_id).first()
    if asset is None or not access.can_manage_asset_for(request, actor, asset):
        raise PermissionDenied
    if asset.revision != fields["expected"]:
        raise ValidationError("Der Datensatz wurde inzwischen geändert. Bitte neu laden.")
    status = fields["status"]
    reason = _checked_status(asset, status, fields["reason"])
    condition = (fields["condition"] or "").strip()
    changes = {}
    if asset.status != status:
        changes["status"] = {"before": asset.status, "after": status}
    if asset.status_reason != reason:
        changes["status_reason"] = {"before": asset.status_reason, "after": reason}
    if asset.condition != condition:
        changes["condition"] = {"before": asset.condition, "after": condition}
    if not changes:
        return asset
    asset.status = status
    asset.status_reason = reason
    asset.condition = condition
    asset.revision += 1
    asset.full_clean()
    asset.save()
    _audit(actor, "asset_status_changed", {"changes": changes}, target=asset)
    return asset


# --- Reservations -------------------------------------------------------------


@transaction.atomic
def record_inventory_communication(request, change_id, *, note):
    from .selectors import inventory_changes

    role_admin.lock_control()
    actor = _actor(request)
    change = inventory_changes().select_for_update().filter(pk=change_id).first()
    if change is None:
        raise PermissionDenied
    if change.asset_id:
        if not access.can_manage_asset_for(request, actor, change.asset):
            raise PermissionDenied
    elif not change.equipment_type_id or not access.can_manage_type_for(request, actor, change.equipment_type):
        raise PermissionDenied
    if EquipmentAudit.objects.filter(communicated_change=change).exists():
        raise ValidationError("Die Mitteilung wurde bereits dokumentiert.")
    if not note.strip() or len(note) > MAX_TEXT_LENGTH:
        raise ValidationError("Bitte einen kurzen Nachweis angeben.")
    return _audit(actor, "inventory_communicated", {"note": note.strip()},
                  target=change.asset or change.equipment_type, communicated_change=change)


@transaction.atomic
def request_reservation(request, *, asset_id, starts_at, ends_at):
    """Ordinary member self-service request for a concrete asset and period."""
    role_admin.lock_control()
    actor = _actor(request)
    member = Member.objects.select_for_update().filter(user_id=actor.pk).first()
    if member is None or not active_member(member, timezone.localdate()):
        raise PermissionDenied
    if not member_loans_eligible(member, timezone.localdate()):
        raise ValidationError("Dein Mitgliedschaftstyp ist derzeit nicht für die Geräteausleihe freigegeben.")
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
    if not member_loans_eligible(member, timezone.localdate()):
        raise ValidationError("Der Mitgliedschaftstyp ist derzeit nicht für die Geräteausleihe freigegeben.")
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
    if has_confirmed_overlap(asset, reservation.starts_at, reservation.ends_at, exclude=reservation.pk):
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
    return reservation


# --- Extensions ---------------------------------------------------------------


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
    if has_confirmed_overlap(asset, reservation.starts_at, proposed_end, exclude=reservation.pk):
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


# --- Manual notices -----------------------------------------------------------


@transaction.atomic
def record_manual_notice(request, notice_id, *, note, decision, expected):
    role_admin.lock_control()
    actor = _actor(request)
    # Purge takes the outbox lock before updating the retained outcome.
    # Follow the same order, then re-read the notice under lock.
    event = EquipmentNotice.objects.filter(pk=notice_id).values_list("mail_event", flat=True).first()
    job = OutboxMessage.objects.select_for_update().filter(pk=event).first() if event else None
    notice = (
        EquipmentNotice.objects.select_for_update()
        .select_related("reservation", "reservation__asset__equipment_type", "reservation__member", "decision")
        .filter(pk=notice_id, decision_id=decision).first()
    )
    if notice is None:
        raise PermissionDenied
    _require_reservation_manage(request, actor, notice.reservation.asset)
    _member_scope(request, notice.reservation.member)
    _check_revision(notice.reservation, expected)
    note = (note or "").strip()
    if not note or len(note) > MAX_TEXT_LENGTH:
        raise ValidationError("Bitte einen kurzen Nachweis angeben.")
    if (notice.decision.details.get("revision") != notice.decision_revision
            or notice.mail_event != event
            or not notifications.manual_notices().filter(pk=notice.pk).exists()):
        raise ValidationError("Diese Mitteilungsaufgabe ist nicht mehr offen.")
    if job and (job.state in {"sending", "sent"} or job.kind != notice.decision.action):
        raise ValidationError("Der Mailauftrag ist noch aktiv oder wurde bereits angenommen.")
    if job and job.state in {"pending", "dead"}:
        if job.state == "pending" and job.expires_at > timezone.now():
            raise ValidationError("Der Mailauftrag ist noch aktiv.")
        job.state = "cancelled"
        job.error_code = "manual_delivery"
        job.encrypted_payload = ""
        job.save(update_fields=["state", "error_code", "encrypted_payload", "updated_at"])
    notice.state = "done"
    notice.completed_by = actor
    notice.completed_at = timezone.now()
    notice.note = note
    notice.save(update_fields=["state", "completed_by", "completed_at", "note"])
    _audit(actor, "notice_completed", {
        "notice_id": str(notice.pk), "decision_id": str(notice.decision_id),
        "recipient_kind": notice.recipient_kind, "note": note,
    }, target=notice.reservation)
    return notice
