from datetime import date

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from accounts.models import DirectPermissionGrant
from accounts.permissions import PermissionCode
from fees import calculation, catalog, validation
from fees.models import (
    AssociationFeeGroup,
    FeeAudit,
    FeeItem,
    FeeRecipient,
    FeeSchedule,
    MemberFeeGroup,
)
from members.models import Member, MembershipType, MembershipTypeVersion

from .helpers import account

# Fixture accounts use force_login; real authentication tests retain Argon2.
pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]

MANAGE = PermissionCode.FEES_MANAGE
REBATE_CENTS = 210


def request_for(user, client):
    request = RequestFactory().post("/")
    request.user, request.session = user, client.session
    return request


def seeded():
    return FeeSchedule.objects.get(year=2027, version=1)


def choices(kind="ORDINARY"):
    return {"membership_type_id": MembershipType.objects.get(key=kind).pk, "matrix_mode": True}


def demo_rates(schedule):
    return list(schedule.rates.filter(scope="type").select_related("item").order_by("pk"))


def test_seed_is_draft_and_preserves_unknowns_and_reference_amounts():
    schedule = seeded()
    assert schedule.matrix_mode and schedule.approved_at is None and schedule.created_by_id is None
    assert schedule.reporting_date is schedule.due_date is schedule.late_report_deadline is None
    assert not FeeSchedule.objects.filter(year=2020).exists()
    assert not MemberFeeGroup.objects.exists()
    assert schedule.rates.count() == 76
    assert schedule.rates.filter(scope="type").count() == 38
    assert FeeItem.objects.filter(is_active=True, required=True).count() == 6
    assert FeeItem.objects.filter(is_active=True, required=False).count() == 7
    assert schedule.rates.filter(association_group__key="SUPPORTER", annual_cents=None,
                                 per_colony_cents=None).count() == 5
    assert not schedule.rates.filter(item__key="KIV_EXTRA", enabled=True).exists()
    assert schedule.rates.filter(scope="type", item__option_group__gt="", enabled=True).count() == 14
    assert not schedule.rates.filter(scope="type", item__option_group__gt="", enabled=True).exclude(
        membership_type__key__in=("ORDINARY", "HONORARY"),
    ).exists()
    lines = calculation.preview(demo_rates(schedule), **choices(), colony_count=10, local_fee_exempt=False)
    assert sum(value for _, value in lines) == 6288
    assert schedule.rates.get(item__key="LOCAL_CLUB", membership_type__key="HONORARY").annual_cents == 0
    honorary = calculation.preview(demo_rates(schedule), **choices("HONORARY"),
                                    colony_count=10, local_fee_exempt=True)
    assert sum(value for _, value in honorary) == 5088
    without = calculation.preview(demo_rates(schedule), **choices("HONORARY_NO_BEES"),
                                   colony_count=None, local_fee_exempt=True)
    assert sum(value for _, value in without) == 0
    passive = calculation.preview(demo_rates(schedule), **choices("PASSIVE"),
                                   colony_count=0, local_fee_exempt=False)
    assert sum(value for _, value in passive) == 3750
    with pytest.raises(ValidationError):
        calculation.preview(demo_rates(schedule), **choices(), colony_count=None, local_fee_exempt=False)
    zero = calculation.preview(demo_rates(schedule), **choices(), colony_count=0, local_fee_exempt=False)
    assert sum(value for _, value in zero) == 4528
    errors = validation.readiness_errors(schedule)
    assert any("Stichtag" in error for error in errors)
    assert not any("Pflichtposition fehlt" in error for error in errors)
    assert "project owner" not in schedule.source_note


