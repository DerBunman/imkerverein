from datetime import date

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.utils import timezone

from accounts.models import DirectPermissionGrant
from accounts.permissions import PermissionCode
from fees import approval, catalog, validation
from fees.models import FeeAudit, FeeSchedule
from members.models import MembershipType, MembershipTypeVersion
from members.selectors import approved_type_version

from .helpers import account
from .test_fee_catalog import request_for

pytestmark = pytest.mark.django_db


def complete_schedule(actor):
    schedule = FeeSchedule.objects.get(year=2027, version=1)
    day = date(2027, 1, 1)
    schedule.reporting_date = day
    schedule.due_date = date(2027, 2, 1)
    schedule.late_report_deadline = date(2027, 3, 1)
    schedule.decision = "Synthetischer Beschluss"
    schedule.save()
    schedule.rates.filter(enabled=True, basis="annual", annual_cents=None).update(annual_cents=0)
    schedule.rates.filter(enabled=True, basis="per_colony", per_colony_cents=None).update(per_colony_cents=0)
    for kind in MembershipType.objects.filter(is_active=True):
        version = approved_type_version(kind, day)
        if version is None:
            MembershipTypeVersion.objects.create(
                membership_type=kind, valid_from=day, local_fee_exempt=kind.key == "HONORARY",
                approved_at=timezone.now(), approved_by=actor,
            )
        else:
            version.local_fee_exempt = kind.key == "HONORARY"
            version.save(update_fields=["local_fee_exempt"])
    assert not validation.readiness_errors(schedule)
    return schedule


def test_approval_is_separate_and_rechecks_grant(local_cms):
    manager, manager_client = account("annual-manager", PermissionCode.FEES_MANAGE)
    generator, generator_client = account("annual-generator", PermissionCode.FEES_ASSESSMENTS_GENERATE)
    scoped, scoped_client = account("annual-scoped", PermissionCode.FEES_APPROVE, scope=("fees", "1"))
    no_mfa, no_mfa_client = account("annual-no-mfa", PermissionCode.FEES_APPROVE, verified=False)
    reviewer, reviewer_client = account("annual-reviewer", PermissionCode.FEES_APPROVE)
    schedule = FeeSchedule.objects.get(year=2027, version=1)
    for user, client in ((manager, manager_client), (generator, generator_client),
                         (scoped, scoped_client), (no_mfa, no_mfa_client)):
        with pytest.raises(PermissionDenied):
            approval.approve_schedule(request_for(user, client), schedule.pk, schedule.generation, reason="Test")
    with pytest.raises(PermissionDenied):
        catalog.save_schedule(request_for(reviewer, reviewer_client), schedule.pk, schedule.generation,
                              {"decision": "Unzulässig"}, reason="Test")
    request = request_for(reviewer, reviewer_client)
    with pytest.raises(ValidationError, match="Stichtag"):
        approval.approve_schedule(request, schedule.pk, schedule.generation, reason="Unvollständig")
    grant = DirectPermissionGrant.objects.get(user=reviewer, permission=PermissionCode.FEES_APPROVE)
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    with pytest.raises(PermissionDenied):
        approval.approve_schedule(request, schedule.pk, schedule.generation, reason="Widerrufen")
    schedule.refresh_from_db()
    assert schedule.approved_at is None
    assert not FeeAudit.objects.filter(action="approve").exists()


def test_approval_preserves_versions_and_blocks_stale_draft(local_cms):
    actor, client = account("annual-owner", PermissionCode.FEES_MANAGE, PermissionCode.FEES_APPROVE)
    schedule = complete_schedule(actor)
    request = request_for(actor, client)
    with pytest.raises(ValidationError, match="inzwischen"):
        approval.approve_schedule(request, schedule.pk, schedule.generation + 1, reason="Veraltet")
    approved = approval.approve_schedule(request, schedule.pk, schedule.generation, reason="Testbeschluss")
    assert approved.approved_at is not None
    assert approved.approved_by == actor
    audit = FeeAudit.objects.get(target_kind="schedule", target_id=schedule.pk, action="approve")
    assert audit.before["approved_at"] is None
    assert audit.after["approved_by"] == actor.pk
    assert audit.after["decision"] == "Synthetischer Beschluss"
    with pytest.raises(ValidationError, match="Nur Entwürfe"):
        catalog.save_schedule(request, schedule.pk, approved.generation, {"decision": "Neu"}, reason="Test")
    with pytest.raises(ValidationError, match="Nur Entwürfe"):
        approval.approve_schedule(request, schedule.pk, approved.generation, reason="Wiederholung")
    copied = catalog.create_schedule(request, 2027, copy_from=approved.pk, reason="Neue Version")
    assert copied.version == approved.version + 1
    assert copied.approved_at is None
    assert FeeSchedule.objects.get(pk=approved.pk).approved_at == approved.approved_at
