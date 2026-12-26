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
from .eligibility import eligibility_reason, member_loans_eligible
from .models import (
    EquipmentAsset,
    EquipmentAudit,
    EquipmentNotice,
    EquipmentType,
    Loan,
    LoanEvent,
    LoanExtension,
    LoanTransfer,
    Reservation,
    ReservationExtension,
)
from .selectors import (
    confirmation_conflicts,
    confirmed_overlaps,
    effective_max_loan_days,
    has_confirmed_overlap,
)

MAX_LOAN_DAYS = 3650
MAX_NUMBER_LENGTH = 120
MAX_TEXT_LENGTH = 300


def _validated_fields(fields, required, optional=()):
    names = set(required) | set(optional)
    if not set(required) <= set(fields) or not set(fields) <= names:
        raise ValidationError("Ungültige oder unvollständige Eingaben.")
    return fields


def _actor(request):
    if not role_admin.operations_enabled():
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


def _require_issue(request, actor, asset):
    if not access.can_issue_for(request, actor, asset):
        raise PermissionDenied


def _require_return(request, actor, asset):
    if not access.can_return_for(request, actor, asset):
        raise PermissionDenied


def _require_loan_notice_manage(request, actor, asset):
    if not access.can_manage_loan_notice_for(request, actor, asset):
        raise PermissionDenied


def _member_scope(request, member):
    if member is None or not (
        member_admin.allowed(request, member, member_admin.READ)
        or member_admin.allowed(request, member, member_admin.MANAGE)
    ):
        raise PermissionDenied


def _audit(actor, action, details, target=None, *, communicated_change=None, actor_member=None):
    details = dict(details or {})
    type_ = asset = reservation = loan = None
    if isinstance(target, Reservation):
        reservation = target
        asset_target = target.asset
    elif isinstance(target, Loan):
        loan = target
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
            revision=reservation.revision, member_id=str(reservation.member_id),
            member_name=reservation.member.display_name,
            starts_at=reservation.starts_at.isoformat(), effective_end=reservation.ends_at.isoformat(),
        )
    if loan:
        details.update(
            revision=loan.revision, member_id=str(loan.member_id),
            member_name=loan.member.display_name,
            issued_at=loan.issued_at.isoformat(), due_at=loan.due_at.isoformat(),
            returned_at=loan.returned_at.isoformat() if loan.returned_at else "",
        )
    # Store only a stable account ID for unrelated actors; borrower names
    # are rendered solely under current member and reservation/loan scopes.
    acting_member = actor_member if actor_member is not None else (
        reservation.member if reservation else (loan.member if loan else None)
    )
    if acting_member is not None and acting_member.user_id == actor.pk:
        details["actor_is_member"] = True
        details.setdefault("actor_member_id", str(acting_member.pk))
        details.setdefault("actor_member_name", acting_member.display_name)
    return EquipmentAudit.objects.create(
        actor=actor, action=action, details=details,
        equipment_type=type_, asset=asset, reservation=reservation, loan=loan,
        communicated_change=communicated_change,
    )


def _loan_event(actor, loan, action, details, *, actor_member=None):
    details = dict(details or {})
    details.setdefault("member_id", str(loan.member_id))
    details.setdefault("member_name", loan.member.display_name)
    acting_member = actor_member if actor_member is not None else loan.member
    if actor is not None and acting_member is not None and acting_member.user_id == actor.pk:
        details["actor_is_member"] = True
        details.setdefault("actor_member_id", str(acting_member.pk))
        details.setdefault("actor_member_name", acting_member.display_name)
    event = LoanEvent(loan=loan, actor=actor, action=action, details=details)
    event.full_clean()
    event.save()
    return event


def _check_loan_revision(loan, expected):
    if type(expected) is not int or loan.revision != expected:
        raise ValidationError("Die Ausleihe wurde inzwischen geändert. Bitte neu laden.")


def _clean_loan_text(value, max_length, message):
    value = (value or "").strip()
    if len(value) > max_length:
        raise ValidationError(message)
    return value


def _require_member_eligible(member):
    day = timezone.localdate()
    if not member_loans_eligible(member, day):
        raise ValidationError(
            eligibility_reason(member, day)
            or "Für dieses Mitglied ist die Geräteausleihe derzeit nicht freigegeben.",
        )


def _loan_duration_start(loan):
    return loan.reservation.starts_at if loan.reservation_id else loan.issued_at


def _validated_due_at(value, *, after):
    if value is None or timezone.is_naive(value):
        raise ValidationError("Bitte ein gültiges Fälligkeitsdatum mit Zeitzone angeben.")
    if value <= after:
        raise ValidationError("Die Fälligkeit muss in der Zukunft liegen.")
    return value


def _check_revision(reservation, expected):
    if type(expected) is not int or reservation.revision != expected:
        raise ValidationError("Die Reservierung wurde inzwischen geändert. Bitte neu laden.")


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


def _supersede_reservation_extensions(reservation, actor):
    superseded = False
    for extension in reservation.extensions.select_for_update().filter(status="requested"):
        extension.status = "superseded"
        extension.save(update_fields=["status"])
        _audit(actor, "extension_superseded", {"extension_id": str(extension.pk)}, target=reservation)
        superseded = True
    if superseded:
        reservation.revision += 1
        reservation.save(update_fields=["revision", "updated_at"])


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
    ), ("public_location",))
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
        public_location=(fields.get("public_location") or "").strip(),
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
        "storage_location": asset.storage_location, "public_location": asset.public_location,
        "status": asset.status, "condition": asset.condition, "max_loan_days": asset.max_loan_days,
    }, target=asset)
    return asset


