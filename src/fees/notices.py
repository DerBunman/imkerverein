"""Durable assessment events, queued by the existing bounded local mail worker."""

from uuid import uuid4

from django.db import connection, transaction
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from accounts import role_admin
from members import colony_reminders
from notifications import mail, outbox
from notifications.models import OutboxMessage

from .models import AssessmentNotice


def context_for(notice):
    return {
        "path": reverse("accounts:fees_own_detail", args=[notice.assessment.campaign_id]),
        "year": notice.assessment.campaign_id, "correction": bool(notice.revision),
    }


@sensitive_variables()
def delivery_allowed(payload):
    notice = AssessmentNotice.objects.select_related("assessment__member__user").filter(pk=payload["notice_id"]).first()
    if not notice or not role_admin.local_enabled():
        return False
    member = notice.assessment.member
    return bool(colony_reminders.recipient_allowed(member)
                and payload["recipients"] == [member.contact_email.strip().lower()]
                and payload["context"] == context_for(notice))


@transaction.atomic
def schedule_one(key):
    role_admin.lock_control()
    notice = AssessmentNotice.objects.select_for_update(of=("self",)).select_related(
        "assessment__member__user",
    ).filter(pk=key, mail_event__isnull=True).first()
    if not notice:
        return False
    member = notice.assessment.member
    event = uuid4()
    payload = {
        "event": str(event), "kind": "assessment", "notice_id": notice.pk,
        "recipients": [member.contact_email.strip().lower()], "context": context_for(notice), "reply_to": [],
    }
    if not delivery_allowed(payload):
        return False
    mail.message_for("assessment", payload["recipients"], payload["context"])
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [outbox.ENQUEUE_LOCK])
    if OutboxMessage.objects.exclude(encrypted_payload="").count() >= outbox.MAX_QUEUE:
        return False
    now = timezone.now()
    dedup = outbox.digest(str(notice.pk), "assessment.event")
    job, _ = OutboxMessage.objects.get_or_create(dedup_key=dedup, defaults={
        "id": event, "payload_digest": outbox.digest(dedup, "assessment.contents"),
        "kind": "assessment", "encrypted_payload": outbox.encode(payload),
        "available_at": now, "expires_at": now + outbox.LIFETIME,
    })
    notice.mail_event = job.pk
    notice.save(update_fields=["mail_event"])
    return True


def schedule_due():
    if not role_admin.local_enabled() or not mail.transport_ready():
        return 0
    members = colony_reminders.eligible_candidates(timezone.localdate())
    keys = list(AssessmentNotice.objects.filter(
        mail_event__isnull=True, assessment__member__in=members,
    ).order_by("pk").values_list("pk", flat=True)[:20])
    return sum(schedule_one(key) for key in keys)
