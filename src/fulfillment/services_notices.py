"""Pickup notice closing and manual notice completion transactions."""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from notifications.models import OutboxMessage

from . import access
from .models import OrderNotice
from .services_common import (
    MAX_TEXT,
    _as_uuid,
    _clean_text,
    _lock_actor,
    _member_details,
    _order_audit,
)

# --- Order notice closing -----------------------------------------------------

NOTICE_CLOSE_REASONS = {
    "order_cancelled": ("Bestellung storniert", "order_cancelled", "order_cancelled"),
    "pickup_completed": ("Abholung abgeschlossen", "pickup_completed", "pickup_completed"),
    "shortfall": ("Fehlmenge ausgeglichen", "shortfall", "shortfall"),
}


def close_order_notices_locked(order, actor, reason):
    """Close pending pickup notices/jobs when the order is cancelled or fully picked up."""
    if reason not in NOTICE_CLOSE_REASONS:
        raise ValidationError("Ungültiger Abschlussgrund für die Abholmitteilung.")
    label, error_code, close_reason = NOTICE_CLOSE_REASONS[reason]
    candidates = list(
        OrderNotice.objects.filter(order=order, state="pending").values("pk", "mail_event"),
    )
    event_ids = sorted(
        {row["mail_event"] for row in candidates if row["mail_event"] is not None}, key=str,
    )
    # Unified lock order: OutboxMessage first, then OrderNotice (matches retention/maintain).
    locked_jobs = (
        {job.pk: job for job in OutboxMessage.objects.select_for_update().filter(
            pk__in=event_ids,
        ).order_by("pk")}
        if event_ids else {}
    )
    notices = list(
        OrderNotice.objects.select_for_update().filter(order=order, state="pending").order_by("pk"),
    )
    now = timezone.now()
    closed = []
    for notice in notices:
        job_state = ""
        if notice.mail_event:
            job = locked_jobs.get(notice.mail_event)
            if job is not None:
                if job.state in {"pending", "dead", "sending"}:
                    job.state = "cancelled"
                    job.error_code = error_code
                    job.encrypted_payload = ""
                    job.lease_until = None
                    job.lease_token = None
                    job.save(update_fields=[
                        "state", "error_code", "encrypted_payload", "lease_until",
                        "lease_token", "updated_at",
                    ])
                    notice.mail_state = "cancelled"
                    notice.mail_error = error_code
                elif job.state in {"sent", "expired", "uncertain", "cancelled"}:
                    notice.mail_state = job.state
                    notice.mail_error = job.error_code or notice.mail_error
                job_state = job.state
        previous_state, previous_mail_state = notice.state, notice.mail_state
        notice.state = "done"
        notice.completed_by = actor
        notice.completed_at = now
        notice.note = label
        notice.close_reason = close_reason
        notice.revision += 1
        notice.save(update_fields=[
            "state", "completed_by", "completed_at", "note", "revision", "mail_state",
            "mail_error", "close_reason",
        ])
        _order_audit(actor, "order_pickup_notice_closed", {
            "order_number": order.order_number, "campaign_title": order.campaign.title,
            "notice_id": str(notice.pk), "recipient_kind": notice.recipient_kind,
            "reason": reason, "reason_label": label,
            "previous_state": previous_state, "previous_mail_state": previous_mail_state,
            "job_state": job_state, "note": label,
            **_member_details(order.member), "actor_is_member": False,
        }, campaign=order.campaign, order=order)
        closed.append(notice)
    return closed

# --- Manual pickup notice completion -----------------------------------------


def _load_notice_locked(notice_id):
    key = _as_uuid(notice_id)
    if key is None:
        raise PermissionDenied
    event = OrderNotice.objects.filter(pk=key).values_list("mail_event", flat=True).first()
    job = OutboxMessage.objects.select_for_update().filter(pk=event).first() if event else None
    notice = (
        OrderNotice.objects.select_for_update(of=("self",))
        .select_related("order", "order__campaign", "order__member")
        .filter(pk=key)
        .first()
    )
    return notice, job


def _check_manual_job(job):
    if job is None:
        return ""
    if job.state in {"sending", "sent"} or job.kind != "order_pickup_ready":
        raise ValidationError("Der Mailauftrag ist noch aktiv oder wurde bereits angenommen.")
    if job.state in {"uncertain", "cancelled", "expired"}:
        return job.state
    if job.state == "pending" and job.expires_at > timezone.now():
        raise ValidationError("Der Mailauftrag ist noch aktiv.")
    if job.state in {"pending", "dead"}:
        job.state = "cancelled"
        job.error_code = "manual_delivery"
        job.encrypted_payload = ""
        job.save(update_fields=["state", "error_code", "encrypted_payload", "updated_at"])
        return "cancelled"
    return job.state


@transaction.atomic
def complete_manual_notice(request, notice_id, expected, note):
    actor = _lock_actor(request)
    notice, job = _load_notice_locked(notice_id)
    if notice is None:
        raise PermissionDenied
    access.require_campaign(request, actor, notice.order.campaign)
    access.require_member_scope(request, notice.order.member)
    if notice.state != "pending":
        raise ValidationError("Diese Mitteilungsaufgabe ist nicht mehr offen.")
    if type(expected) is not int or expected != notice.revision:
        raise ValidationError("Die Mitteilungsaufgabe wurde inzwischen geändert. Bitte neu laden.")
    note = _clean_text(note, MAX_TEXT, "Nachweis ist zu lang.")
    if not note:
        raise ValidationError("Bitte einen kurzen Nachweis angeben.")
    from . import selectors

    if not selectors.manual_order_notices().filter(pk=notice.pk).exists():
        raise ValidationError("Diese Mitteilungsaufgabe ist nicht mehr offen.")
    job_state = _check_manual_job(job)
    notice.state = "done"
    notice.completed_by = actor
    notice.completed_at = timezone.now()
    notice.note = note
    notice.close_reason = "manual"
    notice.revision += 1
    if job_state == "cancelled":
        notice.mail_state = "cancelled"
        notice.mail_error = "manual_delivery"
    notice.save(update_fields=[
        "state", "completed_by", "completed_at", "note", "revision", "mail_state",
        "mail_error", "close_reason",
    ])
    _order_audit(actor, "order_pickup_notice_handled", {
        "order_number": notice.order.order_number,
        "campaign_title": notice.order.campaign.title,
        "notice_id": str(notice.pk), "recipient_kind": notice.recipient_kind,
        "note": note, **_member_details(notice.order.member), "actor_is_member": False,
    }, campaign=notice.order.campaign, order=notice.order)
    return notice