@transaction.atomic
def update_asset(request, asset_id, **fields):
    fields = _validated_fields(fields, (
        "expected", "inventory_number", "description", "condition", "accessories",
        "storage_location", "max_loan_days",
    ), ("public_location",))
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
        "public_location": (
            fields["public_location"] if "public_location" in fields
            else asset.public_location
        ).strip(),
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


# --- Loans --------------------------------------------------------------------


def _issue_asset(request, actor, asset_id):
    asset = (
        EquipmentAsset.objects.select_for_update().select_related("equipment_type")
        .filter(pk=asset_id).first()
    )
    if asset is None:
        raise PermissionDenied
    _require_issue(request, actor, asset)
    return asset


def _issue_member(request, member_id):
    member = Member.objects.select_for_update().filter(pk=member_id).first()
    _member_scope(request, member)
    _require_member_eligible(member)
    return member


def _check_issue_available(asset, issued_at):
    if asset.status != "available":
        raise ValidationError("Dieses Gerät ist derzeit nicht verfügbar.")
    active_loan = Loan.objects.select_for_update().filter(asset=asset, status="active").first()
    if active_loan is None:
        return
    if active_loan.due_at < issued_at:
        raise ValidationError(
            "Dieses Gerät ist überfällig ausgegeben. Bitte zuerst die laufende Ausleihe "
            "zurücknehmen; eine bestätigte Folge-Reservierung bleibt bestehen."
        )
    raise ValidationError("Dieses Gerät ist bereits ausgegeben.")


def _issue_reservation(asset, member, reservation_id, issued_at, due_at):
    if reservation_id is None:
        return None
    reservation = (
        Reservation.objects.select_for_update().select_related("asset", "member")
        .filter(pk=reservation_id).first()
    )
    if (reservation is None or reservation.asset_id != asset.pk
            or reservation.member_id != member.pk):
        raise ValidationError("Die ausgewählte Reservierung passt nicht zu Gerät und Mitglied.")
    if reservation.status != "confirmed":
        raise ValidationError("Nur bestätigte Reservierungen können ausgegeben werden.")
    if reservation.ends_at <= issued_at:
        raise ValidationError("Die ausgewählte Reservierung ist bereits abgelaufen.")
    if due_at <= reservation.starts_at:
        raise ValidationError("Die Fälligkeit muss nach dem Beginn der Reservierung liegen.")
    if due_at > reservation.ends_at:
        raise ValidationError("Die Fälligkeit darf nicht nach dem Ende der Reservierung liegen.")
    if Loan.objects.filter(reservation=reservation).exists():
        raise ValidationError("Für diese Reservierung wurde bereits eine Ausleihe erfasst.")
    return reservation


def _issue_conflicts(asset, reservation, issued_at, due_at, confirm):
    conflicts = confirmation_conflicts(
        asset, issued_at, due_at,
        exclude_reservation_id=reservation.pk if reservation else None,
    )
    if conflicts["count"] and confirm is not True:
        raise ValidationError(
            "Das Gerät ist im Ausleihzeitraum bereits durch bestätigte Reservierungen belegt. "
            "Bitte den Reservierungskonflikt ausdrücklich bestätigen."
        )
    return conflicts


def _clean_loan_texts(values):
    return (
        _clean_loan_text(values.get("condition", ""), 300, "Die Zustandsangabe ist zu lang."),
        _clean_loan_text(values.get("accessories", ""), 1000, "Die Zubehörangabe ist zu lang."),
        _clean_loan_text(values.get("note", ""), MAX_TEXT_LENGTH, "Die Notiz ist zu lang."),
    )


def _save_issue_loan(spec):
    loan = Loan(**spec)
    try:
        with transaction.atomic():
            loan.full_clean()
            loan.save()
    except IntegrityError:
        raise ValidationError("Dieses Gerät ist bereits ausgegeben.") from None
    return loan


def _record_loan_decision(actor, loan, decision):
    _loan_event(actor, loan, decision["action"], decision["details"])
    audit = _audit(actor, decision["audit_action"], decision["audit_details"], target=loan)
    notice = notifications.notify_loan_member(
        loan, audit, decision["notice_kind"], extension=decision.get("extension"),
    )
    _audit(actor, "notice_created", {
        "notice_id": str(notice.pk), "recipient_kind": notice.recipient_kind,
        "mail": notice.mail_event is not None,
    }, target=loan)
    return audit


