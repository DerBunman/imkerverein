"""Equipment loan issuance, return and loan-extension operations (#87)."""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from accounts import role_admin
from members.models import Member
from members.selectors import active_member

from . import notifications
from .models import EquipmentAsset, EquipmentNotice, Loan, LoanExtension, Reservation
from .selectors import confirmation_conflicts, confirmed_overlaps
from .services_common import (
    MAX_TEXT_LENGTH,
    _actor,
    _audit,
    _check_duration,
    _check_loan_revision,
    _clean_loan_text,
    _load_loan_for_update,
    _loan_event,
    _member_scope,
    _require_issue,
    _require_member_eligible,
    _require_return,
    _validated_fields,
)
from .services_transfers import _close_open_transfers, _invalidate_open_transfers_for_due_change


def _loan_duration_start(loan):
    return loan.reservation.starts_at if loan.reservation_id else loan.issued_at


def _validated_due_at(value, *, after):
    if value is None or timezone.is_naive(value):
        raise ValidationError("Bitte ein gültiges Fälligkeitsdatum mit Zeitzone angeben.")
    if value <= after:
        raise ValidationError("Die Fälligkeit muss in der Zukunft liegen.")
    return value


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