def test_optional_insurance_variants_are_exclusive():
    schedule = seeded()
    options = list(schedule.rates.filter(
        membership_type__key="ORDINARY", option_group="IGV_EXTRA", enabled=True,
    ).order_by("annual_cents"))
    supplement = schedule.rates.get(
        membership_type__key="ORDINARY", item__key="VOLUNTARY_SUPPLEMENT_2000",
    )
    lines = calculation.preview(demo_rates(schedule), **choices(), colony_count=10,
                                local_fee_exempt=False, selected_items=[options[0].item_id])
    assert sum(value for _, value in lines) == 6488
    lines = calculation.preview(demo_rates(schedule), **choices(), colony_count=10,
                                local_fee_exempt=False, selected_items=[options[1].item_id, supplement.item_id])
    assert sum(value for _, value in lines) == 8738
    with pytest.raises(ValidationError):
        calculation.preview(demo_rates(schedule), **choices(), colony_count=10, local_fee_exempt=False,
                            selected_items=[rate.item_id for rate in options])
    honorary = calculation.preview(demo_rates(schedule), **choices("HONORARY"), colony_count=10,
                                    local_fee_exempt=True, selected_items=[options[0].item_id])
    assert sum(value for _, value in honorary) == 5288
    for key, exempt in (("PASSIVE", False), ("HONORARY_NO_BEES", True)):
        with pytest.raises(ValidationError):
            calculation.preview(demo_rates(schedule), **choices(key), colony_count=0,
                                local_fee_exempt=exempt, selected_items=[options[0].item_id])


def test_catalog_writes_require_global_permission_mfa_and_fresh_grant(local_cms):
    manager, client = account("fee-manager", MANAGE)
    viewer, viewer_client = account("fee-viewer", PermissionCode.FEES_APPROVE)
    scoped, scoped_client = account("fee-scoped", MANAGE, scope=("fees", "1"))
    unverified, unverified_client = account("fee-no-mfa", MANAGE, verified=False)
    data = {"name": "Synthetischer Empfänger", "is_active": True}
    for user, denied_client in ((viewer, viewer_client), (scoped, scoped_client),
                                (unverified, unverified_client)):
        with pytest.raises(PermissionDenied):
            catalog.save_catalog(request_for(user, denied_client), "recipient", data, reason="Test")
    request = request_for(manager, client)
    recipient = catalog.save_catalog(request, "recipient", data, reason="Test")
    assert recipient.generation == 1
    assert FeeAudit.objects.filter(actor=manager, target_kind="recipient", target_id=recipient.pk).exists()
    with pytest.raises(ValidationError):
        catalog.save_catalog(request, "recipient", {"name": "Veraltet"}, key=recipient.pk,
                             expected=0, reason="Test")
    grant = DirectPermissionGrant.objects.get(user=manager, permission=MANAGE)
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    with pytest.raises(PermissionDenied):
        catalog.save_catalog(request, "recipient", data, reason="Test")
    assert not FeeRecipient.objects.filter(name="Veraltet").exists()


def test_version_copy_rate_snapshot_and_approved_schedule_guard(local_cms):
    user, client = account("fee-version", MANAGE)
    request = request_for(user, client)
    original = seeded()
    copied = catalog.create_schedule(request, 2028, copy_from=original.pk, reason="Vorlage")
    assert copied.rates.count() == original.rates.filter(scope="type").count()
    assert copied.approved_at is copied.reporting_date is None
    rate = copied.rates.get(item__key="LOCAL_CLUB", membership_type__key="ORDINARY")
    old_name = rate.recipient_name
    original_recipient = rate.recipient
    catalog.save_catalog(request, "recipient", {"name": "Neuer Empfängername"}, key=original_recipient.pk,
                         expected=original_recipient.generation, reason="Testumbenennung")
    rate.refresh_from_db()
    assert rate.recipient_name == old_name
    rate = catalog.save_rate(request, copied.pk, copied.generation, {"annual_cents": 1500},
                             key=rate.pk, reason="Testtarif")
    assert rate.annual_cents == 1500 and rate.recipient_name == "Neuer Empfängername"
    assert original.rates.get(item__key="LOCAL_CLUB", membership_type__key="ORDINARY").annual_cents == 1200
    with pytest.raises(ValidationError):
        catalog.save_rate(request, copied.pk, copied.generation, {"annual_cents": 1600},
                          key=rate.pk, reason="Veraltet")
    copied.refresh_from_db()
    copied.approved_at, copied.approved_by = timezone.now(), user
    copied.save(update_fields=["approved_at", "approved_by"])
    with pytest.raises(ValidationError):
        catalog.save_rate(request, copied.pk, copied.generation, {"annual_cents": 1600},
                          key=rate.pk, reason="Nicht zulässig")
    audit = FeeAudit.objects.get(target_kind="rate", target_id=rate.pk)
    assert audit.before["annual_cents"] == 1200 and audit.after["annual_cents"] == 1500


