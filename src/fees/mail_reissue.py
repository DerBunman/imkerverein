"""Explicit, separately audited notification after human clarification."""

from django.core import signing
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from members import colony_reminders
from notifications import mail, outbox
from notifications.models import OutboxMessage

from . import catalog, mail_retry, manual_delivery, notices
from .models import FeeAudit

SALT = "fees.notice-reissue.v1"


def snapshot(item, job):
    member = item.assessment.member
    return {
        "recipient_binding": outbox.digest(f"{member.user_id}:{member.contact_email.strip().lower()}",
                                           "fee-reissue-recipient"),
        "event": str(item.mail_event) if item.mail_event else "",
        "state": job.state if job else item.mail_state,
        "at": (job.updated_at if job else item.mail_state_at).isoformat()
        if (job or item.mail_state_at) else "",
        "evidence": item.manual_deliveries.order_by("-pk").values_list("pk", flat=True).first() or 0,
    }


def eligible(item, kind, before):
    # Initial scheduling remains automatic; a new action requires a previous
    # mail event or a voided external dispatch. No ongoing job may be replaced.
    return (
        bool(before["event"] or before["evidence"])
        and before["state"] not in {"pending", "sending"}
        and not manual_delivery.active(item).exists()
        and mail.transport_ready()
        and colony_reminders.recipient_allowed(item.assessment.member)
        and (kind == "assessment" or notices.decision_rows().filter(pk=item.pk).exists())
    )


def projection(item, kind, actor):
    job = OutboxMessage.objects.filter(pk=item.mail_event).only("state", "updated_at").first()
    before = snapshot(item, job)
    allowed = eligible(item, kind, before)
    return {
        "reissue_allowed": allowed,
        "reissue_token": signing.dumps({"actor": str(actor.pk), "kind": kind, "key": item.pk,
                                       "before": before}, salt=SALT) if allowed else "",
        "reissue_history": FeeAudit.objects.filter(
            target_kind=mail_retry.AUDIT_KIND[kind], target_id=item.pk, action="mail-reissue",
        ).select_related("actor").order_by("-pk")[:10],
    }


@sensitive_variables()
@transaction.atomic
def reissue(request, kind, key, *, token, reason):
    actor, item, job = manual_delivery.locked_item(request, kind, key)
    reason = catalog.required_reason(reason)
    try:
        submitted = signing.loads(token, salt=SALT, max_age=1800)
    except signing.BadSignature as error:
        raise ValidationError("Bestätigung abgelaufen. Bitte neu laden.") from error
    before = snapshot(item, job)
    if submitted != {"actor": str(actor.pk), "kind": kind, "key": item.pk, "before": before}:
        raise ValidationError("Versandstatus inzwischen geändert. Bitte neu laden.")
    if not eligible(item, kind, before):
        raise ValidationError("Neue Benachrichtigung derzeit nicht möglich.")
    context = notices.context_for if kind == "assessment" else notices.decision_context
    if not notices.enqueue_notice(item, kind, context, replacement=True):
        raise ValidationError("Empfänger nicht berechtigt oder Mailwarteschlange ausgelastet.")
    # Retain previous terminal metadata, never restart or reuse its payload.
    if job:
        before.update(error=job.error_code, attempts=job.attempts)
        if job.encrypted_payload:
            job.encrypted_payload = ""
            job.save(update_fields=["encrypted_payload"])
    return FeeAudit.objects.create(
        target_kind=mail_retry.AUDIT_KIND[kind], target_id=item.pk, action="mail-reissue",
        before=before, after={"event": str(item.mail_event), "state": "pending", "at": timezone.now().isoformat()},
        actor=actor, reason=reason,
    )
