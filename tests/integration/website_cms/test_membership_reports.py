from concurrent.futures import ThreadPoolExecutor
from copy import copy
from datetime import date, datetime, timedelta
from datetime import timezone as datetime_timezone
from threading import Barrier

import pytest
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError, close_old_connections, connection, connections, transaction
from django.test import Client, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape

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
    assert response.status_code == 200, response.content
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


def create_report_campaign(actor):
    MembershipType.objects.get_or_create(
        key="ORDINARY",
        defaults={
            "name": "Ordentliche Mitgliedschaft",
            "statutory_class": MembershipType.StatutoryClass.ORDINARY,
            "colony_reporting_default": True,
        },
    )
    day = date(2027, 1, 1)
    return ColonyReportingYear.objects.create(
        year=day.year, reference_date=day, opens_on=day, closes_on=date(2027, 12, 31), recorded_by=actor,
    )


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


def test_legacy_report_attestation_requires_full_signed_review_and_writes_separate_evidence(request, monkeypatch):
    actor, _, _, campaign = request.getfixturevalue("annual_setup")
    manager_user, manager = account("legacy-attestation-manager", PermissionCode.PAYMENTS_MANAGE,
                                    PermissionCode.MEMBERS_READ)
    _, other_manager = account("legacy-attestation-other-manager", PermissionCode.PAYMENTS_MANAGE,
                               PermissionCode.MEMBERS_READ)
    members = add_report_members(actor, campaign, 710, 736)
    path = reverse("payments:association_membership_report", args=[campaign.pk])
    filters = {"stichtag": "2027-01-01", "recipient": "Legacy-IVR", "kind": "full"}
    preview = manager.get(path, filters)
    data = {
        "action": "save", "reporting_date": filters["stichtag"], "occurred_on": "2027-01-02",
        "recipient": filters["recipient"], "kind": "full", "predecessor": "",
        "reference": "Extern-Legacy-1", "original_reviewed": "on", "confirm": "on",
        "digest": preview.context["form"].initial["digest"],
    }
    assert manager.post(path, prepare_confirmation(manager, path, data)).status_code == 302
    report = AssociationReport.objects.get(reference="Extern-Legacy-1")
    report.snapshot_count = None
    report.snapshot_digest = None
    report.snapshot_digest_version = None
    report.snapshot_key_id = None
    report.snapshot_evidence_status = "legacy"
    report.save(update_fields=[
        "snapshot_count", "snapshot_digest", "snapshot_digest_version",
        "snapshot_key_id", "snapshot_evidence_status",
    ])
    before_rows = list(report.rows.order_by("pk").values_list("pk", "member_id", "snapshot"))
    expected_count = len(before_rows)
    review_path = reverse("payments:association_report_attestation", args=[campaign.pk, report.pk])
    page = manager.get(review_path)
    assert page.status_code == 200
    assert all(f"Mitglied-ID {member.pk}" in page.content.decode() for member in members)
    assert "<pre" in page.content.decode() and "&quot;family_name&quot;" in page.content.decode()
    assert report.created_at.isoformat() in page.content.decode()
    assert "&quot;original_reviewed&quot;: true" in page.content.decode()
    assert "&quot;snapshot_evidence_status&quot;: &quot;legacy&quot;" in page.content.decode()
    assert len(page.context["review_rows"]) == expected_count
    initial_review_token = page.context["review_token"]
    csrf_client = Client(enforce_csrf_checks=True)
    csrf_client.cookies = manager.cookies.copy()
    assert csrf_client.post(review_path, {
        "action": "prepare", "external_reference": "Originalordner 2027 / Blatt 4",
        "external_count": expected_count, "confirm_all": "on", "review_token": initial_review_token,
    }).status_code == 403
    cross_actor = other_manager.post(review_path, {
        "action": "prepare", "external_reference": "Originalordner 2027 / Blatt 4",
        "external_count": expected_count, "confirm_all": "on", "review_token": initial_review_token,
    })
    assert cross_actor.status_code == 400
    assert cross_actor.context["restart_required"] is True
    review_for_expiry = membership_reports.legacy_report_review_data(campaign, report)
    real_time = membership_reports.signing.time.time
    with monkeypatch.context() as patch:
        patch.setattr(
            membership_reports.signing.time, "time",
            lambda: real_time() + membership_reports.LEGACY_ATTESTATION_TOKEN_AGE + 1,
        )
        with pytest.raises(ValidationError, match="ungültig oder abgelaufen"):
            membership_reports.verify_legacy_review_token(
                initial_review_token, page.wsgi_request, campaign, report,
                review_for_expiry, manager_user,
            )
    row = report.rows.order_by("pk").last()
    stored_snapshot = row.snapshot
    row.snapshot = stored_snapshot | {"family_name": "nach Anzeige geändert"}
    row.save(update_fields=["snapshot"])

    stale_before_prepare = manager.post(review_path, {
        "action": "prepare", "external_reference": "Originalordner 2027 / Blatt 4",
        "external_count": expected_count, "confirm_all": "on", "review_token": initial_review_token,
    })
    assert stale_before_prepare.status_code == 400
    assert stale_before_prepare.context["restart_required"] is True
    assert not FeeAudit.objects.filter(
        target_kind="association_report", target_id=report.pk, action="attest_original",
    ).exists()
    row.snapshot = stored_snapshot
    row.save(update_fields=["snapshot"])
    page = manager.get(review_path)
    assert page.status_code == 200
    review_token = page.context["review_token"]

    prepared = manager.post(review_path, {
        "action": "prepare", "external_reference": "Originalordner 2027 / Blatt 4",
        "external_count": expected_count, "confirm_all": "on", "review_token": review_token,
    })
    assert prepared.status_code == 200, prepared.context.get("error") if prepared.context else prepared.content
    token = prepared.context["confirmation"]["token"]
    assert "Das Portal" in prepared.content.decode()
    mismatch = manager.post(review_path, {
        "action": "prepare", "external_reference": "Originalordner 2027 / Blatt 4",
        "external_count": expected_count + 1, "confirm_all": "on", "review_token": review_token,
    })
    assert mismatch.status_code == 400
    row = report.rows.order_by("pk").first()
    stored_snapshot = row.snapshot
    row.snapshot = stored_snapshot | {"family_name": "zwischenzeitlich geändert"}
    row.save(update_fields=["snapshot"])
    stale = manager.post(review_path, {
        "action": "save", "token": token, "review_token": review_token, "confirm": "on",
    })
    assert stale.status_code == 400
    assert "Prüfstand" in stale.context["error"]
    report.refresh_from_db()
    assert report.snapshot_evidence_status == "legacy"
    row.snapshot = stored_snapshot
    row.save(update_fields=["snapshot"])
    assert manager.post(review_path, {
        "action": "save", "token": token, "review_token": review_token, "confirm": "",
    }).status_code == 400
    assert AssociationReport.objects.get(pk=report.pk).snapshot_evidence_status == "legacy"
    DirectPermissionGrant.objects.filter(user=manager_user).update(revoked_at=timezone.now())
    assert manager.post(review_path, {
        "action": "save", "token": token, "review_token": review_token, "confirm": "on",
    }).status_code == 403
    DirectPermissionGrant.objects.filter(user=manager_user).update(revoked_at=None)

    assert manager.post(review_path, {
        "action": "save", "token": token, "review_token": review_token, "confirm": "on",
    }).status_code == 302
    report.refresh_from_db()
    assert report.snapshot_evidence_status == "verified"
    assert report.snapshot_count == expected_count
    assert report.snapshot_digest_version == 2
    assert list(report.rows.order_by("pk").values_list("pk", "member_id", "snapshot")) == before_rows
    audit = FeeAudit.objects.get(
        target_kind="association_report", target_id=report.pk, action="attest_original",
    )
    assert audit.after["external_original_reference"] == "Originalordner 2027 / Blatt 4"
    assert audit.after["manual_external_original_attestation"] is True
    assert audit.after["portal_independently_verified_original"] is False
    assert manager.post(review_path, {
        "action": "save", "token": token, "review_token": review_token, "confirm": "on",
    }).status_code == 400
    assert FeeAudit.objects.filter(
        target_kind="association_report", target_id=report.pk, action="attest_original",
    ).count() == 1


