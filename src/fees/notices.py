"""Durable assessment events, queued by the existing bounded local mail worker."""

from datetime import timedelta
from uuid import uuid4

from django.db import transaction
from django.db.models import Prefetch, prefetch_related_objects
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from accounts import role_admin
from members import colony_reminders
from notifications import mail, outbox
from notifications.models import OutboxMessage

from . import manual_delivery, presentation, statement_pdf
from .models import AnnualChangeRequest, AssessmentNotice, ManualNoticeDelivery


def context_for(notice):
    return {
        "path": reverse("accounts:fees_own_detail", args=[notice.assessment.campaign_id]),
        "year": notice.assessment.campaign_id, "correction": bool(notice.revision),
    }


@sensitive_variables()
def delivery_allowed(payload, *, check_event=True):
    kind = payload["kind"]
    if kind == "assessment":
        model, context = AssessmentNotice, context_for
        rows = model.objects.all()
    elif kind == "annual_decision":
        model, context = AnnualChangeRequest, decision_context
        rows = decision_rows()
    else:
        return False
    notice = manual_delivery.without_active_evidence(rows, kind).select_related(
        "assessment__member__user",
    ).filter(pk=payload["notice_id"]).first()
    if not notice or not role_admin.operations_enabled() or (check_event and str(notice.mail_event) != payload["event"]):
        return False
    member = notice.assessment.member
    return bool(colony_reminders.recipient_allowed(member)
                and payload["recipients"] == [member.contact_email.strip().lower()]
                and (kind == "assessment" and "user_id" not in payload
                     or payload.get("user_id") == str(member.user_id))
                and payload["context"] == context(notice))


def decision_rows():
    return AnnualChangeRequest.objects.filter(
        status__in=["approved", "rejected"], decided_at__gte=timezone.now() - timedelta(days=30),
    )


def decision_context(item):
    year = item.assessment.campaign_id
    return {"path": reverse("accounts:colonies") + f"?jahr={year}", "year": year}


@transaction.atomic
def schedule_one(key, *, kind="assessment"):
    role_admin.lock_control()
    if outbox.restore_quarantine_active(lock=True):
        return False
    if kind == "assessment":
        rows, context = AssessmentNotice.objects.all(), context_for
    elif kind == "annual_decision":
        rows, context = decision_rows(), decision_context
    else:
        return False
    notice = rows.select_for_update(of=("self",)).select_related(
        "assessment__member__user",
    ).filter(pk=key, mail_event__isnull=True, manual_deliveries__isnull=True).first()
    if not notice:
        return False
    return enqueue_notice(notice, kind, context)


def enqueue_notice(notice, kind, context, *, replacement=False):
    member = notice.assessment.member
    event = uuid4()
    payload = {
        "event": str(event), "kind": kind, "notice_id": notice.pk,
        "recipients": [member.contact_email.strip().lower()], "context": context(notice), "reply_to": [],
    }
    payload["user_id"] = str(member.user_id)
    if not delivery_allowed(payload, check_event=False):
        return False
    mail.message_for(kind, payload["recipients"], payload["context"])
    outbox.lock_enqueue()
    if OutboxMessage.objects.exclude(encrypted_payload="").count() >= outbox.MAX_QUEUE:
        return False
    now = timezone.now()
    dedup = outbox.digest(str(event) if replacement else str(notice.pk), kind + ".event")
    job, _ = OutboxMessage.objects.get_or_create(dedup_key=dedup, defaults={
        "id": event, "payload_digest": outbox.digest(dedup, kind + ".contents"),
        "kind": kind, "encrypted_payload": outbox.encode(payload),
        "available_at": now, "expires_at": now + outbox.LIFETIME,
    })
    notice.mail_event = job.pk
    notice.mail_state = ""
    notice.mail_state_at = None
    notice.save(update_fields=["mail_event", "mail_state", "mail_state_at"])
    return True


