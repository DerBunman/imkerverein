"""Scoped manual evidence and outstanding notice worklist; no financial mutation."""

from datetime import date

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import OuterRef, Subquery
from django.db.models.functions import Coalesce
from django.utils import timezone

from members import member_admin
from notifications.models import OutboxMessage

from . import catalog, corrections
from .models import AnnualChangeRequest, AssessmentNotice, ManualNoticeDelivery

KINDS = {"assessment": AssessmentNotice, "annual_decision": AnnualChangeRequest}


def rows_for(kind):
    if kind == "assessment":
        return AssessmentNotice.objects.all()
    if kind == "annual_decision":
        return AnnualChangeRequest.objects.filter(status__in=["approved", "rejected"])
    raise ValidationError("Ungültige Zustellungsart.")


def outstanding(members, kind):
    jobs = OutboxMessage.objects.filter(pk=OuterRef("mail_event"))
    return rows_for(kind).filter(
        assessment__member__in=members, manual_delivery__isnull=True,
    ).annotate(
        effective_mail_state=Coalesce(Subquery(jobs.values("state")[:1]), "mail_state"),
    ).exclude(effective_mail_state__in=["pending", "sending", "sent"])


def count(members):
    return sum(outstanding(members, kind).count() for kind in KINDS)


def label(item):
    if isinstance(item, AssessmentNotice):
        return f"Korrekturabrechnung #{item.revision}" if item.revision else "Jahresabrechnung"
    return f"Entscheidung zum Änderungsantrag #{item.pk}"


@transaction.atomic
def record(request, kind, key, *, method, occurred_on, reason):
    actor = catalog.locked_actor(request, permission=corrections.ADJUST)
    item = rows_for(kind).select_related("assessment__member").filter(pk=key).first()
    if item is None:
        raise PermissionDenied
    member = item.assessment.member
    if not (member_admin.allowed(request, member, member_admin.READ)
            or member_admin.allowed(request, member, member_admin.MANAGE)):
        raise PermissionDenied
    # Match the outbox maintenance lock order: queue row before domain event.
    job = OutboxMessage.objects.select_for_update().filter(pk=item.mail_event).first() if item.mail_event else None
    item = rows_for(kind).select_for_update().get(pk=item.pk)
    if job and job.state == "sending":
        raise ValidationError("Mailversand läuft bereits. Bitte zuerst den Ausgang prüfen.")
    reason = catalog.required_reason(reason)
    earliest = timezone.localtime(item.created_at if kind == "assessment" else item.decided_at).date()
    if type(occurred_on) is not date or not earliest <= occurred_on <= timezone.localdate():
        raise ValidationError("Datum muss zwischen Erstellung/Entscheidung und heute liegen.")
    if method not in {"post", "personal"}:
        raise ValidationError("Ungültiger Zustellweg.")
    target = {"notice": item} if kind == "assessment" else {"decision": item}
    existing = ManualNoticeDelivery.objects.filter(**target).first()
    if existing:
        if (existing.actor_id, existing.method, existing.occurred_on, existing.reason) != (
            actor.pk, method, occurred_on, reason,
        ):
            raise ValidationError("Externe Zustellung ist bereits dokumentiert.")
        return existing
    evidence = ManualNoticeDelivery.objects.create(
        **target, actor=actor, method=method, occurred_on=occurred_on, reason=reason,
    )
    if job and job.state in {"pending", "dead"}:
        job.state = "cancelled"
        job.error_code = "manual_delivery"
        job.encrypted_payload = ""
        job.save(update_fields=["state", "error_code", "encrypted_payload", "updated_at"])
    return evidence