def test_legacy_review_renders_complete_escaped_snapshots_and_metadata(request, monkeypatch):
    actor, _, _, campaign = request.getfixturevalue("annual_setup")
    monkeypatch.setattr(reporting_clock, "today", lambda: date(2028, 1, 2))
    _, manager = account("legacy-render-manager", PermissionCode.PAYMENTS_MANAGE, PermissionCode.MEMBERS_READ)
    members = add_report_members(actor, campaign, 990, 992)
    report = AssociationReport.objects.create(
        campaign=campaign, actor=actor, reporting_date=date(2027, 1, 1),
        occurred_on=date(2027, 1, 2), recipient="Legacy-render", reference="Original <Nachweis>",
        kind=AssociationReport.Kind.FULL, original_reviewed=True, snapshot_evidence_status="legacy",
    )
    snapshots = []
    for member, count in zip(members, (None, 0), strict=True):
        snapshot = {
            "id": str(member.pk), "member_number": member.member_number,
            "given_names": "Lang" * 60 + '<script>alert("x")</script>',
            "family_name": "Biene & Co", "organization_name": "", "person_kind": "adult",
            "effective_status": "active", "type_name": None, "count": count,
            "revision_id": None if count is None else 42, "selection_id": 17,
            "insurance": None if count is None else [{"id": 9, "name": "Schutz <A>"}],
        }
        AssociationReportRow.objects.create(report=report, member=member, snapshot=snapshot)
        snapshots.append(snapshot)
    page = manager.get(reverse("payments:association_report_attestation", args=[campaign.pk, report.pk]))
    assert page.status_code == 200
    html = page.content.decode()
    assert "Unbekannt (null)" in html and ">0</td>" in html
    assert "&lt;script&gt;" in html and "<script>alert" not in html
    assert "Schutz &lt;A&gt;" in html
    assert report.created_at.isoformat() in html
    assert "&quot;original_reviewed&quot;: true" in html
    assert escape(page.context["report_metadata_json"]) in html
    assert escape(page.context["chain_metadata_json"]) in html
    assert len(page.context["review_rows"]) == len(snapshots)
    for entry, snapshot in zip(page.context["review_rows"], snapshots, strict=True):
        assert entry["row"].snapshot == snapshot
        assert escape(entry["snapshot_json"]) in html
        assert "Mitglied-ID " + str(entry["row"].member_id) in html
    assert html.count("<details><summary>Exakte Felder anzeigen</summary>") == 2