@transaction.atomic
def issue_loan(request, **fields):
    """Steward issues a concrete asset to a scoped member (with optional reservation)."""
    fields = _validated_fields(
        fields, ("asset_id", "member_id", "due_at"),
        ("reservation_id", "confirm_reservation_overlap", "condition", "accessories", "note"),
    )
    confirm = fields.get("confirm_reservation_overlap", False)
    if confirm not in (True, False):
        raise ValidationError("Ungültige Eingaben.")
    role_admin.lock_control()
    actor = _actor(request)
    asset = _issue_asset(request, actor, fields["asset_id"])
    member = _issue_member(request, fields["member_id"])
    issued_at = timezone.now()
    due_at = _validated_due_at(fields["due_at"], after=issued_at)
    _check_issue_available(asset, issued_at)
    reservation = _issue_reservation(asset, member, fields.get("reservation_id"), issued_at, due_at)
    if reservation is not None:
        _supersede_reservation_extensions(reservation, actor)
    _check_duration(asset, reservation.starts_at if reservation else issued_at, due_at)
    conflicts = _issue_conflicts(asset, reservation, issued_at, due_at, confirm)
    overlap_confirmed = bool(conflicts["count"] and confirm is True)
    condition, accessories, note = _clean_loan_texts(fields)
    loan = _save_issue_loan({
        "asset": asset, "member": member, "reservation": reservation, "status": "active",
        "issued_at": issued_at, "due_at": due_at, "issued_by": actor,
        "issue_condition": condition, "issue_accessories": accessories, "issue_note": note,
    })
    details = {
        "issued_at": issued_at.isoformat(), "due_at": due_at.isoformat(),
        "condition": condition, "accessories": accessories, "note": note,
        "reservation_id": str(reservation.pk) if reservation else "",
        "reservation_ends_at": reservation.ends_at.isoformat() if reservation else "",
        "reservation_overlap_confirmed": overlap_confirmed,
        "conflict_reservation_count": conflicts["count"],
        "conflicts_truncated": conflicts["truncated"],
    }
    _record_loan_decision(actor, loan, {
        "action": "issued", "details": details, "audit_action": "loan_issued",
        "audit_details": {
            **details,
            "conflict_reservation_ids": [str(row.pk) for row in conflicts["reservations"]],
        },
        "notice_kind": "loan_issued",
    })
    return loan


def _return_texts(fields):
    condition, accessories, note = _clean_loan_texts(fields)
    location = _clean_loan_text(fields.get("location", ""), 200, "Die Standortangabe ist zu lang.")
    return condition, accessories, note, location


def _update_asset_condition(asset, condition):
    if not condition or asset.condition == condition:
        return {}
    changes = {"condition": {"before": asset.condition, "after": condition}}
    asset.condition = condition
    asset.revision += 1
    asset.save(update_fields=["condition", "revision", "updated_at"])
    return changes


def _supersede_return_obligations(actor, loan):
    for extension in loan.extensions.select_for_update().filter(status="requested"):
        extension.status = "superseded"
        extension.revision += 1
        extension.save(update_fields=["status", "revision", "updated_at"])
        _loan_event(actor, loan, "extension_superseded", {"extension_id": str(extension.pk)})
    EquipmentNotice.objects.select_for_update().filter(
        loan=loan, kind__in=("loan_due_soon", "loan_overdue"), state="pending",
    ).update(state="superseded")


def _bump_loan_transfer_revision(loan, *, member_changed=False):
    loan.revision += 1
    fields = ["revision", "updated_at"]
    if member_changed:
        fields.append("member")
    loan.save(update_fields=fields)


def _load_transfer_for_update(transfer_id):
    return (
        LoanTransfer.objects.select_for_update()
        .select_related(
            "loan", "loan__asset", "loan__asset__equipment_type", "loan__member",
            "from_member", "to_member", "reported_by",
        )
        .filter(pk=transfer_id).first()
    )


def _require_transfer_steward(request, actor, asset, from_member, to_member):
    if not access.can_manage_loan_transfer_for(request, actor, asset):
        raise PermissionDenied
    _member_scope(request, from_member)
    if to_member is not None:
        _member_scope(request, to_member)


def _check_transfer_revision(transfer, expected):
    if type(expected) is not int or transfer.revision != expected:
        raise ValidationError("Die Weiterverleihung wurde inzwischen geändert. Bitte neu laden.")


def _require_active_transfer_loan(loan, transfer):
    if loan is None or loan.status != "active" or loan.member_id != transfer.from_member_id:
        raise ValidationError("Die Ausleihe hat sich inzwischen geändert. Bitte neu laden.")


def _check_transfer_loan_link(transfer, loan_id):
    if loan_id is not None and str(transfer.loan_id) != str(loan_id):
        raise PermissionDenied


def _check_transfer_due(transfer, loan):
    if transfer.due_at != loan.due_at:
        raise ValidationError(
            "Die Rückgabefrist der Ausleihe wurde inzwischen geändert. "
            "Bitte bestätigen oder entscheiden Sie auf Basis der aktuellen Frist neu.",
        )


def _ensure_no_open_transfer(loan):
    if LoanTransfer.objects.filter(loan=loan, status__in=("pending", "accepted")).exists():
        raise ValidationError("Für diese Ausleihe ist bereits eine offene Weiterverleihung vorhanden.")


def _save_transfer(transfer):
    try:
        with transaction.atomic():
            transfer.full_clean()
            transfer.save()
    except IntegrityError:
        raise ValidationError("Für diese Ausleihe ist bereits eine offene Weiterverleihung vorhanden.") from None
    return transfer


def _transfer_details(transfer, **extra):
    details = {
        "transfer_id": str(transfer.pk),
        "from_member_id": str(transfer.from_member_id),
        "from_member_name": transfer.from_member.display_name,
        "to_member_id": str(transfer.to_member_id),
        "to_member_name": transfer.to_member.display_name,
        "source": transfer.source,
        "note": transfer.note,
        "confirmed_offline": transfer.confirmed_offline,
        "confirmation_note": transfer.confirmation_note,
        "due_at": transfer.due_at.isoformat() if transfer.due_at else "",
    }
    details.update(extra)
    return details


