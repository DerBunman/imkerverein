"""Scoped manual evidence and outstanding notice worklist; no financial mutation."""

from datetime import date

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Exists, OuterRef, Subquery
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


def evidence_rows(kind):
    target = "notice_id" if kind == "assessment" else "decision_id"
    return ManualNoticeDelivery.objects.filter(**{target: OuterRef("pk")})


def active(item):
    return item.manual_deliveries.filter(revoked_at__isnull=True)


def without_active_evidence(rows, kind):
    return rows.filter(~Exists(evidence_rows(kind).filter(revoked_at__isnull=True)))


def outstanding(members, kind):
    jobs = OutboxMessage.objects.filter(pk=OuterRef("mail_event"))
    return without_active_evidence(rows_for(kind), kind).filter(
        assessment__member__in=members,
    ).annotate(
        effective_mail_state=Coalesce(Subquery(jobs.values("state")[:1]), "mail_state"),
    ).exclude(effective_mail_state__in=["pending", "sending", "sent"])


def count(members):
    return sum(outstanding(members, kind).count() for kind in KINDS)


def label(item):
    if isinstance(item, AssessmentNotice):
        return f"Korrekturabrechnung #{item.revision}" if item.revision else "Jahresabrechnung"
    return f"Entscheidung zum Änderungsantrag #{item.pk}"


def locked_item(request, kind, key):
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
    return actor, item, job


@transaction.atomic
def record(request, kind, key, *, method, occurred_on, reason, expected=0):
    actor, item, job = locked_item(request, kind, key)
    if job and job.state == "sending":
        raise ValidationError("Mailversand läuft bereits. Bitte zuerst den Ausgang prüfen.")
    reason = catalog.required_reason(reason)
    earliest = timezone.localtime(item.created_at if kind == "assessment" else item.decided_at).date()
    if type(occurred_on) is not date or not earliest <= occurred_on <= timezone.localdate():
        raise ValidationError("Datum muss zwischen Erstellung/Entscheidung und heute liegen.")
    if method not in {"post", "personal"}:
        raise ValidationError("Ungültiger Zustellweg.")
    target = {"notice": item} if kind == "assessment" else {"decision": item}
    existing = active(item).first()
    if existing:
        if (existing.actor_id, existing.method, existing.occurred_on, existing.reason) != (
            actor.pk, method, occurred_on, reason,
        ):
            raise ValidationError("Externe Zustellung ist bereits dokumentiert.")
        return existing
    latest = item.manual_deliveries.order_by("-pk").first()
    if expected != (latest.pk if latest else 0):
        raise ValidationError("Nachweis inzwischen geändert. Bitte neu laden.")
    evidence = ManualNoticeDelivery.objects.create(
        **target, actor=actor, method=method, occurred_on=occurred_on, reason=reason,
    )
    if job and job.state in {"pending", "dead"}:
        job.state = "cancelled"
        job.error_code = "manual_delivery"
        job.encrypted_payload = ""
        job.save(update_fields=["state", "error_code", "encrypted_payload", "updated_at"])
    return evidence


@transaction.atomic
def revoke(request, kind, key, *, evidence, reason):
    """Mark the exact original evidence invalid; never change its content or restart mail."""
    actor, item, job = locked_item(request, kind, key)
    reason = catalog.required_reason(reason)
    row = item.manual_deliveries.select_for_update().filter(pk=evidence).first()
    if row is None:
        raise ValidationError("Nachweis nicht vorhanden.")
    if row.revoked_at:
        if row.revoked_by_id == actor.pk and row.revocation_reason == reason:
            return row
        raise ValidationError("Nachweis wurde bereits korrigiert.")
    if job and job.state == "sending":
        raise ValidationError("Mailversand läuft bereits. Bitte zuerst den Ausgang prüfen.")
    row.revoked_at = timezone.now()
    row.revoked_by = actor
    row.revocation_reason = reason
    row.save(update_fields=["revoked_at", "revoked_by", "revocation_reason"])
    return row