def test_legacy_empty_full_is_attestable_but_empty_partial_and_impossible_dates_are_not(request, monkeypatch):
    actor, _, _, campaign = request.getfixturevalue("annual_setup")
    monkeypatch.setattr(reporting_clock, "today", lambda: date(2028, 1, 2))
    _, manager = account("legacy-empty-attestation-manager", PermissionCode.PAYMENTS_MANAGE,
                         PermissionCode.MEMBERS_READ)
    empty_full = AssociationReport.objects.create(
        campaign=campaign, actor=actor, reporting_date=date(2027, 1, 1),
        occurred_on=date(2027, 1, 2), recipient="Legacy-empty-IVR", reference="Legacy-empty-full",
        kind=AssociationReport.Kind.FULL, original_reviewed=True,
        snapshot_evidence_status="legacy",
    )
    path = reverse(
        "payments:association_report_attestation", args=[campaign.pk, empty_full.pk],
    )
    page = manager.get(path)
    assert page.status_code == 200
    assert page.context["review_count"] == 0
    prepared = manager.post(path, {
        "action": "prepare", "external_reference": "Leeres Original 2027",
        "external_count": 0, "confirm_all": "on", "review_token": page.context["review_token"],
    })
    assert prepared.status_code == 200, prepared.context.get("error") if prepared.context else prepared.content
    confirmation = prepared.context["confirmation"]
    assert manager.post(path, {
        "action": "save", "token": confirmation["token"],
        "review_token": confirmation["source_review_token"], "confirm": "on",
    }).status_code == 302
    empty_full.refresh_from_db()
    assert empty_full.snapshot_evidence_status == "verified"
    assert empty_full.snapshot_count == 0

    empty_partial = AssociationReport.objects.create(
        campaign=campaign, actor=actor, reporting_date=date(2027, 1, 1),
        occurred_on=date(2027, 1, 3), recipient="Legacy-empty-IVR", reference="Legacy-empty-partial",
        kind=AssociationReport.Kind.PARTIAL, predecessor=empty_full, original_reviewed=False,
        snapshot_evidence_status="legacy",
    )
    partial_page = manager.get(reverse(
        "payments:association_report_attestation", args=[campaign.pk, empty_partial.pk],
    ))
    assert partial_page.status_code == 400
    assert "Teilmeldung ohne gespeicherte Fälle" in partial_page.context["error"]

    impossible = AssociationReport.objects.create(
        campaign=campaign, actor=actor, reporting_date=date(2028, 1, 1),
        occurred_on=date(2028, 1, 2), recipient="Legacy-invalid-date", reference="Future-year",
        kind=AssociationReport.Kind.FULL, original_reviewed=True,
        snapshot_evidence_status="legacy",
    )
    impossible_page = manager.get(reverse(
        "payments:association_report_attestation", args=[campaign.pk, impossible.pk],
    ))
    assert impossible_page.status_code == 400
    assert "Meldejahr oder zeitliche Reihenfolge" in impossible_page.context["error"]
    impossible.reporting_date = date(2027, 1, 2)
    impossible.occurred_on = date(2027, 1, 1)
    impossible.save(update_fields=["reporting_date", "occurred_on"])
    earlier_page = manager.get(reverse(
        "payments:association_report_attestation", args=[campaign.pk, impossible.pk],
    ))
    assert earlier_page.status_code == 400
    assert "Meldejahr oder zeitliche Reihenfolge" in earlier_page.context["error"]


@pytest.mark.parametrize("attest_second_first", [False, True])
def test_legacy_full_chain_reports_can_be_attested_independently(request, attest_second_first, monkeypatch):
    actor, _, _, campaign = request.getfixturevalue("annual_setup")
    monkeypatch.setattr(reporting_clock, "today", lambda: date(2028, 1, 2))
    _, manager = account(
        f"legacy-chain-manager-{attest_second_first}",
        PermissionCode.PAYMENTS_MANAGE, PermissionCode.MEMBERS_READ,
    )
    first = AssociationReport.objects.create(
        campaign=campaign, actor=actor, reporting_date=date(2027, 1, 1),
        occurred_on=date(2027, 1, 2), recipient=f"Legacy-chain-{attest_second_first}",
        reference=f"Legacy-chain-first-{attest_second_first}", kind=AssociationReport.Kind.FULL,
        original_reviewed=True, snapshot_evidence_status="legacy",
    )
    second = AssociationReport.objects.create(
        campaign=campaign, actor=actor, reporting_date=date(2027, 1, 1),
        occurred_on=date(2027, 1, 3), recipient=first.recipient,
        reference=f"Legacy-chain-second-{attest_second_first}", kind=AssociationReport.Kind.FULL,
        predecessor=first, original_reviewed=True, snapshot_evidence_status="legacy",
    )

    def attest(report):
        path = reverse(
            "payments:association_report_attestation", args=[campaign.pk, report.pk],
        )
        page = manager.get(path)
        assert page.status_code == 200, page.context.get("error")
        prepared = manager.post(path, {
            "action": "prepare", "external_reference": f"Original-{report.reference}",
            "external_count": 0, "confirm_all": "on",
            "review_token": page.context["review_token"],
        })
        assert prepared.status_code == 200, prepared.context.get("error")
        confirmation = prepared.context["confirmation"]
        return manager.post(path, {
            "action": "save", "token": confirmation["token"],
            "review_token": confirmation["source_review_token"], "confirm": "on",
        })

    reports = [first, second]
    with pytest.raises(ValidationError, match="Integritätsnachweis"):
        membership_reports.previous_snapshot(campaign, first.recipient, reports, second.pk)
    order = [second, first] if attest_second_first else [first, second]
    remaining = order[1]
    remaining_path = reverse(
        "payments:association_report_attestation", args=[campaign.pk, remaining.pk],
    )
    stale_page = manager.get(remaining_path)
    assert stale_page.status_code == 200
    assert attest(order[0]).status_code == 302
    with pytest.raises(ValidationError, match="Integritätsnachweis"):
        membership_reports.previous_snapshot(campaign, first.recipient, reports, second.pk)
    stale_prepare = manager.post(remaining_path, {
        "action": "prepare", "external_reference": f"Original-{remaining.reference}",
        "external_count": 0, "confirm_all": "on",
        "review_token": stale_page.context["review_token"],
    })
    assert stale_prepare.status_code == 400
    assert stale_prepare.context["restart_required"] is True
    assert attest(remaining).status_code == 302
    first.refresh_from_db()
    second.refresh_from_db()
    assert first.snapshot_evidence_status == second.snapshot_evidence_status == "verified"
    snapshot, _ = membership_reports.previous_snapshot(
        campaign, first.recipient, reports, second.pk,
    )
    assert snapshot == {}