def _invalidate_open_transfers_for_due_change(actor, loan, previous_due):
    """Reopening open transfer confirmations after the loan due date changes."""
    for transfer in LoanTransfer.objects.select_for_update().filter(
        loan=loan, status__in=("pending", "accepted"),
    ).select_related("from_member", "to_member", "reported_by", "loan"):
        was_accepted = transfer.status == "accepted"
        transfer.due_at = loan.due_at
        fields = ["due_at", "revision", "updated_at"]
        if was_accepted:
            transfer.status = "pending"
            transfer.confirmed_by = None
            transfer.confirmed_at = None
            transfer.confirmed_offline = False
            transfer.confirmation_note = ""
            fields += [
                "status", "confirmed_by", "confirmed_at", "confirmed_offline",
                "confirmation_note",
            ]
        transfer.revision += 1
        transfer.save(update_fields=fields)
        details = _transfer_details(
            transfer, previous_due_at=previous_due.isoformat(),
            invalidated_confirmation=was_accepted,
        )
        _audit(actor, "loan_transfer_due_changed", details, target=loan)


def _supersede_transfer_obligations(actor, loan):
    """End old-borrower extension/reminder obligations before member handover."""
    for extension in loan.extensions.select_for_update().filter(status="requested"):
        extension.status = "superseded"
        extension.revision += 1
        extension.save(update_fields=["status", "revision", "updated_at"])
        _loan_event(actor, loan, "extension_superseded", {"extension_id": str(extension.pk)})
    notices = list(EquipmentNotice.objects.select_for_update().filter(
        loan=loan, state="pending", recipient_kind="member",
    ))
    now = timezone.now()
    for notice in notices:
        if notice.mail_event:
            job = OutboxMessage.objects.select_for_update().filter(
                pk=notice.mail_event, state="pending",
            ).first()
            if job:
                job.state = "cancelled"
                job.error_code = "loan_unavailable"
                job.encrypted_payload = ""
                job.updated_at = now
                job.save(update_fields=["state", "error_code", "encrypted_payload", "updated_at"])
        notice.state = "superseded"
        notice.save(update_fields=["state"])


def _close_open_transfers(actor, loan):
    now = timezone.now()
    for transfer in LoanTransfer.objects.select_for_update().filter(
        loan=loan, status__in=("pending", "accepted"),
    ).select_related("from_member", "to_member", "loan"):
        transfer.status = "cancelled"
        transfer.cancelled_by = actor
        transfer.cancelled_at = now
        transfer.cancellation_reason = "Ausleihe zurückgegeben"
        transfer.revision += 1
        transfer.save(update_fields=[
            "status", "cancelled_by", "cancelled_at", "cancellation_reason",
            "revision", "updated_at",
        ])
        details = _transfer_details(
            transfer, reason=transfer.cancellation_reason, cancelled_at=now.isoformat(),
        )
        _loan_event(actor, loan, "transfer_cancelled", details)
        _audit(actor, "loan_transfer_cancelled", details, target=loan)


@transaction.atomic
def return_loan(request, loan_id, **fields):
    """Steward documents the complete return of an active loan in both scopes."""
    fields = _validated_fields(fields, ("expected",), ("condition", "accessories", "note", "location"))
    role_admin.lock_control()
    actor = _actor(request)
    loan = (
        Loan.objects.select_for_update(of=("self",))
        .select_related("asset", "asset__equipment_type", "member", "reservation")
        .filter(pk=loan_id).first()
    )
    if loan is None:
        raise PermissionDenied
    _require_return(request, actor, loan.asset)
    _member_scope(request, loan.member)
    _check_loan_revision(loan, fields["expected"])
    if loan.status != "active":
        raise ValidationError("Diese Ausleihe wurde bereits zurückgegeben.")
    condition, accessories, note, location = _return_texts(fields)
    returned_at = timezone.now()
    asset = (
        EquipmentAsset.objects.select_for_update().select_related("equipment_type")
        .filter(pk=loan.asset_id).first()
    )
    changes = _update_asset_condition(asset, condition)
    _close_open_transfers(actor, loan)
    _supersede_return_obligations(actor, loan)
    loan.status = "returned"
    loan.returned_at = returned_at
    loan.returned_by = actor
    loan.return_condition = condition
    loan.return_accessories = accessories
    loan.return_note = note
    loan.return_location = location
    loan.revision += 1
    loan.full_clean()
    loan.save(update_fields=[
        "status", "returned_at", "returned_by", "return_condition", "return_accessories",
        "return_note", "return_location", "revision", "updated_at",
    ])
    details = {
        "returned_at": returned_at.isoformat(), "due_at": loan.due_at.isoformat(),
        "condition": condition, "accessories": accessories, "note": note, "location": location,
        "overdue": returned_at > loan.due_at,
    }
    _record_loan_decision(actor, loan, {
        "action": "returned", "details": details, "audit_action": "loan_returned",
        "audit_details": {**details, "changes": changes}, "notice_kind": "loan_returned",
    })
    return loan


def _require_loan_extension_base(loan):
    if loan.status != "active":
        raise ValidationError("Nur aktive Ausleihen können verlängert werden.")
    if loan.asset.status != "available":
        raise ValidationError("Dieses Gerät ist derzeit nicht verfügbar.")
    _require_member_eligible(loan.member)


def _checked_extension_proposal(loan, proposed):
    if proposed is None or timezone.is_naive(proposed):
        raise ValidationError("Bitte eine gültige Zeitangabe übermitteln.")
    if proposed <= loan.due_at:
        raise ValidationError("Das neue Fälligkeitsdatum muss nach dem aktuellen Fälligkeitsdatum liegen.")
    if proposed <= timezone.now():
        raise ValidationError("Das neue Fälligkeitsdatum muss in der Zukunft liegen.")
    _check_duration(loan.asset, _loan_duration_start(loan), proposed)
    return proposed


def _load_loan_for_update(loan_id):
    return (
        Loan.objects.select_for_update(of=("self",))
        .select_related("asset", "asset__equipment_type", "member", "reservation")
        .filter(pk=loan_id).first()
    )


