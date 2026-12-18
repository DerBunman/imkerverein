from datetime import date, datetime
from datetime import timezone as datetime_timezone

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts import mfa
from accounts.models import DirectPermissionGrant
from accounts.permissions import PermissionCode
from fees import membership_reports
from fees.models import (
    AnnualSelection,
    AssociationReport,
    AssociationReportCoverage,
    AssociationReportRow,
    FeeAudit,
)
from members import reporting_clock
from members.models import (
    ColonyCount,
    ColonyCountRevision,
    ColonyReportingYear,
    Member,
    Membership,
    MembershipStatusPeriod,
    MembershipType,
)

from . import test_annual_batch
from .helpers import account

annual_setup = test_annual_batch.annual_setup

pytestmark = pytest.mark.django_db


def prepare_confirmation(client, path, data, *, summary=None):
    response = client.post(path, data | {"action": "prepare"})
    assert response.status_code == 200
    if summary is not None:
        assert summary in response.content.decode()
    return data | {"signature": response.context["confirmation"]["signature"]}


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
    preview = manager.get(path, {"stichtag": "2027-01-01", "recipient": "IVR", "kind": "full"})
    assert preview.status_code == 200
    html = preview.content.decode()
    assert "Keine Vergleichsbasis" in html
    assert "Neu:" not in html and "Geändert:" not in html
    assert 'type="date" name="reporting_date" value="2027-01-01"' in html
    assert AssociationReport.objects.count() == before
    rows = preview.context["rows"]
    assert len(rows) == 1
    assert rows[0]["id"] == str(member.pk)
    assert rows[0]["count"] == 0
    assert rows[0]["insurance"] is None
    assert rows[0]["revision_id"] == revision.pk
    data = {"reporting_date": "2027-01-01", "occurred_on": "2027-01-02", "recipient": "IVR",
              "reference": "Extern 1", "confirm": "on", "kind": "full", "predecessor": "",
              "digest": preview.context["form"].initial["digest"], "action": "save", "original_reviewed": "on"}
    assert manager.post(path, data | {"action": "prepare", "original_reviewed": ""}).status_code == 400
    data = prepare_confirmation(manager, path, data)
    assert manager.post(path, data | {"confirm": ""}).status_code == 400
    member.family_name = "Zwischenzeitlich"
    member.save(update_fields=["family_name"])
    assert manager.post(path, data).status_code == 400
    assert not AssociationReport.objects.exists()
    member.family_name = rows[0]["family_name"]
    member.save(update_fields=["family_name"])
    assert manager.post(path, data).status_code == 302
    saved = AssociationReport.objects.get()
    assert saved.kind == AssociationReport.Kind.FULL
    assert saved.predecessor_id is None
    assert saved.original_reviewed is True
    assert not saved.legacy_coverage.exists()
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
        {"stichtag": "2027-01-01", "recipient": "IVR", "kind": "full"},
    )
    assert response.status_code == 200
    assert response.context["form"].initial.get("occurred_on") is None
    future = manager.get(
        reverse("payments:association_membership_report", args=[campaign.pk]),
        {"stichtag": "2027-01-03", "recipient": "IVR", "kind": "full"},
    )
    assert future.status_code == 400


def test_final_confirmation_binds_event_reference_and_actor(request):
    _, _, _, campaign = request.getfixturevalue("annual_setup")
    _, client = account("report-signature-owner", PermissionCode.PAYMENTS_MANAGE, PermissionCode.MEMBERS_READ)
    _, other = account("report-signature-other", PermissionCode.PAYMENTS_MANAGE, PermissionCode.MEMBERS_READ)
    path = reverse("payments:association_membership_report", args=[campaign.pk])
    preview = client.get(path, {"stichtag": "2027-01-01", "recipient": "IVR", "kind": "full"})
    data = {"action": "save", "reporting_date": "2027-01-01", "occurred_on": "2027-01-02",
            "recipient": "IVR", "kind": "full", "predecessor": "", "reference": "Beleg",
            "digest": preview.context["form"].initial["digest"], "confirm": "on", "original_reviewed": "on"}
    data = prepare_confirmation(client, path, data, summary="Meldeart: Vollmeldung · Basis: Keine")
    assert client.post(path, data | {"occurred_on": "2027-01-01"}).status_code == 400
    assert client.post(path, data | {"reference": "Anderer Beleg"}).status_code == 400
    assert other.post(path, data).status_code == 400
    assert not AssociationReport.objects.exists()
    assert not FeeAudit.objects.filter(target_kind="association_report").exists()
    assert client.post(path, data).status_code == 302