def test_snapshot_rows_require_matching_count_digest_and_complete_payload(request):
    actor, _, _, campaign = request.getfixturevalue("annual_setup")
    _, client = account("report-integrity", PermissionCode.PAYMENTS_MANAGE, PermissionCode.MEMBERS_READ)
    members = add_report_members(actor, campaign, 700, 702)
    path = reverse("payments:association_membership_report", args=[campaign.pk])
    filters = {"stichtag": "2027-01-01", "recipient": "Integritaetsprobe", "kind": "full"}
    preview = client.get(path, filters)
    data = {"action": "save", "reporting_date": filters["stichtag"], "occurred_on": "2027-01-01",
            "recipient": filters["recipient"], "kind": "full", "predecessor": "", "reference": "Voll",
            "original_reviewed": "on", "confirm": "on", "digest": preview.context["form"].initial["digest"]}
    assert client.post(path, prepare_confirmation(client, path, data)).status_code == 302
    report = AssociationReport.objects.get(reference="Voll")
    assert report.snapshot_count == len(preview.context["rows"])
    assert len(report.snapshot_digest) == 64
    baseline = FeeAudit.objects.get(target_kind="association_report", target_id=report.pk).after
    followup = filters | {"kind": "partial", "predecessor": str(report.pk)}
    assert client.get(path, followup).context["comparison"]["unchanged"]

    removed_snapshot = report.rows.get(member=members[0]).snapshot
    report.rows.filter(member=members[0]).delete()
    rejected = client.get(path, followup)
    assert rejected.status_code == 400
    assert "unvollständig oder beschädigt" in rejected.context["error"]
    assert report.rows.count() == 1
    assert FeeAudit.objects.get(target_kind="association_report", target_id=report.pk).after == baseline
    AssociationReportRow.objects.create(report=report, member=members[0], snapshot=removed_snapshot)

    row = report.rows.get(member=members[1])
    snapshot = row.snapshot
    row.snapshot = snapshot | {"family_name": "manipuliert"}
    row.save(update_fields=["snapshot"])
    rejected = client.get(path, followup)
    assert rejected.status_code == 400
    assert "unvollständig oder beschädigt" in rejected.context["error"]
    row.snapshot = snapshot | {"unexpected": "field"}
    row.save(update_fields=["snapshot"])
    rejected = client.get(path, followup)
    assert rejected.status_code == 400
    assert "beschädigte oder unvollständige Angaben" in rejected.context["error"]


def test_snapshot_with_unresolved_membership_type_round_trips_as_unknown(request):
    actor, _, _, campaign = request.getfixturevalue("annual_setup")
    _, client = account("report-unknown-type", PermissionCode.PAYMENTS_MANAGE, PermissionCode.MEMBERS_READ)
    member = add_report_members(actor, campaign, 705, 706)[0]
    member.memberships.update(valid_from=date(2027, 1, 2))
    path = reverse("payments:association_membership_report", args=[campaign.pk])
    preview = full_preview(client, path, recipient="Ungeklärter Typ")
    assert preview.context["rows"][0]["type_name"] is None
    data = full_submission(
        preview, recipient="Ungeklärter Typ", occurred_on="2027-01-01", reference="Typ unbekannt",
    )
    assert client.post(path, prepare_confirmation(client, path, data)).status_code == 302
    report = AssociationReport.objects.get(reference="Typ unbekannt")
    assert report.rows.get(member=member).snapshot["type_name"] is None
    response = client.get(path, {
        "stichtag": "2027-01-01", "recipient": report.recipient, "kind": "partial",
        "predecessor": report.pk,
    })
    assert response.status_code == 200
    assert response.context["comparison"]["unchanged"][0]["id"] == str(member.pk)


def test_historical_known_report_without_provenance_fails_closed(request):
    actor, _, _, campaign = request.getfixturevalue("annual_setup")
    _, client = account("report-unproven-legacy", PermissionCode.PAYMENTS_MANAGE, PermissionCode.MEMBERS_READ)
    legacy = AssociationReport.objects.create(
        campaign=campaign, actor=actor, reporting_date=date(2027, 1, 1),
        occurred_on=date(2027, 1, 1), recipient="Ungepruefter Altbestand", reference="Alt",
        kind=AssociationReport.Kind.FULL, original_reviewed=True, snapshot_evidence_status="legacy",
    )
    path = reverse("payments:association_membership_report", args=[campaign.pk])
    response = client.get(path, {"stichtag": "2027-01-01", "recipient": legacy.recipient,
                                 "kind": "partial", "predecessor": legacy.pk})
    assert response.status_code == 400
    assert "fehlt ein geprüfter Integritätsnachweis" in response.context["error"]
    assert client.get(path, {"bericht": legacy.pk}).status_code == 200
    assert legacy.kind == AssociationReport.Kind.FULL
    assert legacy.snapshot_count is None and legacy.snapshot_digest is None