@transaction.atomic
def request_loan_extension(request, loan_id, **fields):
    """Member requests an extension of their active loan, or a steward in scope."""
    fields = _validated_fields(fields, ("proposed_due_at", "expected"), ("steward",))
    steward = fields.get("steward", False)
    if type(steward) is not bool:
        raise ValidationError("Ungültige Eingaben.")
    role_admin.lock_control()
    actor = _actor(request)
    loan = _load_loan_for_update(loan_id)
    if loan is None:
        raise PermissionDenied
    if steward:
        _require_issue(request, actor, loan.asset)
        _member_scope(request, loan.member)
    elif loan.member.user_id != actor.pk or not active_member(loan.member, timezone.localdate()):
        raise PermissionDenied
    _check_loan_revision(loan, fields["expected"])
    _require_loan_extension_base(loan)
    proposed = _checked_extension_proposal(loan, fields["proposed_due_at"])
    if LoanExtension.objects.filter(loan=loan, status="requested").exists():
        raise ValidationError("Es ist bereits eine offene Verlängerungsanfrage vorhanden.")
    extension = LoanExtension(loan=loan, proposed_due_at=proposed, requested_by=actor)
    try:
        with transaction.atomic():
            extension.full_clean()
            extension.save()
    except (IntegrityError, ValidationError):
        raise ValidationError("Es ist bereits eine offene Verlängerungsanfrage vorhanden.") from None
    loan.revision += 1
    loan.save(update_fields=["revision", "updated_at"])
    current_due = loan.due_at.isoformat()
    details = {
        "extension_id": str(extension.pk), "source": "steward" if steward else "member",
        "proposed_due_at": proposed.isoformat(), "current_due_at": current_due,
    }
    _loan_event(actor, loan, "extension_requested", details)
    _audit(actor, "loan_extension_requested", details, target=loan)
    return extension


def _approve_loan_extension(actor, loan, extension):
    _require_loan_extension_base(loan)
    proposed = _checked_extension_proposal(loan, extension.proposed_due_at)
    if confirmed_overlaps(
        loan.asset, timezone.now(), proposed,
        exclude_reservation_id=loan.reservation_id,
    ).exists():
        raise ValidationError("Der verlängerte Zeitraum überschneidet sich mit einer bestätigten Reservierung.")
    before_due = loan.due_at
    loan.due_at = proposed
    loan.revision += 1
    loan.save(update_fields=["due_at", "revision", "updated_at"])
    extension.status = "approved"
    extension.decided_by = actor
    extension.decided_at = timezone.now()
    extension.decision_reason = ""
    extension.revision += 1
    extension.save(update_fields=[
        "status", "decided_by", "decided_at", "decision_reason", "revision", "updated_at",
    ])
    EquipmentNotice.objects.select_for_update().filter(
        loan=loan, kind__in=("loan_due_soon", "loan_overdue"), state="pending",
    ).update(state="superseded")
    _invalidate_open_transfers_for_due_change(actor, loan, before_due)
    details = {
        "extension_id": str(extension.pk),
        "changes": {"due_at": {"before": before_due.isoformat(), "after": proposed.isoformat()}},
    }
    _record_loan_decision(actor, loan, {
        "action": "extension_approved", "details": details,
        "audit_action": "loan_extension_approved", "audit_details": details,
        "notice_kind": "loan_extension_approved", "extension": extension,
    })
    return extension


def _reject_loan_extension(actor, loan, extension, reason):
    reason = (reason or "").strip()
    if not reason or len(reason) > MAX_TEXT_LENGTH:
        raise ValidationError("Bitte einen Ablehnungsgrund angeben.")
    loan.revision += 1
    loan.save(update_fields=["revision", "updated_at"])
    extension.status = "rejected"
    extension.decision_reason = reason
    extension.decided_by = actor
    extension.decided_at = timezone.now()
    extension.revision += 1
    extension.save(update_fields=[
        "status", "decision_reason", "decided_by", "decided_at", "revision", "updated_at",
    ])
    details = {
        "extension_id": str(extension.pk), "proposed_due_at": extension.proposed_due_at.isoformat(),
        "reason": reason,
    }
    _record_loan_decision(actor, loan, {
        "action": "extension_rejected", "details": details,
        "audit_action": "loan_extension_rejected", "audit_details": details,
        "notice_kind": "loan_extension_rejected", "extension": extension,
    })
    return extension


@transaction.atomic
def decide_loan_extension(request, extension_id, **fields):
    fields = _validated_fields(fields, ("loan_id", "approve", "reason", "expected"))
    role_admin.lock_control()
    actor = _actor(request)
    extension = LoanExtension.objects.select_for_update().filter(
        pk=extension_id, loan_id=fields["loan_id"],
    ).first()
    if extension is None:
        raise PermissionDenied
    loan = _load_loan_for_update(extension.loan_id)
    if loan is None:
        raise PermissionDenied
    _require_issue(request, actor, loan.asset)
    _member_scope(request, loan.member)
    _check_loan_revision(loan, fields["expected"])
    approve = fields["approve"]
    if type(approve) is not bool:
        raise ValidationError("Bitte eine gültige Entscheidung auswählen.")
    if extension.status != "requested":
        raise ValidationError("Diese Verlängerungsanfrage ist nicht mehr offen.")
    if approve:
        _approve_loan_extension(actor, loan, extension)
    else:
        _reject_loan_extension(actor, loan, extension, fields["reason"])
    return extension


# --- Member-to-member transfers ------------------------------------------------