def test_preview_selection_is_current_projection_not_recording_date(request):
    _, _, schedule, campaign = request.getfixturevalue("annual_setup")
    member, client = test_annual_batch.member_for("report-selection-time", campaign)
    test_annual_batch.report(member, client, schedule, campaign, 2)
    selection = AnnualSelection.objects.get(member=member, campaign=campaign)
    AnnualSelection.objects.filter(pk=selection.pk).update(
        created_at=datetime(2027, 1, 2, 12, tzinfo=datetime_timezone.utc),
    )

    row = membership_reports.report_rows(campaign, date(2027, 1, 1))[0]

    assert row["selection_id"] == selection.pk
    assert row["insurance"] == []


def test_report_preview_queries_are_bounded_by_members_not_per_member(request):
    _, _, _, campaign = request.getfixturevalue("annual_setup")
    actor, manager = account("report-query-manager", PermissionCode.PAYMENTS_MANAGE, PermissionCode.MEMBERS_READ)
    add_report_members(actor, campaign, 0, 25)
    path = reverse("payments:association_membership_report", args=[campaign.pk])
    with CaptureQueriesContext(connection) as small:
        response = manager.get(path, {"stichtag": "2027-01-01", "recipient": "IVR", "kind": "full"})
        assert response.status_code == 200
    last_member = add_report_members(actor, campaign, 25, membership_reports.MAX_MEMBERS)[-1]
    with CaptureQueriesContext(connection) as large:
        response = manager.get(path, {"stichtag": "2027-01-01", "recipient": "IVR", "kind": "full"})
        assert response.status_code == 200
    assert len(response.context["rows"]) == membership_reports.MAX_MEMBERS
    assert last_member.member_number.encode() in response.content
    assert b"vorschauseite=" not in response.content
    assert len(large) <= len(small) + 2, (len(small), len(large))
    assert len(large) <= 90
    assert connection.vendor == "postgresql"


def test_partial_report_requires_explicit_predecessor(request):
    actor, _, _, campaign = request.getfixturevalue("annual_setup")
    with pytest.raises(IntegrityError), transaction.atomic():
        AssociationReport.objects.create(
            campaign=campaign, actor=actor, reporting_date=date(2027, 1, 1),
            occurred_on=date(2027, 1, 2), recipient="IVR", reference="Teilbeleg",
            kind=AssociationReport.Kind.PARTIAL,
        )


