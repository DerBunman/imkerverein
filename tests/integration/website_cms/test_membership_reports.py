from datetime import date

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.permissions import PermissionCode
from fees import membership_reports
from fees.models import AssociationReport, AssociationReportRow, FeeAudit
from members import reporting_clock
from members.models import (
    ColonyCount,
    ColonyCountRevision,
    Member,
    Membership,
    MembershipStatusPeriod,
    MembershipType,
)

from . import test_annual_batch
from .helpers import account

annual_setup = test_annual_batch.annual_setup

pytestmark = pytest.mark.django_db


def add_report_members(actor, campaign, start, stop):
    member_type = MembershipType.objects.get(key="ORDINARY")
    members = Member.objects.bulk_create([
        Member(member_number=f"REPORT-{i:04d}", given_names=f"Demo {i:04d}", family_name="Biene",
               person_kind="adult", contact_email=f"report-{i}@example.invalid")
        for i in range(start, stop)
    ])
    Membership.objects.bulk_create([
        Membership(member=member, membership_type=member_type, valid_from=campaign.reference_date,
                   recorded_by=actor)
        for member in members
    ])
    MembershipStatusPeriod.objects.bulk_create([
        MembershipStatusPeriod(member=member, status="active", valid_from=campaign.reference_date,
                               recorded_by=actor)
        for member in members
    ])
    return members


def test_confirmed_membership_snapshot_is_separate_and_historical(request):
    actor, _, _, campaign = request.getfixturevalue("annual_setup")
    _, manager = account("report-manager", PermissionCode.PAYMENTS_MANAGE, PermissionCode.MEMBERS_READ)
    _, reader = account("report-reader", PermissionCode.PAYMENTS_READ, PermissionCode.MEMBERS_READ)
    _, finance_only = account("report-finance-only", PermissionCode.PAYMENTS_READ)
    _, denied = account("report-denied", PermissionCode.MEMBERS_READ)
    member, _ = test_annual_batch.member_for("report-member", campaign)
    later, _ = test_annual_batch.member_for("report-later", campaign)
    later.memberships.update(valid_from=date(2027, 1, 2))
    later.status_periods.update(valid_from=date(2027, 1, 2))
    colony = ColonyCount.objects.create(member=member, reporting_year=campaign)
    revision = ColonyCountRevision.objects.create(report=colony, number=1, count=0,
                                                  reference_date=date(2027, 1, 1), author=actor)
    path = reverse("payments:association_membership_report", args=[campaign.pk])
    assert denied.get(path).status_code == 403
    assert finance_only.get(path).status_code == 403
    assert reader.post(path, {}).status_code == 403
    before = AssociationReport.objects.count()
    preview = manager.get(path, {"stichtag": "2027-01-01"})
    assert preview.status_code == 200
    assert AssociationReport.objects.count() == before
    rows = preview.context["rows"]
    assert len(rows) == 1
    assert rows[0]["id"] == str(member.pk)
    assert rows[0]["count"] == 0
    assert rows[0]["insurance"] is None
    assert rows[0]["revision_id"] == revision.pk
    data = {"reporting_date": "2027-01-01", "occurred_on": "2027-01-02", "recipient": "IVR",
            "reference": "Extern 1", "confirm": "on",
            "digest": membership_reports.digest_rows(rows, date(2027, 1, 1))}
    assert manager.post(path, data | {"confirm": ""}).status_code == 400
    member.family_name = "Zwischenzeitlich"
    member.save(update_fields=["family_name"])
    assert manager.post(path, data).status_code == 400
    assert not AssociationReport.objects.exists()
    member.family_name = rows[0]["family_name"]
    member.save(update_fields=["family_name"])
    assert manager.post(path, data).status_code == 302
    saved = AssociationReport.objects.get()
    original = saved.rows.get().snapshot
    assert FeeAudit.objects.filter(target_kind="association_report", target_id=saved.pk, actor=saved.actor).exists()
    member.family_name = "Geändert"
    member.save(update_fields=["family_name"])
    assert AssociationReportRow.objects.get(report=saved).snapshot == original
    assert manager.post(path, data).status_code == 400
    assert reader.get(path, {"bericht": saved.pk}).status_code == 200
    new_rows = membership_reports.report_rows(campaign, date(2027, 1, 2))
    assert {row["id"] for row in new_rows} == {str(member.pk), str(later.pk)}
    assert next(row for row in new_rows if row["id"] == str(later.pk))["count"] is None


def test_report_preview_respects_simulated_business_date(request, monkeypatch):
    _, _, _, campaign = request.getfixturevalue("annual_setup")
    _, manager = account("report-simulated-date", PermissionCode.PAYMENTS_MANAGE, PermissionCode.MEMBERS_READ)
    monkeypatch.setattr(timezone, "localdate", lambda: date(2026, 12, 17))
    monkeypatch.setattr(reporting_clock, "today", lambda: date(2027, 1, 2))
    response = manager.get(
        reverse("payments:association_membership_report", args=[campaign.pk]),
        {"stichtag": "2027-01-01"},
    )
    assert response.status_code == 200
    assert response.context["form"].initial["occurred_on"] == date(2027, 1, 2)


def test_report_preview_queries_are_bounded_by_members_not_per_member(request):
    _, _, _, campaign = request.getfixturevalue("annual_setup")
    actor, manager = account("report-query-manager", PermissionCode.PAYMENTS_MANAGE, PermissionCode.MEMBERS_READ)
    add_report_members(actor, campaign, 0, 25)
    path = reverse("payments:association_membership_report", args=[campaign.pk])
    with CaptureQueriesContext(connection) as small:
        response = manager.get(path, {"stichtag": "2027-01-01"})
        assert response.status_code == 200
    add_report_members(actor, campaign, 25, 100)
    with CaptureQueriesContext(connection) as large:
        response = manager.get(path, {"stichtag": "2027-01-01"})
        assert response.status_code == 200
    assert len(response.context["rows"]) == 100
    assert len(large) <= len(small) + 2, (len(small), len(large))