def test_rate_rebate_validation_audit_and_snapshot_unknown(local_cms):
    from fees.annual import line_snapshot

    user, client = account("fee-rebate-rule", MANAGE)
    request = request_for(user, client)
    schedule = seeded()
    ordinary = MembershipType.objects.get(key="ORDINARY")
    ivr_rate = schedule.rates.get(item__key="IVR", membership_type=ordinary, scope="type")
    local_rate = schedule.rates.get(item__key="LOCAL_CLUB", membership_type=ordinary, scope="type")
    assert ivr_rate.includes_district_rebate_cents is None
    updated = catalog.save_rate(
        request, schedule.pk, schedule.generation,
        {"includes_district_rebate_cents": REBATE_CENTS},
        key=ivr_rate.pk, reason="Dokumentierter Wert",
    )
    assert updated.includes_district_rebate_cents == REBATE_CENTS
    schedule.refresh_from_db()
    with pytest.raises(ValidationError):
        catalog.save_rate(
            request, schedule.pk, schedule.generation,
            {"includes_district_rebate_cents": 3000}, key=ivr_rate.pk, reason="Zu hoch",
        )
    with pytest.raises(ValidationError):
        catalog.save_rate(
            request, schedule.pk, schedule.generation,
            {"includes_district_rebate_cents": 10}, key=local_rate.pk, reason="Nur IVR",
        )
    updated = catalog.save_rate(
        request, schedule.pk, schedule.generation,
        {"includes_district_rebate_cents": 0}, key=ivr_rate.pk, reason="Ausdrücklich null",
    )
    assert updated.includes_district_rebate_cents == 0
    audit = FeeAudit.objects.filter(target_kind="rate", target_id=ivr_rate.pk).order_by("-pk").first()
    assert audit.before["includes_district_rebate_cents"] == REBATE_CENTS
    assert audit.after["includes_district_rebate_cents"] == 0
    updated.includes_district_rebate_cents = None
    updated.save(update_fields=["includes_district_rebate_cents"])
    assert line_snapshot(updated, 2750, 10)["district_rebate_cents"] is None
    assert line_snapshot(local_rate, local_rate.annual_cents, 10)["district_rebate_cents"] == 0


def test_readiness_blocks_exemption_conflict_and_missing_required_rate(local_cms):
    actor, _ = account("fee-policy", MANAGE)
    schedule = seeded()
    day = date(2027, 1, 1)
    schedule.reporting_date = day
    schedule.save(update_fields=["reporting_date"])
    kind = MembershipType.objects.get(key="HONORARY")
    MembershipTypeVersion.objects.create(membership_type=kind, local_fee_exempt=True, valid_from=day,
                                        approved_at=timezone.now(), approved_by=actor)
    rate = schedule.rates.get(item__key="LOCAL_CLUB", membership_type=kind)
    rate.annual_cents = 1200
    rate.save(update_fields=["annual_cents"])
    schedule.rates.filter(item__key="IVR", membership_type__key="ORDINARY").update(enabled=False)
    with CaptureQueriesContext(connection) as captured:
        errors = validation.readiness_errors(schedule)
    assert len(captured) <= 6
    assert any("widerspricht Ortsvereinsbefreiung" in error for error in errors)
    ordinary = MembershipType.objects.get(key="ORDINARY")
    assert f"IVR-Mitgliedsbeitrag / {ordinary.name}: Pflichtposition fehlt." in errors


def test_group_history_is_independent_and_cannot_overlap(local_cms):
    actor, _ = account("fee-group", MANAGE)
    member = Member.objects.create(member_number="F-001", given_names="Demo", family_name="Gruppe")
    first = AssociationFeeGroup.objects.get(key="FULL")
    second = AssociationFeeGroup.objects.get(key="YOUTH")
    MemberFeeGroup.objects.create(member=member, group=first, valid_from=date(2027, 1, 1),
                                  valid_until=date(2028, 1, 1), evidence="Test", actor=actor)
    with pytest.raises(IntegrityError), transaction.atomic():
        MemberFeeGroup.objects.create(member=member, group=second, valid_from=date(2027, 12, 31),
                                      evidence="Überlappung", actor=actor)
    MemberFeeGroup.objects.create(member=member, group=second, valid_from=date(2028, 1, 1),
                                  evidence="Testwechsel", actor=actor)
    assert member.fee_groups.count() == 2
    assert not member.memberships.exists()