@transaction.atomic
def report_loan_transfer(request, loan_id, *, to_member_id, expected, note=""):
    """Current borrower reports a member-to-member transfer via the website."""
    role_admin.lock_control()
    actor = _actor(request)
    loan = _load_loan_for_update(loan_id)
    if loan is None:
        raise PermissionDenied
    if loan.member.user_id != actor.pk or not active_member(loan.member, timezone.localdate()):
        raise PermissionDenied
    _check_loan_revision(loan, expected)
    if loan.status != "active":
        raise ValidationError("Nur aktive Ausleihen können weiterverliehen werden.")
    _require_member_eligible(loan.member)
    to_member = Member.objects.select_for_update().filter(pk=to_member_id).first()
    if to_member is None:
        raise ValidationError("Bitte ein gültiges Zielmitglied auswählen.")
    if to_member.pk == loan.member_id:
        raise ValidationError("Die Weiterverleihung an sich selbst ist nicht möglich.")
    _require_member_eligible(to_member)
    note = _clean_loan_text(note, MAX_TEXT_LENGTH, "Die Notiz ist zu lang.")
    _ensure_no_open_transfer(loan)
    transfer = _save_transfer(LoanTransfer(
        loan=loan, from_member=loan.member, to_member=to_member, due_at=loan.due_at,
        status="pending", source="web", reported_by=actor, note=note,
    ))
    _bump_loan_transfer_revision(loan)
    details = _transfer_details(transfer)
    _loan_event(actor, loan, "transfer_reported", details, actor_member=loan.member)
    _audit(actor, "loan_transfer_reported", details, target=loan, actor_member=loan.member)
    return transfer


@transaction.atomic
def record_phone_loan_transfer(request, loan_id, *, to_member_id, expected, note=""):
    """Steward records a telephone transfer report; target and steward confirm."""
    role_admin.lock_control()
    actor = _actor(request)
    loan = _load_loan_for_update(loan_id)
    if loan is None:
        raise PermissionDenied
    to_member = Member.objects.select_for_update().filter(pk=to_member_id).first()
    if to_member is None:
        raise ValidationError("Bitte ein gültiges Zielmitglied auswählen.")
    _require_transfer_steward(request, actor, loan.asset, loan.member, to_member)
    _check_loan_revision(loan, expected)
    if loan.status != "active":
        raise ValidationError("Nur aktive Ausleihen können weiterverliehen werden.")
    if to_member.pk == loan.member_id:
        raise ValidationError("Die Weiterverleihung an sich selbst ist nicht möglich.")
    _require_member_eligible(to_member)
    note = _clean_loan_text(note, MAX_TEXT_LENGTH, "Die Notiz ist zu lang.")
    _ensure_no_open_transfer(loan)
    transfer = _save_transfer(LoanTransfer(
        loan=loan, from_member=loan.member, to_member=to_member, due_at=loan.due_at,
        status="pending", source="phone", reported_by=actor, note=note,
    ))
    _bump_loan_transfer_revision(loan)
    details = _transfer_details(transfer, source="phone")
    _loan_event(actor, loan, "transfer_phone_recorded", details)
    _audit(actor, "loan_transfer_phone_recorded", details, target=loan)
    return transfer


@transaction.atomic
def accept_loan_transfer(request, transfer_id, *, expected, loan_id=None):
    """Target member confirms acceptance; responsibility still stays with old member."""
    role_admin.lock_control()
    actor = _actor(request)
    transfer = _load_transfer_for_update(transfer_id)
    if transfer is None:
        raise PermissionDenied
    _check_transfer_loan_link(transfer, loan_id)
    if transfer.to_member.user_id != actor.pk or not active_member(transfer.to_member, timezone.localdate()):
        raise PermissionDenied
    _check_transfer_revision(transfer, expected)
    if transfer.status != "pending":
        raise ValidationError("Diese Weiterverleihung ist nicht mehr offen.")
    loan = _load_loan_for_update(transfer.loan_id)
    _require_active_transfer_loan(loan, transfer)
    _check_transfer_due(transfer, loan)
    _require_member_eligible(transfer.to_member)
    now = timezone.now()
    transfer.status = "accepted"
    transfer.confirmed_by = actor
    transfer.confirmed_at = now
    transfer.revision += 1
    transfer.save(update_fields=[
        "status", "confirmed_by", "confirmed_at", "revision", "updated_at",
    ])
    _bump_loan_transfer_revision(loan)
    details = _transfer_details(transfer, confirmed_at=now.isoformat())
    _loan_event(actor, loan, "transfer_accepted", details, actor_member=transfer.to_member)
    _audit(actor, "loan_transfer_accepted", details, target=loan, actor_member=transfer.to_member)
    return transfer