def test_legitimate_empty_full_report_has_verifiable_provenance(request):
    actor, _, _, campaign = request.getfixturevalue("annual_setup")
    _, client = account("report-empty-full", PermissionCode.PAYMENTS_MANAGE, PermissionCode.MEMBERS_READ)
    Membership.objects.filter(valid_from=campaign.reference_date).update(valid_from=date(2027, 1, 2))
    MembershipStatusPeriod.objects.filter(valid_from=campaign.reference_date).update(valid_from=date(2027, 1, 2))
    path = reverse("payments:association_membership_report", args=[campaign.pk])
    filters = {"stichtag": "2027-01-01", "recipient": "Leere Vollmeldung", "kind": "full"}
    preview = client.get(path, filters)
    assert preview.context["rows"] == []
    data = {"action": "save", "reporting_date": filters["stichtag"], "occurred_on": "2027-01-01",
            "recipient": filters["recipient"], "kind": "full", "predecessor": "", "reference": "Leer",
            "original_reviewed": "on", "confirm": "on", "digest": preview.context["form"].initial["digest"]}
    assert client.post(path, prepare_confirmation(client, path, data)).status_code == 302
    report = AssociationReport.objects.get(reference="Leer")
    assert report.snapshot_count == 0
    assert report.snapshot_digest == membership_reports.snapshot_digest(
        report, [], key=dict(settings.MEMBERSHIP_REPORT_HMAC_KEYS)["test-key"],
    )
    comparison = client.get(
        path, filters | {"kind": "partial", "predecessor": str(report.pk)},
    )
    assert comparison.status_code == 200
    assert comparison.context["comparison"]["added"] == []


def test_snapshot_provenance_database_constraint_rejects_partial_null_pairs(request):
    actor, _, _, campaign = request.getfixturevalue("annual_setup")
    values = {
        "campaign": campaign, "actor": actor, "reporting_date": date(2027, 1, 1),
        "occurred_on": date(2027, 1, 1), "recipient": "Constraint", "reference": "Teilweise",
        "kind": AssociationReport.Kind.FULL, "original_reviewed": True,
    }
    with pytest.raises(IntegrityError), transaction.atomic():
        AssociationReport.objects.create(
            **values, snapshot_evidence_status="legacy", snapshot_count=0,
        )
    with pytest.raises(IntegrityError), transaction.atomic():
        AssociationReport.objects.create(
            **(values | {"reference": "Ungeprüft"}), snapshot_evidence_status="verified",
            snapshot_count=0, snapshot_digest=None, snapshot_digest_version=2,
            snapshot_key_id="0123456789abcdef",
        )
    with pytest.raises(IntegrityError), transaction.atomic():
        AssociationReport.objects.create(
            **(values | {"reference": "Nullversion"}), snapshot_evidence_status="verified",
            snapshot_count=0, snapshot_digest="0" * 64, snapshot_digest_version=None,
            snapshot_key_id="0123456789abcdef",
        )


def test_snapshot_integrity_survives_independent_key_rotation(request):
    actor, _, _, campaign = request.getfixturevalue("annual_setup")
    user, client = account("report-key-rotation", PermissionCode.PAYMENTS_MANAGE, PermissionCode.MEMBERS_READ)
    member = add_report_members(actor, campaign, 710, 711)[0]
    path = reverse("payments:association_membership_report", args=[campaign.pk])
    filters = {"stichtag": "2027-01-01", "recipient": "Keyrotation", "kind": "full"}
    preview = client.get(path, filters)
    data = {"action": "save", "reporting_date": filters["stichtag"], "occurred_on": "2027-01-01",
            "recipient": filters["recipient"], "kind": "full", "predecessor": "", "reference": "Original",
            "original_reviewed": "on", "confirm": "on", "digest": preview.context["form"].initial["digest"]}
    assert client.post(path, prepare_confirmation(client, path, data)).status_code == 302
    report = AssociationReport.objects.get(reference="Original")
    count, digest, key_id = report.snapshot_count, report.snapshot_digest, report.snapshot_key_id
    old_key = dict(settings.MEMBERSHIP_REPORT_HMAC_KEYS)["test-key"]

    def relogin():
        client.force_login(user)
        session = client.session
        session[mfa.MARKER] = {
            "user": user.pk, "epoch": user.mfa_epoch, "at": int(timezone.now().timestamp()),
        }
        session.save()

    with override_settings(MEMBERSHIP_REPORT_HMAC_KEYS=[("rotated", b"r" * 32)]):
        relogin()
        assert client.get(path, filters | {"kind": "partial", "predecessor": str(report.pk)}).status_code == 400
    with override_settings(MEMBERSHIP_REPORT_HMAC_KEYS=[("rotated", b"r" * 32), ("test-key", old_key)]):
        relogin()
        response = client.get(path, filters | {"kind": "partial", "predecessor": str(report.pk)})
        assert response.status_code == 200
        assert response.context["comparison"]["unchanged"][0]["id"] == str(member.pk)
    report.refresh_from_db()
    assert (report.snapshot_count, report.snapshot_digest, report.snapshot_key_id) == (count, digest, key_id)