def test_full_then_partial_overlay_and_stale_preview(request):
    _, _, _, campaign = request.getfixturevalue("annual_setup")
    actor, client = account("chain-manager", PermissionCode.PAYMENTS_MANAGE, PermissionCode.MEMBERS_READ)
    first, absent = add_report_members(actor, campaign, 200, 202)
    path = reverse("payments:association_membership_report", args=[campaign.pk])
    query = {"stichtag": "2027-01-01", "recipient": "IVR", "kind": "full"}
    preview = client.get(path, query)
    data = {"reporting_date": query["stichtag"], "occurred_on": "2027-01-01", "recipient": "IVR",
             "kind": "full", "predecessor": "", "reference": "Voll", "confirm": "on", "original_reviewed": "on",
             "digest": preview.context["form"].initial["digest"], "action": "save"}
    data = prepare_confirmation(client, path, data)
    assert client.post(path, data).status_code == 302
    full = AssociationReport.objects.get(reference="Voll")
    query |= {"kind": "partial", "predecessor": str(full.pk)}
    unchanged = client.get(path, query)
    assert len(unchanged.context["comparison"]["unchanged"]) == 2
    first.family_name = "Neu"
    first.save(update_fields=["family_name"])
    absent.status_periods.update(valid_from=date(2027, 1, 2))
    added = add_report_members(actor, campaign, 202, 203)[0]
    initial = client.get(path, query)
    selection = query | {"action": "select", "digest": initial.context["form"].initial["digest"],
                         "selected": [str(first.pk), str(added.pk)]}
    preview = client.post(path, selection)
    assert preview.status_code == 200
    assert AssociationReport.objects.count() == 1
    assert len(preview.context["comparison"]["changed"]) == 1
    assert len(preview.context["comparison"]["added"]) == 1
    assert len(preview.context["comparison"]["not_in_projection"]) == 1
    partial = data | {"kind": "partial", "predecessor": str(full.pk), "reference": "Teil", "original_reviewed": "",
                      "occurred_on": "2027-01-02",
                      "selected": [str(first.pk), str(added.pk)],
                      "digest": preview.context["form"].initial["digest"]}
    partial = prepare_confirmation(client, path, partial, summary=f"Meldeart: Teilmeldung · Basis: {full.reference}")
    added.family_name = "Später"
    added.save(update_fields=["family_name"])
    assert client.post(path, partial).status_code == 400
    added.family_name = "Biene"
    added.save(update_fields=["family_name"])
    assert client.post(path, partial).status_code == 302
    saved = AssociationReport.objects.get(reference="Teil")
    assert set(saved.rows.values_list("member_id", flat=True)) == {first.pk, added.pk}
    again = client.get(path, query | {"predecessor": str(saved.pk)})
    assert len(again.context["comparison"]["unchanged"]) == 2
    assert len(again.context["comparison"]["not_in_projection"]) == 1
    assert client.post(path, partial).status_code == 400


def test_partial_selection_is_exact_and_bound_to_preview(request):
    _, _, _, campaign = request.getfixturevalue("annual_setup")
    actor, client = account("chain-selected", PermissionCode.PAYMENTS_MANAGE, PermissionCode.MEMBERS_READ)
    first, second = add_report_members(actor, campaign, 300, 302)
    path = reverse("payments:association_membership_report", args=[campaign.pk])
    query = {"stichtag": "2027-01-01", "recipient": "IVR", "kind": "full"}
    full_preview = client.get(path, query)
    data = {"reporting_date": query["stichtag"], "occurred_on": "2027-01-01", "recipient": "IVR",
            "kind": "full", "predecessor": "", "reference": "Voll", "confirm": "on", "original_reviewed": "on",
             "digest": full_preview.context["form"].initial["digest"], "action": "save"}
    data = prepare_confirmation(client, path, data)
    assert client.post(path, data | {"selected": [str(first.pk)]}).status_code == 400
    assert client.post(path, data).status_code == 302
    full = AssociationReport.objects.get(reference="Voll")
    first.family_name = second.family_name = "Geändert"
    first.save(update_fields=["family_name"])
    second.save(update_fields=["family_name"])
    query |= {"kind": "partial", "predecessor": str(full.pk)}
    initial = client.get(path, query)
    selection = query | {"action": "select", "selected": str(first.pk),
                         "digest": initial.context["form"].initial["digest"]}
    assert client.get(path, query | {"selected": str(first.pk)}).status_code == 400
    client.handler.enforce_csrf_checks = True
    assert client.post(path, selection).status_code == 403
    client.handler.enforce_csrf_checks = False
    preview = client.post(path, selection)
    assert preview.status_code == 200
    assert client.post(path, selection | {"action": "save"}).status_code == 400
    assert AssociationReport.objects.count() == 1
    second.family_name = "Zwischenstand"
    second.save(update_fields=["family_name"])
    assert client.post(path, selection).status_code == 400
    second.family_name = "Geändert"
    second.save(update_fields=["family_name"])
    partial = data | {"kind": "partial", "predecessor": str(full.pk), "reference": "Teil", "original_reviewed": "",
                      "occurred_on": "2027-01-02",
                      "selected": [str(first.pk)], "digest": preview.context["form"].initial["digest"]}
    partial = prepare_confirmation(client, path, partial)
    assert client.post(path, partial | {"selected": [str(second.pk)]}).status_code == 400
    assert client.post(path, partial | {"selected": ["invalid"]}).status_code == 400
    assert client.post(path, partial | {"selected": [str(first.pk), str(first.pk)]}).status_code == 400
    assert client.post(path, partial | {"occurred_on": "2027-01-01"}).status_code == 400
    assert client.post(path, partial).status_code == 302
    saved = AssociationReport.objects.get(reference="Teil")
    assert list(saved.rows.values_list("member_id", flat=True)) == [first.pk]
    comparison = client.get(path, query | {"predecessor": str(saved.pk)}).context["comparison"]
    assert [row["id"] for row in comparison["changed"]] == [str(second.pk)]
    assert [row["id"] for row in comparison["unchanged"]] == [str(first.pk)]