@transaction.atomic
def confirm_loan_transfer_offline(request, transfer_id, *, expected, note, loan_id=None):
    """Steward documents a declared takeover replacing the target confirmation.

    This step only reaches ``accepted``. The separate steward decision remains
    required before responsibility moves from the previous borrower.
    """
    role_admin.lock_control()
    actor = _actor(request)
    transfer = _load_transfer_for_update(transfer_id)
    if transfer is None:
        raise PermissionDenied
    _check_transfer_loan_link(transfer, loan_id)
    loan = _load_loan_for_update(transfer.loan_id)
    if loan is None:
        raise PermissionDenied
    _require_transfer_steward(
        request, actor, loan.asset, transfer.from_member, transfer.to_member,
    )
    _check_transfer_revision(transfer, expected)
    if transfer.status != "pending":
        raise ValidationError("Diese Weiterverleihung ist nicht mehr offen.")
    _require_active_transfer_loan(loan, transfer)
    _check_transfer_due(transfer, loan)
    _require_member_eligible(transfer.to_member)
    note = _clean_loan_text(note, MAX_TEXT_LENGTH, "Der Nachweis ist zu lang.")
    if not note:
        raise ValidationError("Bitte einen Nachweis für die Übernahme dokumentieren.")
    now = timezone.now()
    transfer.status = "accepted"
    transfer.confirmed_by = actor
    transfer.confirmed_at = now
    transfer.confirmed_offline = True
    transfer.confirmation_note = note
    transfer.revision += 1
    transfer.save(update_fields=[
        "status", "confirmed_by", "confirmed_at", "confirmed_offline", "confirmation_note",
        "revision", "updated_at",
    ])
    _bump_loan_transfer_revision(loan)
    details = _transfer_details(
        transfer, confirmed_at=now.isoformat(), confirmed_offline=True,
        confirmation_note=note, confirmed_via="steward_offline",
    )
    _loan_event(actor, loan, "transfer_offline_confirmed", details)
    _audit(actor, "loan_transfer_offline_confirmed", details, target=loan)
    return transfer


@transaction.atomic
def reject_loan_transfer_by_target(request, transfer_id, *, expected, reason="", loan_id=None):
    """Target member declines the transfer; responsibility stays with old member."""
    role_admin.lock_control()
    actor = _actor(request)
    transfer = _load_transfer_for_update(transfer_id)
    if transfer is None:
        raise PermissionDenied
    _check_transfer_loan_link(transfer, loan_id)
    if transfer.to_member.user_id != actor.pk or not active_member(transfer.to_member, timezone.localdate()):
        raise PermissionDenied
    _check_transfer_revision(transfer, expected)
    if transfer.status != "pending":
        raise ValidationError("Diese Weiterverleihung ist nicht mehr offen.")
    reason = _clean_loan_text(reason, MAX_TEXT_LENGTH, "Der Grund ist zu lang.")
    decision_reason = reason or "Vom neuen Ausleiher abgelehnt"
    loan = _load_loan_for_update(transfer.loan_id)
    _require_active_transfer_loan(loan, transfer)
    _require_member_eligible(transfer.to_member)
    now = timezone.now()
    transfer.status = "rejected"
    transfer.decided_by = actor
    transfer.decided_at = now
    transfer.decision_reason = decision_reason
    transfer.revision += 1
    transfer.save(update_fields=[
        "status", "decided_by", "decided_at", "decision_reason", "revision", "updated_at",
    ])
    _bump_loan_transfer_revision(loan)
    details = _transfer_details(
        transfer, reason=decision_reason, rejected_at=now.isoformat(),
        rejected_by="new_member",
    )
    _loan_event(actor, loan, "transfer_rejected", details, actor_member=transfer.to_member)
    _audit(actor, "loan_transfer_rejected", details, target=loan, actor_member=transfer.to_member)
    return transfer


@transaction.atomic
def decide_loan_transfer(request, transfer_id, *, approve, reason, expected, loan_id=None):
    """Steward approves or rejects a transfer in asset and both member scopes."""
    if type(approve) is not bool:
        raise ValidationError("Bitte eine gültige Entscheidung auswählen.")
    role_admin.lock_control()
    actor = _actor(request)
    transfer = _load_transfer_for_update(transfer_id)
    if transfer is None:
        raise PermissionDenied
    _check_transfer_loan_link(transfer, loan_id)
    loan = _load_loan_for_update(transfer.loan_id)
    if loan is None:
        raise PermissionDenied
    _require_transfer_steward(request, actor, loan.asset, transfer.from_member, transfer.to_member)
    _check_transfer_revision(transfer, expected)
    if transfer.status not in ("pending", "accepted"):
        raise ValidationError("Diese Weiterverleihung ist bereits entschieden.")
    _require_active_transfer_loan(loan, transfer)
    _check_transfer_due(transfer, loan)
    now = timezone.now()
    if approve:
        if transfer.status != "accepted":
            raise ValidationError("Der neue Ausleiher muss die Übernahme zuerst bestätigen.")
        _require_member_eligible(transfer.to_member)
        _supersede_transfer_obligations(actor, loan)
        loan.member = transfer.to_member
        _bump_loan_transfer_revision(loan, member_changed=True)
        transfer.status = "approved"
        transfer.decided_by = actor
        transfer.decided_at = now
        transfer.decision_reason = ""
        transfer.revision += 1
        transfer.save(update_fields=[
            "status", "decided_by", "decided_at", "decision_reason", "revision", "updated_at",
        ])
        details = _transfer_details(
            transfer, approved_at=now.isoformat(), due_at=loan.due_at.isoformat(),
        )
        _loan_event(actor, loan, "transfer_approved", details)
        _audit(actor, "loan_transfer_approved", details, target=loan)
        return transfer
    reason = _clean_loan_text(reason, MAX_TEXT_LENGTH, "Der Ablehnungsgrund ist zu lang.")
    if not reason:
        raise ValidationError("Bitte einen Ablehnungsgrund angeben.")
    transfer.status = "rejected"
    transfer.decided_by = actor
    transfer.decided_at = now
    transfer.decision_reason = reason
    transfer.revision += 1
    transfer.save(update_fields=[
        "status", "decided_by", "decided_at", "decision_reason", "revision", "updated_at",
    ])
    _bump_loan_transfer_revision(loan)
    details = _transfer_details(transfer, reason=reason, rejected_at=now.isoformat())
    _loan_event(actor, loan, "transfer_rejected", details)
    _audit(actor, "loan_transfer_rejected", details, target=loan)
    return transfer


