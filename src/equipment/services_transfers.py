"""Equipment member-to-member transfer operations and obligation helpers (#87/B06)."""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from accounts import role_admin
from members.models import Member
from members.selectors import active_member
from notifications.models import OutboxMessage

from . import access
from .models import EquipmentNotice, LoanTransfer
from .services_common import (
    MAX_TEXT_LENGTH,
    _actor,
    _audit,
    _check_loan_revision,
    _clean_loan_text,
    _load_loan_for_update,
    _loan_event,
    _member_scope,
    _require_member_eligible,
)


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