def test_only_one_known_full_root_per_recipient_and_campaign(request):
    actor, _, _, campaign = request.getfixturevalue("annual_setup")
    values = {"campaign": campaign, "actor": actor, "reporting_date": date(2027, 1, 1),
              "occurred_on": date(2027, 1, 1), "recipient": "IVR", "kind": AssociationReport.Kind.FULL}
    AssociationReport.objects.create(**values, reference="Erste")
    with pytest.raises(IntegrityError), transaction.atomic():
        AssociationReport.objects.create(**values, reference="Zweite")
    AssociationReport.objects.create(**(values | {"recipient": "Andere"}), reference="Andere")


def test_invalid_or_unknown_base_fails_closed(request):
    actor, _, _, campaign = request.getfixturevalue("annual_setup")
    _, client = account("chain-denial-manager", PermissionCode.PAYMENTS_MANAGE, PermissionCode.MEMBERS_READ)
    path = reverse("payments:association_membership_report", args=[campaign.pk])
    query = {"stichtag": "2027-01-01", "recipient": "IVR", "kind": "partial"}
    assert client.get(path, query).status_code == 400
    legacy = AssociationReport.objects.create(
        campaign=campaign, actor=actor, reporting_date=date(2027, 1, 1),
        occurred_on=date(2027, 1, 2), recipient="IVR", reference="Alt",
    )
    assert legacy.kind == AssociationReport.Kind.UNKNOWN
    assert client.get(path, {"bericht": legacy.pk}).status_code == 200
    assert client.get(path, query | {"predecessor": legacy.pk}).status_code == 400
    preview = client.get(path, query | {"kind": "full"})
    assert preview.status_code == 200
    assert preview.context["comparison"] is None
    assert preview.context["uncovered"] == [legacy]
    assert b"Vergleich offen" in preview.content
    assert b"Keine Vergleichsbasis" not in preview.content
    assert client.get(path, query | {"recipient": "Andere", "predecessor": legacy.pk}).status_code == 400
    assert AssociationReport.objects.filter(pk=legacy.pk, kind=AssociationReport.Kind.UNKNOWN).exists()


def test_report_options_are_scoped_to_recipient(request):
    actor, _, _, campaign = request.getfixturevalue("annual_setup")
    _, client = account("chain-recipient", PermissionCode.PAYMENTS_MANAGE, PermissionCode.MEMBERS_READ)
    for recipient in ("IVR", "Andere"):
        AssociationReport.objects.create(
            campaign=campaign, actor=actor, reporting_date=date(2027, 1, 1),
            occurred_on=date(2027, 1, 2), recipient=recipient, reference=recipient,
        )
    path = reverse("payments:association_membership_report", args=[campaign.pk])
    response = client.get(path, {"recipient": "IVR"})
    assert [report.recipient for report in response.context["reports"]] == ["IVR"]
    assert "Andere" not in response.content.decode()


@pytest.fixture
def anchor_setup(annual_setup, monkeypatch):
    _, _, _, campaign = annual_setup
    actor, client = account("anchor-manager", PermissionCode.PAYMENTS_MANAGE, PermissionCode.MEMBERS_READ)
    monkeypatch.setattr(reporting_clock, "today", lambda: date(2027, 1, 8))
    return actor, client, campaign, reverse("payments:association_membership_report", args=[campaign.pk])