def schedule_due():
    if not role_admin.operations_enabled() or not mail.transport_ready():
        return 0
    members = colony_reminders.eligible_candidates(timezone.localdate())
    keys = list(AssessmentNotice.objects.filter(
        mail_event__isnull=True, manual_deliveries__isnull=True, assessment__member__in=members,
    ).order_by("pk").values_list("pk", flat=True)[:20])
    return sum(schedule_one(key) for key in keys)



def schedule_decisions():
    if not role_admin.operations_enabled() or not mail.transport_ready():
        return 0
    members = colony_reminders.eligible_candidates(timezone.localdate())
    keys = list(decision_rows().filter(
        mail_event__isnull=True, manual_deliveries__isnull=True, assessment__member__in=members,
    ).order_by("pk").values_list("pk", flat=True)[:20])
    return sum(schedule_one(key, kind="annual_decision") for key in keys)


STATE_LABELS = {
    "pending": "Wartend", "sending": "In Bearbeitung", "sent": "Vom Mailserver angenommen",
    "dead": "Fehlgeschlagen", "uncertain": "Versand unklar", "cancelled": "Abgebrochen",
    "expired": "Abgelaufen",
}


def retain_terminal_history(keys):
    """Called under the outbox maintenance transaction, before payload-free metadata deletion."""
    jobs = OutboxMessage.objects.filter(pk__in=keys, kind__in=["assessment", "annual_decision"])
    for key, kind, state, updated in jobs.values_list("pk", "kind", "state", "updated_at"):
        model = AssessmentNotice if kind == "assessment" else AnnualChangeRequest
        model.objects.filter(mail_event=key).update(mail_state=state, mail_state_at=updated)


def unplanned_label(member):
    """Explain known current recipient blocks without querying related objects."""
    reasons = []
    address = member.contact_email.strip().lower()
    if not address:
        reasons.append("Keine E-Mail hinterlegt")
    elif not mail.address_allowed(address):
        reasons.append("Testbetrieb erlaubt nur @example.invalid" if role_admin.local_enabled()
                       else "Ungültige E-Mail-Adresse")
    if member.user_id is None:
        reasons.append("Kein Onlinekonto")
    return "Versand blockiert: " + " · ".join(reasons) if reasons else "Noch nicht eingeplant"


def attach_delivery(rows, *, explain_unplanned=False):
    jobs = OutboxMessage.objects.only("pk", "state", "updated_at").in_bulk(
        [row.mail_event for row in rows if row.mail_event],
    )
    for row in rows:
        job = jobs.get(row.mail_event)
        state = job.state if job else row.mail_state
        row.delivery_label = STATE_LABELS.get(state, (
            "Historischer Versandstatus nicht verfügbar" if row.mail_event else "Noch nicht eingeplant"
        ))
        if explain_unplanned and not state and not row.mail_event:
            row.delivery_label = unplanned_label(row.assessment.member)
        row.delivery_at = job.updated_at if job else row.mail_state_at


def history(assessment, requests):
    events = list(assessment.notices.order_by("-pk")[:10])
    revisions = dict(assessment.corrections.filter(pk__in=[item.revision for item in events]).values_list(
        "pk", "amount_cents",
    ))
    archived = statement_pdf.archived_revisions(assessment, [item.revision for item in events])
    for item in events:
        item.archived_pdf = item.revision in archived
        item.notice_label = "Korrekturabrechnung" if item.revision else "Jahresabrechnung"
        item.amount_label = presentation.money(revisions.get(item.revision) if item.revision else assessment.amount_cents)
    decisions = [item for item in requests if item.status != "pending"]
    for rows in (events, decisions):
        prefetch_related_objects(rows, Prefetch("manual_deliveries", queryset=ManualNoticeDelivery.objects.filter(
            revoked_at__isnull=True,
        ), to_attr="active_deliveries"))
        for item in rows:
            item.manual_delivery = next(iter(item.active_deliveries), None)
    attach_delivery(events + decisions)
    return events