def test_snapshot_hmac_binds_report_identity_chain_metadata_and_coverage(request):
    actor, _, _, campaign = request.getfixturevalue("annual_setup")
    _, campaign_client = account("report-context-binding", PermissionCode.PAYMENTS_MANAGE, PermissionCode.MEMBERS_READ)
    Membership.objects.filter(valid_from__lte=campaign.reference_date).update(valid_from=date(2027, 1, 2))
    MembershipStatusPeriod.objects.filter(valid_from__lte=campaign.reference_date).update(
        valid_from=date(2027, 1, 2),
    )
    root = create_verified_empty_report(
        campaign=campaign, actor=actor, reporting_date=date(2027, 1, 1), occurred_on=date(2027, 1, 2),
        recipient="Kontext-A", reference="Kontext-Root",
    )
    successor = create_verified_empty_report(
        campaign=campaign, actor=actor, reporting_date=date(2027, 1, 2), occurred_on=date(2027, 1, 3),
        recipient="Kontext-A", reference="Kontext-Child", predecessor=root,
    )
    recipient_root = create_verified_empty_report(
        campaign=campaign, actor=actor, reporting_date=date(2027, 1, 1), occurred_on=date(2027, 1, 2),
        recipient="Kontext-B", reference="Kontext-B-Root",
    )
    other_campaign = ColonyReportingYear.objects.create(
        year=2026, reference_date=date(2026, 1, 1), opens_on=date(2026, 1, 1),
        closes_on=date(2026, 12, 31), recorded_by=actor,
    )
    other_year_root = create_verified_empty_report(
        campaign=other_campaign, actor=actor, reporting_date=date(2026, 1, 1), occurred_on=date(2026, 1, 2),
        recipient="Kontext-A", reference="Kontext-2026",
    )

    def assert_chain_denied(report, recipient, *, year=2027):
        report_path = reverse("payments:association_membership_report", args=[report.campaign_id])
        response = campaign_client.get(report_path, {
            "stichtag": f"{year}-01-01", "recipient": recipient, "kind": "partial",
            "predecessor": report.pk,
        })
        assert response.status_code == 400

    original_evidence = (successor.snapshot_count, successor.snapshot_digest,
                         successor.snapshot_digest_version, successor.snapshot_key_id)
    AssociationReport.objects.filter(pk=successor.pk).update(
        snapshot_count=root.snapshot_count, snapshot_digest=root.snapshot_digest,
        snapshot_digest_version=root.snapshot_digest_version, snapshot_key_id=root.snapshot_key_id,
    )
    assert_chain_denied(successor, "Kontext-A")
    AssociationReport.objects.filter(pk=successor.pk).update(
        snapshot_count=original_evidence[0], snapshot_digest=original_evidence[1],
        snapshot_digest_version=original_evidence[2], snapshot_key_id=original_evidence[3],
    )

    for target, recipient, year in (
        (recipient_root, "Kontext-B", 2027),
        (other_year_root, "Kontext-A", 2026),
    ):
        AssociationReport.objects.filter(pk=target.pk).update(
            snapshot_count=root.snapshot_count, snapshot_digest=root.snapshot_digest,
            snapshot_digest_version=root.snapshot_digest_version, snapshot_key_id=root.snapshot_key_id,
        )
        assert_chain_denied(target, recipient, year=year)

    root.refresh_from_db()
    before = membership_reports.snapshot_digest(root, [], key=dict(settings.MEMBERSHIP_REPORT_HMAC_KEYS)["test-key"])
    context_changes = (
        ("pk", root.pk + 100000), ("campaign_id", other_campaign.pk), ("recipient", "Other"),
        ("kind", AssociationReport.Kind.PARTIAL), ("predecessor_id", successor.pk),
        ("reporting_date", date(2027, 1, 5)), ("occurred_on", date(2027, 1, 5)),
        ("reference", "Other reference"), ("original_reviewed", False), ("snapshot_count", 1),
        ("snapshot_digest_version", 3), ("snapshot_key_id", "other-key"),
    )
    for field, value in context_changes:
        altered = copy(root)
        setattr(altered, field, value)
        assert membership_reports.snapshot_digest(
            altered, [], key=dict(settings.MEMBERSHIP_REPORT_HMAC_KEYS)["test-key"],
        ) != before, field
    for field, value in (("reference", "Geänderte Referenz"),
                         ("reporting_date", date(2027, 1, 5))):
        AssociationReport.objects.filter(pk=root.pk).update(**{field: value})
        root.refresh_from_db()
        assert membership_reports.snapshot_digest(
            root, [], key=dict(settings.MEMBERSHIP_REPORT_HMAC_KEYS)["test-key"],
        ) != before
        assert_chain_denied(root, "Kontext-A")
        AssociationReport.objects.filter(pk=root.pk).update(**{
            field: "Kontext-Root" if field == "reference" else date(2027, 1, 1),
        })
    root.refresh_from_db()

    legacy = stored_report(actor, campaign, "Kontext-Alt", occurred_on=date(2026, 12, 31))
    coverage_anchor = create_verified_empty_report(
        campaign=campaign, actor=actor, reporting_date=date(2027, 1, 1), occurred_on=date(2027, 1, 4),
        recipient="Kontext-Coverage", reference="Kontext-Coverage-Root", coverage=(legacy,),
    )
    coverage_digest = coverage_anchor.snapshot_digest
    AssociationReport.objects.filter(pk=legacy.pk).update(reference="Geänderter Altbeleg")
    assert membership_reports.snapshot_digest(
        coverage_anchor, [], key=dict(settings.MEMBERSHIP_REPORT_HMAC_KEYS)["test-key"],
    ) != coverage_digest
    AssociationReport.objects.filter(pk=legacy.pk).update(reference="Kontext-Alt")
    AssociationReportCoverage.objects.filter(anchor=coverage_anchor).delete()
    coverage_anchor.refresh_from_db()
    assert membership_reports.snapshot_digest(
        coverage_anchor, [], key=dict(settings.MEMBERSHIP_REPORT_HMAC_KEYS)["test-key"],
    ) != coverage_digest
    assert_chain_denied(coverage_anchor, "Kontext-Coverage")