def stored_report(actor, campaign, reference, **changes):
    return AssociationReport.objects.create(**({
        "campaign": campaign, "actor": actor, "recipient": "IVR", "reference": reference,
        "reporting_date": campaign.reference_date, "occurred_on": campaign.reference_date,
    } | changes))


def full_preview(client, path, *, predecessor=""):
    response = client.get(path, {"stichtag": "2027-01-01", "recipient": "IVR",
                                 "kind": "full", "predecessor": predecessor})
    assert response.status_code == 200
    return response


def full_submission(preview, **changes):
    return {
        "action": "save", "reporting_date": "2027-01-01", "occurred_on": "2027-01-03",
        "recipient": "IVR", "kind": "full", "predecessor": "", "reference": "Neuer Vollstand",
        "original_reviewed": "on", "confirm": "on", "digest": preview.context["form"].initial["digest"],
    } | changes


def test_partial_review_preserves_selection_and_correctable_inputs(anchor_setup):
    actor, client, campaign, path = anchor_setup
    members = add_report_members(actor, campaign, 800, 830)
    root = full_submission(full_preview(client, path), occurred_on="2027-01-01")
    assert client.post(path, prepare_confirmation(client, path, root)).status_code == 302
    full = AssociationReport.objects.get()
    Member.objects.filter(pk__in=[member.pk for member in members]).update(family_name="Geändert")

    query = {"stichtag": "2027-01-01", "recipient": "IVR", "kind": "partial", "predecessor": full.pk}
    initial = client.get(path, query)
    assert b"Ge\xc3\xa4ndert: 30" in initial.content
    assert b"vorschauseite=" not in initial.content
    current_table = initial.content.split(b"Aktueller Stand \xc2\xb7 30 Mitglieder", 1)[1]
    assert all(member.member_number.encode() in current_table for member in members)

    selected = [str(members[0].pk), str(members[-1].pk)]
    selection = query | {"action": "select", "selected": selected, "digest": initial.context["form"].initial["digest"]}
    client.handler.enforce_csrf_checks = True
    assert client.post(path, selection).status_code == 403
    csrf = {"csrfmiddlewaretoken": client.cookies["csrftoken"].value}
    empty_selection = client.post(path, selection | csrf | {"selected": []})
    assert empty_selection.status_code == 400
    assert b"Auswahl pr\xc3\xbcfen" in empty_selection.content
    preview = client.post(path, selection | csrf)
    assert preview.status_code == 200
    assert preview.context["form"].initial["reporting_date"] == campaign.reference_date
    assert [row["id"] for row in preview.context["included"]] == selected

    partial = full_submission(preview, kind="partial", occurred_on="2027-01-01", predecessor=full.pk,
                              selected=selected, reference="Teilbeleg 30", original_reviewed="") | csrf
    missing = client.post(path, partial | {"action": "prepare", "occurred_on": ""})
    assert missing.status_code == 400
    assert "occurred_on" in missing.context["form"].errors
    assert [row["id"] for row in missing.context["included"]] == selected

    retry = client.post(path, partial | {"action": "prepare"})
    assert retry.status_code == 400
    assert b"zeitliche Reihenfolge" in retry.content
    assert b'value="Teilbeleg 30"' in retry.content
    for member_id in selected:
        assert f'type="hidden" name="selected" value="{member_id}"'.encode() in retry.content
        assert member_id not in retry.wsgi_request.get_full_path()
    assert [row["id"] for row in retry.context["included"]] == selected
    assert retry.context["form"]["digest"].value() == partial["digest"]

    partial |= {"occurred_on": "2027-01-02"}
    confirmed = prepare_confirmation(client, path, partial)
    Member.objects.filter(pk=members[-1].pk).update(family_name="Veraltet")
    stale = client.post(path, confirmed)
    assert stale.status_code == 400
    assert b"Bitte die Vorschau erneut pr\xc3\xbcfen" in stale.content
    assert b'name="selected"' not in stale.content
    assert AssociationReport.objects.count() == 1

    Member.objects.filter(pk=members[-1].pk).update(family_name="Geändert")
    grants = DirectPermissionGrant.objects.filter(user=actor, permission=PermissionCode.PAYMENTS_MANAGE)
    grants.delete()
    assert client.post(path, confirmed).status_code == 403
    DirectPermissionGrant.objects.create(user=actor, permission=PermissionCode.PAYMENTS_MANAGE)
    assert client.post(path, confirmed).status_code == 302
    assert set(AssociationReport.objects.get(reference="Teilbeleg 30").rows.values_list("member_id", flat=True)) == {
        members[0].pk, members[-1].pk,
    }


