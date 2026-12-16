"""Local-only annual tariff approval. Never generates a financial claim."""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from accounts.permissions import PermissionCode

from . import catalog, validation
from .models import FeeAudit, FeeSchedule


def approval_issues(schedule):
    errors = validation.readiness_issues(schedule)
    if FeeSchedule.objects.filter(
        year=schedule.year, version__gt=schedule.version, approved_at__isnull=False,
    ).exists():
        errors.append(validation.ReadinessIssue("Eine neuere Version dieses Beitragsjahres wurde bereits freigegeben."))
    return errors


def approval_errors(schedule):
    return [issue.message for issue in approval_issues(schedule)]


@transaction.atomic
def approve_schedule(request, schedule_id, expected, *, reason):
    actor = catalog.locked_actor(request, permission=PermissionCode.FEES_APPROVE)
    reason = catalog.required_reason(reason)
    schedule = catalog.locked_draft(schedule_id, expected)
    errors = approval_errors(schedule)
    if errors:
        raise ValidationError(errors)
    fields = (*catalog.SCHEDULE_FIELDS, "year", "version", "approved_at", "approved_by", "generation")
    before = catalog.snapshot(schedule, fields)
    schedule.approved_at = timezone.now()
    schedule.approved_by = actor
    schedule.generation += 1
    schedule.save(update_fields=["approved_at", "approved_by", "generation"])
    FeeAudit.objects.create(
        target_kind="schedule", target_id=schedule.pk, action="approve",
        actor=actor, reason=reason, before=before,
        after=catalog.snapshot(schedule, fields),
    )
    return schedule