@pytest.mark.django_db(transaction=True)
def test_report_count_boundary_is_serialized_and_rejects_second_http_write(local_cms, monkeypatch):
    actor, first_client = account(
        "report-boundary-writer-a", PermissionCode.PAYMENTS_MANAGE, PermissionCode.MEMBERS_READ,
    )
    campaign = create_report_campaign(actor)
    path = reverse("payments:association_membership_report", args=[campaign.pk])
    _, second_client = account("report-boundary-racer", PermissionCode.PAYMENTS_MANAGE, PermissionCode.MEMBERS_READ)
    monkeypatch.setattr(reporting_clock, "today", lambda: date(2028, 1, 2))
    head = None
    for index in range(membership_reports.MAX_REPORTS - 1):
        head = AssociationReport.objects.create(
            campaign=campaign, actor=actor, reporting_date=campaign.reference_date,
            occurred_on=campaign.reference_date + timedelta(days=index), recipient="Grenze-Berichte",
            reference=f"Synth-{index}", kind=AssociationReport.Kind.UNKNOWN,
            original_reviewed=False, snapshot_evidence_status="legacy",
        )
        head.kind = AssociationReport.Kind.FULL
        head.predecessor_id = None if index == 0 else AssociationReport.objects.get(
            campaign=campaign, recipient="Grenze-Berichte", reference=f"Synth-{index - 1}",
        ).pk
        head.original_reviewed = index == 0
        head.snapshot_count = 0
        head.snapshot_digest_version = 2
        head.snapshot_key_id = "test-key"
        head.snapshot_evidence_status = "verified"
        head.snapshot_digest = membership_reports.snapshot_digest(
            head, [], key=dict(settings.MEMBERSHIP_REPORT_HMAC_KEYS)["test-key"],
        )
        head.save(update_fields=[
            "kind", "predecessor", "original_reviewed", "snapshot_count", "snapshot_digest",
            "snapshot_digest_version", "snapshot_key_id", "snapshot_evidence_status",
        ])
    filters = {"stichtag": "2027-01-01", "recipient": "Grenze-Berichte",
               "kind": "full", "predecessor": str(head.pk)}
    submissions = []
    for client, reference in ((first_client, "249-250-A"), (second_client, "249-250-B")):
        preview = full_preview(client, path, predecessor=head.pk, recipient="Grenze-Berichte")
        data = full_submission(
            preview, occurred_on="2027-12-30", predecessor=head.pk, reference=reference,
            recipient="Grenze-Berichte",
        )
        submissions.append((client.cookies.copy(), prepare_confirmation(client, path, data)))
    assert AssociationReport.objects.filter(campaign=campaign, recipient=filters["recipient"]).count() == 249
    barrier = Barrier(2, timeout=10)

    def submit(payload):
        close_old_connections()
        try:
            parallel = Client()
            parallel.cookies = payload[0]
            barrier.wait()
            response = parallel.post(path, payload[1])
            return response.status_code, response.content.decode()
        finally:
            connections.close_all()

    assert connection.vendor == "postgresql"
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(submit, item) for item in submissions]
        outcomes = [future.result(timeout=60) for future in futures]
    assert sorted(status for status, _ in outcomes) == [302, 400]
    assert any("250 Meldungen" in content for status, content in outcomes if status == 400)
    assert AssociationReport.objects.filter(campaign=campaign, recipient=filters["recipient"]).count() == 250
    assert AssociationReportRow.objects.filter(report__campaign=campaign, report__recipient=filters["recipient"]).count() == 0
    assert FeeAudit.objects.filter(target_kind="association_report").count() == 1


@pytest.mark.django_db(transaction=True)
def test_snapshot_row_boundaries_4999_to_5000_and_5000_to_5001(local_cms, monkeypatch):
    actor, client = account("report-row-boundary-writer", PermissionCode.PAYMENTS_MANAGE, PermissionCode.MEMBERS_READ)
    campaign = create_report_campaign(actor)
    path = reverse("payments:association_membership_report", args=[campaign.pk])
    monkeypatch.setattr(reporting_clock, "today", lambda: date(2028, 1, 2))
    members = add_report_members(actor, campaign, 0, membership_reports.MAX_MEMBERS)
    snapshots = membership_reports.report_rows(campaign, campaign.reference_date)
    assert len(snapshots) == membership_reports.MAX_MEMBERS
    head = None
    total_rows = 0
    for index in range(20):
        included = snapshots if index < 19 else snapshots[:-1]
        report = AssociationReport.objects.create(
            campaign=campaign, actor=actor, reporting_date=campaign.reference_date,
            occurred_on=campaign.reference_date + timedelta(days=index), recipient="Grenze-Zeilen",
            reference=f"Synth-{index}", kind=AssociationReport.Kind.UNKNOWN, predecessor=None,
            original_reviewed=False, snapshot_evidence_status="legacy",
        )
        stored = AssociationReportRow.objects.bulk_create([
            AssociationReportRow(report=report, member_id=row["id"], snapshot=row) for row in included
        ])
        report.kind = AssociationReport.Kind.FULL
        report.predecessor = head
        report.original_reviewed = index == 0
        report.snapshot_count = len(stored)
        report.snapshot_digest_version = 2
        report.snapshot_key_id = "test-key"
        report.snapshot_evidence_status = "verified"
        report.snapshot_digest = membership_reports.snapshot_digest(
            report, list(report.rows.order_by("pk")), key=dict(settings.MEMBERSHIP_REPORT_HMAC_KEYS)["test-key"],
        )
        report.save(update_fields=[
            "kind", "predecessor", "original_reviewed", "snapshot_count", "snapshot_digest",
            "snapshot_digest_version", "snapshot_key_id", "snapshot_evidence_status",
        ])
        head = report
        total_rows += len(stored)
    assert total_rows == 4999
    Membership.objects.filter(member__in=members[1:]).update(valid_from=date(2027, 1, 2))
    MembershipStatusPeriod.objects.filter(member__in=members[1:]).update(valid_from=date(2027, 1, 2))
    recipient = "Grenze-Zeilen"

    def confirmed_full(reference, occurred_on):
        preview = full_preview(client, path, predecessor=head.pk, recipient=recipient)
        data = full_submission(
            preview, occurred_on=occurred_on, predecessor=head.pk, reference=reference,
            recipient=recipient,
        )
        return prepare_confirmation(client, path, data)

    before_audits = FeeAudit.objects.filter(target_kind="association_report").count()
    at_4999 = confirmed_full("4999-5000", "2027-12-31")
    assert client.post(path, at_4999).status_code == 302
    head = AssociationReport.objects.get(reference="4999-5000")
    assert AssociationReportRow.objects.filter(report__recipient=recipient).count() == 5000
    assert AssociationReport.objects.filter(reporting_date=campaign.reference_date, recipient=recipient).count() == 21
    assert FeeAudit.objects.filter(target_kind="association_report").count() == before_audits + 1

    at_5000 = confirmed_full("5000-5001", "2028-01-01")
    rejected = client.post(path, at_5000)
    assert rejected.status_code == 400
    assert "5.000 Snapshotzeilen" in str(rejected.context["form"].non_field_errors())
    assert AssociationReportRow.objects.filter(report__recipient=recipient).count() == 5000
    assert AssociationReport.objects.filter(reporting_date=campaign.reference_date, recipient=recipient).count() == 21
    assert FeeAudit.objects.filter(target_kind="association_report").count() == before_audits + 1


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