def test_anchor_requires_exact_individual_coverage_and_preserves_legacy(anchor_setup):
    actor, client, campaign, path = anchor_setup
    member = add_report_members(actor, campaign, 700, 701)[0]
    legacy = stored_report(actor, campaign, "Alt-1")
    other_legacy = stored_report(actor, campaign, "Alt-2", occurred_on=date(2027, 1, 2))
    foreign_recipient = stored_report(actor, campaign, "Alt-3", recipient="ivr")
    other_year = ColonyReportingYear.objects.create(
        year=2026, reference_date=date(2026, 1, 1), opens_on=date(2026, 1, 1), closes_on=date(2026, 1, 31),
        recorded_by=actor,
    )
    foreign_year = stored_report(actor, other_year, "Alt-4")
    known = stored_report(actor, campaign, "Bekannt", recipient="Anderer Verband",
                          kind=AssociationReport.Kind.FULL, original_reviewed=True)
    legacy_row = AssociationReportRow.objects.create(
        report=legacy, member=member, snapshot={"id": str(member.pk), "historical": "Unverändert"},
    )
    before = list(AssociationReport.objects.order_by("pk").values())

    preview = full_preview(client, path)
    assert preview.context["comparison"] is None
    assert preview.context["uncovered"] == [legacy, other_legacy]
    assert 'name="original_reviewed" required' in preview.content.decode()
    for report in (legacy, other_legacy):
        assert f'name="coverage" value="{report.pk}" required' in preview.content.decode()
    assert client.get(path, {"recipient": "IVR", "kind": "full", "stichtag": "2027-01-01",
                             "coverage": legacy.pk}).status_code == 400
    ids = [str(legacy.pk), str(other_legacy.pk)]
    data = full_submission(preview, coverage=ids)
    for foreign_basis in (foreign_recipient, foreign_year, known):
        denied = client.post(path, data | {"action": "prepare", "predecessor": foreign_basis.pk})
        assert denied.status_code == 400
        assert "Einreichung abschließend bestätigen" not in denied.content.decode()
        assert foreign_basis.reference not in denied.content.decode()
    wrong_reports = [[ids[0], str(report.pk)] for report in (foreign_recipient, foreign_year, known)]
    for invalid in ([], ids[:1], ids + ids[:1], *wrong_reports):
        denied = client.post(path, data | {"action": "prepare", "coverage": invalid})
        assert denied.status_code == 400
        assert "Abdeckung jedes offenen Altberichts" in denied.content.decode()
    assert f'name="coverage" value="{ids[0]}" required checked' in denied.content.decode()
    assert f'name="coverage" value="{ids[1]}" required>' in denied.content.decode()
    assert client.post(path, data | {"action": "prepare", "original_reviewed": ""}).status_code == 400

    data = prepare_confirmation(client, path, data)
    for tampered in ({"coverage": ids[:1]}, {"original_reviewed": ""}, {"reporting_date": "2027-01-02"},
                     {"occurred_on": "2027-01-04"}, {"reference": "Andere Referenz"}):
        assert client.post(path, data | tampered).status_code == 400
    client.handler.enforce_csrf_checks = True
    assert client.post(path, data).status_code == 403
    client.handler.enforce_csrf_checks = False
    session = client.session
    marker = session.pop(mfa.MARKER)
    session.save()
    assert client.post(path, data).status_code == 403
    session[mfa.MARKER] = marker
    session.save()
    assert client.post(path, data).status_code == 302
    repeat = client.post(path, data)
    assert repeat.status_code == 400
    assert "Belegreferenz wurde bereits erfasst" in repeat.content.decode()
    anchor = AssociationReport.objects.get(reference=data["reference"])
    assert (anchor.kind, anchor.predecessor_id, anchor.actor, anchor.original_reviewed) == ("full", None, actor, True)
    assert anchor.created_at is not None
    assert set(anchor.legacy_coverage.values_list("legacy_report_id", flat=True)) == {legacy.pk, other_legacy.pk}
    assert list(AssociationReport.objects.exclude(pk=anchor.pk).order_by("pk").values()) == before
    legacy_row.refresh_from_db()
    assert legacy_row.snapshot == {"id": str(member.pk), "historical": "Unverändert"}
    audit = FeeAudit.objects.get(target_kind="association_report", target_id=anchor.pk)
    assert audit.actor == actor
    assert audit.before == {}
    assert audit.after["covered_count"] == 2
    assert audit.after["covered_reports"] == [{"id": legacy.pk, "reference": "Alt-1"},
                                              {"id": other_legacy.pk, "reference": "Alt-2"}]
    saved = client.get(path, {"bericht": anchor.pk}).content.decode()
    assert "eingereicht am" in saved and "Abgedeckte Altberichte" in saved
    with pytest.raises(IntegrityError), transaction.atomic():
        AssociationReportCoverage.objects.create(anchor=known, legacy_report=legacy)
    with pytest.raises(IntegrityError), transaction.atomic():
        AssociationReportCoverage.objects.create(anchor=anchor, legacy_report=anchor)


