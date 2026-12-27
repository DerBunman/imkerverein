"""Manual equipment notice completion operations (#78/#88)."""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from accounts import role_admin
from notifications.models import OutboxMessage

from . import notifications
from .models import EquipmentNotice
from .services_common import (
    MAX_TEXT_LENGTH,
    _actor,
    _audit,
    _check_loan_revision,
    _check_revision,
    _member_scope,
    _require_loan_notice_manage,
    _require_reservation_manage,
)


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