def test_verified_report_chain_query_budget_is_bounded_by_history_length(request):
    actor, _, _, campaign = request.getfixturevalue("annual_setup")
    _, manager = account("report-history-query-budget", PermissionCode.PAYMENTS_MANAGE, PermissionCode.MEMBERS_READ)
    Membership.objects.filter(valid_from__lte=campaign.reference_date).update(valid_from=date(2027, 1, 2))
    MembershipStatusPeriod.objects.filter(valid_from__lte=campaign.reference_date).update(
        valid_from=date(2027, 1, 2),
    )
    path = reverse("payments:association_membership_report", args=[campaign.pk])
    previous = None
    created = []
    counts = {}
    for history_size in (1, 5, 25):
        while len(created) < history_size:
            previous = create_verified_empty_report(
                campaign=campaign, actor=actor, reporting_date=date(2027, 1, 1),
                occurred_on=date(2027, 1, 2) + timedelta(days=len(created)),
                recipient="Querybudget", reference=f"Bericht-{len(created)}", predecessor=previous,
            )
            created.append(previous)
        with CaptureQueriesContext(connection) as captured:
            response = manager.get(path, {
                "stichtag": "2027-01-01", "recipient": "Querybudget", "kind": "partial",
                "predecessor": previous.pk,
            })
        assert response.status_code == 200
        counts[history_size] = len(captured)
    assert connection.vendor == "postgresql"
    assert counts[5] <= counts[1] + 2, counts
    assert counts[25] <= counts[1] + 2, counts
    assert counts[25] <= 75, counts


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
              "occurred_on": date(2027, 1, 1), "recipient": "IVR"}
    create_verified_empty_report(**values, reference="Erste")
    with pytest.raises(IntegrityError), transaction.atomic():
        create_verified_empty_report(**values, reference="Zweite")
    create_verified_empty_report(**(values | {"recipient": "Andere"}), reference="Andere")


def create_verified_empty_report(*, campaign, actor, reporting_date, occurred_on, recipient, reference,
                                 predecessor=None, coverage=()):
    report = AssociationReport.objects.create(
        campaign=campaign, actor=actor, reporting_date=reporting_date, occurred_on=occurred_on,
        recipient=recipient, reference=reference, kind=AssociationReport.Kind.UNKNOWN,
        snapshot_evidence_status="legacy",
    )
    report.kind = AssociationReport.Kind.FULL
    report.predecessor = predecessor
    report.original_reviewed = predecessor is None
    report.snapshot_count = 0
    report.snapshot_digest_version = 2
    report.snapshot_key_id, key = settings.MEMBERSHIP_REPORT_HMAC_KEYS[0]
    report.snapshot_evidence_status = "verified"
    AssociationReportCoverage.objects.bulk_create([
        AssociationReportCoverage(anchor=report, legacy_report=legacy) for legacy in coverage
    ])
    report.snapshot_digest = membership_reports.snapshot_digest(report, [], key=key)
    report.save(update_fields=[
        "kind", "predecessor", "original_reviewed", "snapshot_count", "snapshot_digest",
        "snapshot_digest_version", "snapshot_key_id", "snapshot_evidence_status",
    ])
    return report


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
        "snapshot_evidence_status": "legacy",
    } | changes))


def full_preview(client, path, *, predecessor="", recipient="IVR"):
    response = client.get(path, {"stichtag": "2027-01-01", "recipient": recipient,
                                 "kind": "full", "predecessor": predecessor})
    assert response.status_code == 200, response.context.get("error") if response.context else response.content
    return response


def full_submission(preview, *, recipient="IVR", **changes):
    return {
        "action": "save", "reporting_date": "2027-01-01", "occurred_on": "2027-01-03",
        "recipient": recipient, "kind": "full", "predecessor": "", "reference": "Neuer Vollstand",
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
    legacy = stored_report(actor, campaign, "FOREIGN-COVERAGE-REFERENCE-7F3D",
                           recipient="Anderer Verband")
    AssociationReportCoverage.objects.create(anchor=anchor, legacy_report=legacy)
    assert client.get(path, {"stichtag": "2027-01-01", "recipient": "IVR",
                             "kind": "partial", "predecessor": anchor.pk}).status_code == 400
    assert client.get(path, {"stichtag": "2027-01-01", "recipient": legacy.recipient,
                             "kind": "full"}).status_code == 400
    rendered = client.get(path, {"bericht": anchor.pk}).content.decode()
    assert "Altbericht" in rendered and "Anker" in rendered
    assert escape(legacy.reference) not in rendered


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