def test_uncovered_legacy_reopens_chain_until_later_attested_full_at_current_head(anchor_setup):
    actor, client, campaign, path = anchor_setup
    earlier = stored_report(actor, campaign, "Alt")
    root = full_submission(full_preview(client, path), occurred_on="2027-01-02", coverage=[str(earlier.pk)])
    assert client.post(path, prepare_confirmation(client, path, root)).status_code == 302
    first = AssociationReport.objects.get(reference=root["reference"])
    compare_query = {"stichtag": "2027-01-01", "recipient": "IVR", "kind": "partial", "predecessor": first.pk}
    compared = client.get(path, compare_query)
    assert compared.status_code == 200
    assert b"Neu: 0" in compared.content
    assert b"Keine Vergleichsbasis" not in compared.content

    preview = full_preview(client, path, predecessor=first.pk)
    stale = full_submission(preview, predecessor=first.pk, reference="Veraltet")
    stale = prepare_confirmation(client, path, stale)
    later = stored_report(actor, campaign, "Späterer Altbericht", occurred_on=date(2027, 1, 4))
    assert client.post(path, stale).status_code == 400
    assert client.get(path, compare_query).status_code == 400
    assert client.get(path, compare_query | {"kind": "full", "predecessor": ""}).status_code == 400
    preview = full_preview(client, path, predecessor=first.pk)
    assert preview.context["uncovered"] == [later]
    assert preview.context["comparison"] is None
    rescue = full_submission(preview, predecessor=first.pk, reference="Erneuter Vollstand", coverage=[str(later.pk)])
    for day in ("2027-01-03", "2027-01-04"):
        denied = client.post(path, rescue | {"action": "prepare", "occurred_on": day})
        assert denied.status_code == 400
        assert "zeitliche Reihenfolge" in denied.content.decode()
    rescue |= {"occurred_on": "2027-01-05"}
    reused = rescue | {"action": "prepare", "coverage": [str(earlier.pk), str(later.pk)]}
    assert client.post(path, reused).status_code == 400
    assert client.post(path, prepare_confirmation(client, path, rescue)).status_code == 302
    recovered = AssociationReport.objects.get(reference=rescue["reference"])
    assert recovered.predecessor == first
    assert recovered.legacy_coverage.get().legacy_report == later
    assert client.get(path, compare_query).status_code == 400

    member = add_report_members(actor, campaign, 701, 702)[0]
    current_query = compare_query | {"predecessor": recovered.pk}
    before = client.get(path, current_query)
    selection = client.post(path, current_query | {"action": "select", "selected": str(member.pk),
                                                    "digest": before.context["form"].initial["digest"]})
    submission = full_submission(selection, kind="partial", occurred_on="2027-01-06", predecessor=recovered.pk,
                                 selected=[str(member.pk)], reference="Nachmeldung", original_reviewed="")
    assert client.post(path, prepare_confirmation(client, path, submission)).status_code == 302
    partial = AssociationReport.objects.get(reference="Nachmeldung")
    assert partial.predecessor == recovered
    assert partial.rows.get().member == member
    assert client.get(path, current_query).status_code == 400
    next_full_preview = full_preview(client, path, predecessor=partial.pk)
    next_full = full_submission(next_full_preview, predecessor=partial.pk, occurred_on="2027-01-07",
                                original_reviewed="")
    prepare_confirmation(client, path, next_full, summary=f"Meldeart: Vollmeldung · Basis: {partial.reference}")
    with pytest.raises(IntegrityError), transaction.atomic():
        stored_report(actor, campaign, "Zweiter Nachfolger", kind=AssociationReport.Kind.FULL, predecessor=recovered)
    with pytest.raises(IntegrityError), transaction.atomic():
        stored_report(actor, campaign, "Teil mit Originalprüfung", kind=AssociationReport.Kind.PARTIAL,
                      predecessor=partial, original_reviewed=True)


