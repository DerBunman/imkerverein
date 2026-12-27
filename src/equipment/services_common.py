"""Shared transaction, authorization and audit helpers for equipment services (#78/#87)."""
from datetime import timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.utils import timezone

from accounts import mfa, role_admin
from members import member_admin

from . import access
from .eligibility import eligibility_reason, member_loans_eligible
from .models import EquipmentAsset, EquipmentAudit, EquipmentType, Loan, LoanEvent, Reservation
from .selectors import effective_max_loan_days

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


def _check_revision(reservation, expected):
    if type(expected) is not int or reservation.revision != expected:
        raise ValidationError("Die Reservierung wurde inzwischen geändert. Bitte neu laden.")


def _check_duration(asset, starts_at, ends_at):
    max_days = effective_max_loan_days(asset)
    if max_days is not None and (ends_at - starts_at) > timedelta(days=max_days):
        raise ValidationError(f"Die Höchstleihdauer beträgt {max_days} Tage.")


def _load_loan_for_update(loan_id):
    return (
        Loan.objects.select_for_update(of=("self",))
        .select_related("asset", "asset__equipment_type", "member", "reservation")
        .filter(pk=loan_id).first()
    )