@transaction.atomic
def cancel_loan_transfer(request, transfer_id, *, expected, reason=""):
    """Old borrower or steward cancels an open transfer without handover."""
    role_admin.lock_control()
    actor = _actor(request)
    transfer = _load_transfer_for_update(transfer_id)
    if transfer is None:
        raise PermissionDenied
    loan = _load_loan_for_update(transfer.loan_id)
    if loan is None:
        raise PermissionDenied
    member_cancel = (
        loan.member.user_id == actor.pk
        and active_member(loan.member, timezone.localdate())
    )
    if member_cancel:
        _require_member_eligible(loan.member)
    else:
        _require_transfer_steward(
            request, actor, loan.asset, transfer.from_member, transfer.to_member,
        )
    _check_transfer_revision(transfer, expected)
    if transfer.status not in ("pending", "accepted"):
        raise ValidationError("Diese Weiterverleihung ist nicht mehr offen.")
    _require_active_transfer_loan(loan, transfer)
    reason = _clean_loan_text(reason, MAX_TEXT_LENGTH, "Der Grund ist zu lang.")
    if not member_cancel and not reason:
        raise ValidationError("Bitte einen Grund für den Abbruch angeben.")
    now = timezone.now()
    transfer.status = "cancelled"
    transfer.cancelled_by = actor
    transfer.cancelled_at = now
    transfer.cancellation_reason = reason
    transfer.revision += 1
    transfer.save(update_fields=[
        "status", "cancelled_by", "cancelled_at", "cancellation_reason",
        "revision", "updated_at",
    ])
    _bump_loan_transfer_revision(loan)
    details = _transfer_details(transfer, reason=reason, cancelled_at=now.isoformat())
    actor_member = loan.member if member_cancel else None
    _loan_event(actor, loan, "transfer_cancelled", details, actor_member=actor_member)
    _audit(actor, "loan_transfer_cancelled", details, target=loan, actor_member=actor_member)
    return transfer


# --- Manual notices -----------------------------------------------------------


def _load_notice_for_update(notice_id):
    # Purge takes the outbox lock before updating the retained outcome.
    # Follow the same order, then re-read the notice under lock.
    event = EquipmentNotice.objects.filter(pk=notice_id).values_list("mail_event", flat=True).first()
    job = OutboxMessage.objects.select_for_update().filter(pk=event).first() if event else None
    notice = (
        EquipmentNotice.objects.select_for_update(of=("self",))
        .select_related(
            "reservation", "reservation__asset__equipment_type", "reservation__member",
            "loan", "loan__asset__equipment_type", "loan__member",
            "decision", "extension", "loan_extension",
        )
        .filter(pk=notice_id).first()
    )
    return event, job, notice


def _authorize_notice_completion(request, actor, notice, decision, expected):
    if notice.reservation_id:
        if (notice.decision_id is None or decision != notice.decision_id
                or notice.member_id != notice.reservation.member_id):
            raise PermissionDenied
        _require_reservation_manage(request, actor, notice.reservation.asset)
        _member_scope(request, notice.reservation.member)
        _check_revision(notice.reservation, expected)
        return
    if not notice.loan_id or notice.member_id != notice.loan.member_id:
        raise PermissionDenied
    if notice.decision_id is not None and decision != notice.decision_id:
        raise PermissionDenied
    if notice.decision_id is None and decision is not None:
        raise PermissionDenied
    _require_loan_notice_manage(request, actor, notice.loan.asset)
    _member_scope(request, notice.loan.member)
    _check_loan_revision(notice.loan, expected)


def _check_notice_current(notice, event):
    if ((notice.decision and notice.decision.details.get("revision") != notice.decision_revision)
            or notice.mail_event != event
            or not notifications.manual_notices().filter(pk=notice.pk).exists()):
        raise ValidationError("Diese Mitteilungsaufgabe ist nicht mehr offen.")


def _check_manual_job(job, expected_kind):
    if not job:
        return
    if job.state in {"sending", "sent"} or job.kind != expected_kind:
        raise ValidationError("Der Mailauftrag ist noch aktiv oder wurde bereits angenommen.")
    if job.state not in {"pending", "dead"}:
        return
    if job.state == "pending" and job.expires_at > timezone.now():
        raise ValidationError("Der Mailauftrag ist noch aktiv.")
    job.state = "cancelled"
    job.error_code = "manual_delivery"
    job.encrypted_payload = ""
    job.save(update_fields=["state", "error_code", "encrypted_payload", "updated_at"])


@transaction.atomic
def record_manual_notice(request, notice_id, *, note, decision=None, expected):
    role_admin.lock_control()
    actor = _actor(request)
    event, job, notice = _load_notice_for_update(notice_id)
    if notice is None:
        raise PermissionDenied
    _authorize_notice_completion(request, actor, notice, decision, expected)
    note = (note or "").strip()
    if not note or len(note) > MAX_TEXT_LENGTH:
        raise ValidationError("Bitte einen kurzen Nachweis angeben.")
    _check_notice_current(notice, event)
    _check_manual_job(job, notifications.mail_kind_for_notice(notice))
    notice.state = "done"
    notice.completed_by = actor
    notice.completed_at = timezone.now()
    notice.note = note
    notice.save(update_fields=["state", "completed_by", "completed_at", "note"])
    _audit(actor, "notice_completed", {
        "notice_id": str(notice.pk),
        "decision_id": str(notice.decision_id) if notice.decision_id else "",
        "recipient_kind": notice.recipient_kind, "note": note,
    }, target=notice.reservation or notice.loan)
    return notice