def test_report_and_coverage_roll_back_if_exact_audit_cannot_be_recorded(anchor_setup, monkeypatch):
    actor, client, campaign, path = anchor_setup
    member = add_report_members(actor, campaign, 702, 703)[0]
    legacy = stored_report(actor, campaign, "Alt")
    data = full_submission(full_preview(client, path), coverage=[str(legacy.pk)])
    data = prepare_confirmation(client, path, data)
    real_create = FeeAudit.objects.create

    def fail_after_record(**kwargs):
        entry = real_create(**kwargs)
        assert AssociationReportCoverage.objects.get(legacy_report=legacy).anchor_id == entry.target_id
        assert AssociationReportRow.objects.get(report_id=entry.target_id).member == member
        raise ValidationError("Synthetischer Fehler beim Fachprotokoll.")

    with monkeypatch.context() as patch:
        patch.setattr(FeeAudit.objects, "create", fail_after_record)
        assert client.post(path, data).status_code == 400
    assert list(AssociationReport.objects.all()) == [legacy]
    assert not AssociationReportCoverage.objects.exists()
    assert not AssociationReportRow.objects.exists()
    assert not FeeAudit.objects.filter(target_kind="association_report").exists()
    assert client.post(path, data).status_code == 302


def test_stored_invalid_coverage_cannot_open_comparison(anchor_setup):
    actor, client, campaign, path = anchor_setup
    anchor = stored_report(actor, campaign, "Anker", kind=AssociationReport.Kind.FULL,
                           original_reviewed=True, occurred_on=date(2027, 1, 2))
    legacy = stored_report(actor, campaign, "Alt", recipient="Anderer Verband")
    AssociationReportCoverage.objects.create(anchor=anchor, legacy_report=legacy)
    assert client.get(path, {"stichtag": "2027-01-01", "recipient": "IVR",
                             "kind": "partial", "predecessor": anchor.pk}).status_code == 400
    assert client.get(path, {"stichtag": "2027-01-01", "recipient": legacy.recipient,
                             "kind": "full"}).status_code == 400
    assert legacy.reference not in client.get(path, {"bericht": anchor.pk}).content.decode()


def test_legacy_coverage_queries_do_not_grow_with_record_count(anchor_setup):
    actor, client, campaign, path = anchor_setup
    stored_report(actor, campaign, "Alt")
    with CaptureQueriesContext(connection) as small:
        assert len(full_preview(client, path).context["uncovered"]) == 1
    AssociationReport.objects.bulk_create([
        AssociationReport(campaign=campaign, actor=actor, recipient="IVR", reference=f"Alt-{i:04d}",
                          reporting_date=campaign.reference_date, occurred_on=campaign.reference_date)
        for i in range(99)
    ])
    with CaptureQueriesContext(connection) as large:
        preview = full_preview(client, path)
        assert len(preview.context["uncovered"]) == 100
    assert len(large) == len(small), (len(small), len(large))
    assert len(large) <= 90
    assert sum('FROM "fees_associationreportcoverage"' in query["sql"] for query in large) == 1
    assert connection.vendor == "postgresql"
