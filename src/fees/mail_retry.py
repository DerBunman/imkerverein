"""One audited retry of a known pre-send connection failure."""

from cryptography.fernet import InvalidToken
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from members import member_admin
from notifications import mail, outbox
from notifications.models import OutboxMessage

from . import catalog, corrections, manual_delivery, notices
from .models import FeeAudit

AUDIT_KIND = {"assessment": "assessment-mail", "annual_decision": "annual-decision-mail"}


def retryable(job, kind):
    return bool(
        job and job.kind == kind and job.state == "dead" and job.error_code == "connect"
        and job.manual_retries == 0 and job.expires_at > timezone.now() and job.encrypted_payload
    )


def audit_rows(item, kind):
    return FeeAudit.objects.filter(
        target_kind=AUDIT_KIND[kind], target_id=item.pk, action="mail-retry",
    ).select_related("actor").order_by("-pk")


def projection(item, kind):
    allowed = (
        mail.transport_ready() and item.mail_event is not None and not manual_delivery.active(item).exists()
        and OutboxMessage.objects.filter(
            pk=item.mail_event, kind=kind, state="dead", error_code="connect",
            manual_retries=0, expires_at__gt=timezone.now(),
        ).exclude(encrypted_payload="").exists()
    )
    return {
        "retry_allowed": allowed,
        "retry_history": list(audit_rows(item, kind)[:5]),
        "retry_event": item.mail_event,
    }


@sensitive_variables()
@transaction.atomic
def retry(request, kind, key, *, event, reason):
    actor = catalog.locked_actor(request, permission=corrections.ADJUST)
    item = manual_delivery.rows_for(kind).select_related("assessment__member").filter(pk=key).first()
    if item is None:
        raise PermissionDenied
    member = item.assessment.member
    if not (member_admin.allowed(request, member, member_admin.READ)
            or member_admin.allowed(request, member, member_admin.MANAGE)):
        raise PermissionDenied
    reason = catalog.required_reason(reason)
    if event != item.mail_event:
        raise ValidationError("Mailauftrag inzwischen geändert. Bitte neu laden.")
    # Same lock order as external dispatch and outbox maintenance.
    job = OutboxMessage.objects.select_for_update().filter(pk=event).first()
    item = manual_delivery.rows_for(kind).select_for_update().get(pk=key)
    if item.mail_event != event:
        raise ValidationError("Mailauftrag inzwischen geändert. Bitte neu laden.")
    existing = audit_rows(item, kind).filter(before__event=str(event)).first()
    if existing:
        if existing.actor_id == actor.pk and existing.reason == reason:
            return existing
        raise ValidationError("Wiederholung bereits dokumentiert.")
    if manual_delivery.active(item).exists() or not retryable(job, kind) or not mail.transport_ready():
        raise ValidationError("Mailauftrag nicht sicher wiederholbar. Bitte externen Versand prüfen.")
    try:
        payload = outbox.decode(job)
        if (payload["notice_id"] != item.pk or "user_id" not in payload
                or not notices.delivery_allowed(payload)):
            raise ValidationError("Empfänger oder Vorgang inzwischen geändert.")
        mail.message_for(kind, payload["recipients"], payload["context"], reply_to=payload["reply_to"])
    except (InvalidToken, KeyError, TypeError, ValueError, ValidationError) as error:
        raise ValidationError("Mailauftrag oder Empfänger nicht mehr gültig. Bitte externen Versand prüfen.") from error
    before = {"event": str(event), "state": job.state, "error": job.error_code,
              "attempts": job.attempts, "manual_retries": job.manual_retries}
    outbox.retry_dead(event)
    return FeeAudit.objects.create(
        target_kind=AUDIT_KIND[kind], target_id=item.pk, action="mail-retry",
        before=before, after={"event": str(event), "state": "pending", "manual_retries": 1},
        reason=reason, actor=actor,
    )
