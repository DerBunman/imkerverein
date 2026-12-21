"""PostgreSQL integration tests for association Soll/Ist and corrections (#96)."""
import csv
import io
import uuid
from datetime import date, datetime, timedelta
from datetime import timezone as datetime_timezone
from decimal import Decimal
from http import HTTPStatus

import pytest
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import Client, RequestFactory
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.permissions import PermissionCode
from fees import association_views
from fees.models import (
    AnnualAssessment,
    AnnualCorrection,
    AssociationAudit,
    AssociationEvidence,
    AssociationEvidenceAdjustment,
    AssociationExportRun,
    FeeItem,
    FeeRate,
)
from members.models import MembershipType

from . import test_annual_batch
from .helpers import account
from .test_annual_batch import confirm, member_for, report, token_for

annual_setup = test_annual_batch.annual_setup

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]

MANAGE = PermissionCode.PAYMENTS_MANAGE
READ = PermissionCode.PAYMENTS_READ
EXPORT = PermissionCode.PAYMENTS_EXPORT
IVR_BILLED_CENTS = 2750
REBATE_CENTS = 210
REMITTED_CENTS = 3000
OVERPAID_CENTS = 250
INVOICE_CENTS = 3000
INVOICE_DIFFERENCE_CENTS = 250
ADJUSTMENT_CENTS = 250
EXPECTED_COLONIES = 10
QUERY_BUDGET = 120
PACKAGE_BASE_CENTS = 1000
PACKAGE_CORRECTION_CENTS = 1500
PACKAGE_CORRECTION_DELTA_CENTS = 500
PACKAGE_TWO_POSITIONS_CENTS = 2000
PACKAGE_TWO_REBATES_CENTS = REBATE_CENTS * 2
DIB_BILLED_CENTS = 358
OVERPAID_DIB_CENTS = 142
NEGATIVE_COLONY_DELTA = -2
ADJUSTMENT_BASE_CENTS = 10000
SERVICE_ADJUSTMENT_CENTS = 10000
ADJUSTMENT_HISTORY_COUNT = 60
ADJUSTMENT_PAGE_SIZE = 25
ADJUSTMENT_HISTORY_TOTAL_CENTS = 16000
ADJUSTMENT_LAST_PAGE_SIZE = 10
EXPORT_RUNS_AFTER_LEGACY_AND_BREAKDOWN = 2


def evidence_data(**changes):
    return {
        "kind": "remittance", "recipient": "Imkerverband Rheinland",
        "reference": "Abführung-1", "occurred_on": "2027-01-02",
        "amount": "27.50", "reason": "Teilzahlung geprüft", "confirm": "on",
    } | changes


def adjust_data(**changes):
    return {
        "amount_delta": "2.50", "occurred_on": "2027-01-02",
        "reference": "Nachtrag-1", "reason": "Fehlende Teilzahlung",
        "confirm": "on",
    } | changes


def hidden_submission(response):
    return response.context["form"]["submission_id"].value()


def form_state(response, *fields):
    return {
        field: response.context["form"][field].value()
        for field in fields
    }


def adjustment_form(client, url, **overrides):
    page = client.get(url)
    assert page.status_code == HTTPStatus.OK
    data = adjust_data(**form_state(
        page, "submission_id", "expected_net_cents", "expected_adjustment_count",
    ))
    data.update(overrides)
    return data


def _record_evidence_case(mclient, manager, campaign, reader):
    evidence_url = reverse("payments:association") + f"?jahr={campaign.pk}"
    assert mclient.post(evidence_url, evidence_data()).status_code == HTTPStatus.FOUND
    evidence = AssociationEvidence.objects.get(kind="remittance")
    assert evidence.reason == "Teilzahlung geprüft"
    assert evidence.actor == manager and evidence.submission_id is not None
    assert evidence.snapshot["groups"] == association_views.summarize(campaign)["groups"]
    assert AssociationAudit.objects.filter(
        action="evidence_create", evidence=evidence, actor=manager,
    ).exists()
    assert mclient.post(evidence_url, evidence_data()).status_code == HTTPStatus.FOUND
    assert AssociationEvidence.objects.filter(kind="remittance").count() == 1
    assert mclient.post(evidence_url, evidence_data() | {"amount": "28.00"}).status_code == HTTPStatus.BAD_REQUEST
    assert mclient.post(evidence_url, evidence_data(
        kind="invoice", reference="Verbandsrechnung-1", amount="30.00",
    )).status_code == HTTPStatus.FOUND
    assert AssociationEvidence.objects.filter(kind="invoice").exists()
    adjust_url = reverse("payments:association_evidence_adjust", args=[campaign.pk, evidence.pk])
    assert reader.get(adjust_url).status_code == HTTPStatus.OK
    assert reader.post(adjust_url, adjustment_form(reader, adjust_url)).status_code == HTTPStatus.FORBIDDEN
    form_page = mclient.get(adjust_url)
    assert form_page.status_code == HTTPStatus.OK
    submitted = adjustment_form(mclient, adjust_url)
    assert mclient.post(adjust_url, adjust_data()).status_code == HTTPStatus.BAD_REQUEST
    response = mclient.post(adjust_url, submitted)
    assert response.status_code == HTTPStatus.FOUND
    adjustment = AssociationEvidenceAdjustment.objects.get()
    assert adjustment.amount_delta_cents == ADJUSTMENT_CENTS
    assert adjustment.actor == manager and adjustment.reason == "Fehlende Teilzahlung"
    assert AssociationAudit.objects.filter(
        action="evidence_adjust", adjustment=adjustment, actor=manager,
    ).exists()
    assert mclient.post(adjust_url, submitted).status_code == HTTPStatus.FOUND
    assert AssociationEvidenceAdjustment.objects.count() == 1
    assert mclient.post(adjust_url, adjustment_form(
        mclient, adjust_url, amount_delta="-100.00",
    )).status_code == HTTPStatus.BAD_REQUEST
    assert AssociationEvidenceAdjustment.objects.count() == 1
    return evidence, adjustment


def _assert_immutable(evidence, adjustment):
    evidence.refresh_from_db()
    with pytest.raises(ValueError):
        evidence.reason = "geändert"
        evidence.save()
    with pytest.raises(ValueError):
        evidence.delete()
    with pytest.raises(ValueError):
        AssociationEvidence.objects.filter(pk=evidence.pk).update(reason="geändert")
    with pytest.raises(ValueError):
        adjustment.delete()
    with pytest.raises(ValueError):
        AssociationEvidenceAdjustment.objects.filter(pk=adjustment.pk).update(amount_delta_cents=1)


def _assert_projection(campaign):
    data = association_views.association_accountability(campaign.pk)
    rows = {row["recipient"]: row for row in data["rows"]}
    ivr = rows["Imkerverband Rheinland"]
    assert ivr["billed_cents"] == IVR_BILLED_CENTS
    assert ivr["rebate_known"] is True and ivr["rebate_cents"] == REBATE_CENTS
    assert ivr["remitted_cents"] == REMITTED_CENTS
    assert ivr["overpaid_cents"] == OVERPAID_CENTS and ivr["open_cents"] == 0
    assert ivr["invoice_documented"] is True and ivr["invoice_cents"] == INVOICE_CENTS
    assert ivr["invoice_difference_cents"] == INVOICE_DIFFERENCE_CENTS
    assert "Imkerverein Brohltal" not in rows
    ivr_breakdown = [
        row for row in data["breakdown"]
        if row["recipient"] == "Imkerverband Rheinland" and row["item_label"] == "IVR-Mitgliedsbeitrag"
    ]
    assert len(ivr_breakdown) == 1
    assert ivr_breakdown[0]["required"] == "required"
    assert ivr_breakdown[0]["gross_cents"] == IVR_BILLED_CENTS
    assert ivr_breakdown[0]["rebate_known"] and ivr_breakdown[0]["rebate_cents"] == REBATE_CENTS
    per_colony = next(
        row for row in data["breakdown"]
        if row["item_label"] == "Imkerglobalversicherung"
    )
    assert per_colony["colonies"] == EXPECTED_COLONIES
    return data


def _assert_exports(campaign, reader, exporter_user, exporter):
    page_url = reverse("payments:association_accountability", args=[campaign.pk])
    response = reader.get(page_url)
    assert response.status_code == HTTPStatus.OK
    html = response.content.decode()
    assert "Bruttoverpflichtung" in html and "Enthaltene Kreisrückvergütung" in html
    assert "Gegen-/Nachtrag" not in html or "Korrektur" in html
    assert html.count('id="package-since"') == 1
    assert "300,00 Cent" not in html
    export_url = reverse("payments:association_accountability_export", args=[campaign.pk])
    assert reader.post(export_url, {"kind": "breakdown", "seit": "2026-01-01"}).status_code == HTTPStatus.FORBIDDEN
    legacy_url = reverse("payments:association_export", args=[campaign.pk])
    assert reader.post(legacy_url).status_code == HTTPStatus.FORBIDDEN
    assert exporter.get(legacy_url).status_code == HTTPStatus.METHOD_NOT_ALLOWED
    assert exporter.post(legacy_url).status_code == HTTPStatus.OK
    legacy_run = AssociationExportRun.objects.get(kind=AssociationExportRun.Kind.SUMMARY)
    assert legacy_run.actor == exporter_user and legacy_run.row_count > 0
    exported = exporter.post(export_url, {"kind": "breakdown"})
    assert exported.status_code == HTTPStatus.OK
    reader_csv = list(csv.reader(io.StringIO(exported.content.decode("utf-8-sig")), delimiter=";"))
    assert reader_csv[0][0] == "Jahr" and "Rueckverguetung_Cent" in reader_csv[0]
    assert "Werteebene" in reader_csv[0] and "Tatsaechliche_Zahlungswege" in reader_csv[0]
    csv_rows = list(csv.DictReader(
        io.StringIO(exported.content.decode("utf-8-sig")), delimiter=";",
    ))
    position_rows = [row for row in csv_rows if row["Werteebene"] == "Position"]
    recipient_rows = [row for row in csv_rows if row["Werteebene"] == "Empfaenger"]
    assert position_rows and recipient_rows
    for row in position_rows:
        for column in ("Tatsaechliche_Zahlungswege", "Abgefuehrt_Cent", "Offen_Cent",
                       "Ueberzahlt_Cent", "Zahlungsstatus", "Verbandsrechnung_Cent",
                       "Rechnungsabweichung_Cent"):
            assert row[column] == ""
    ivr_row = next(row for row in recipient_rows if row["Empfaenger"] == "Imkerverband Rheinland")
    assert ivr_row["Position"] == "Summe Empfaenger"
    assert ivr_row["Brutto_Cent"] == str(IVR_BILLED_CENTS)
    assert ivr_row["Abgefuehrt_Cent"] == str(REMITTED_CENTS)
    assert ivr_row["Offen_Cent"] == "0"
    assert ivr_row["Ueberzahlt_Cent"] == str(OVERPAID_CENTS)
    assert "Imkerverband Rheinland" in ivr_row["Tatsaechliche_Zahlungswege"]
    flat = exported.content.decode("utf-8-sig")
    for secret in ("accountability-member", "example.invalid"):
        assert secret not in flat
    run = AssociationExportRun.objects.get(kind="breakdown")
    assert run.actor == exporter_user and run.row_count == len(reader_csv) - 1
    assert "accountability-member" not in str(run.sections)
    strict = Client(enforce_csrf_checks=True)
    strict.cookies = exporter.cookies
    assert strict.post(export_url, {"kind": "breakdown"}).status_code == HTTPStatus.FORBIDDEN
    assert strict.post(legacy_url).status_code == HTTPStatus.FORBIDDEN
    assert AssociationExportRun.objects.count() == EXPORT_RUNS_AFTER_LEGACY_AND_BREAKDOWN
    since = timezone.now().date() - timedelta(days=1)
    package = association_views.package_rows(campaign.pk, since=since)
    assert package["rows"]
    assert all(row["recipient"] != "Imkerverein Brohltal" for row in package["rows"])
    assert any(row["delta_cents"] == IVR_BILLED_CENTS for row in package["rows"])
    assert exporter.post(export_url, {"kind": "package", "seit": since.isoformat()}).status_code == HTTPStatus.OK
    assert AssociationExportRun.objects.filter(kind="package").count() == 1


def test_accountability_breakdown_corrections_deviations_and_exports(annual_setup):
    actor, client, schedule, campaign = annual_setup
    FeeRate.objects.filter(
        schedule=schedule, item__key="IVR", membership_type__key="ORDINARY", scope="type",
    ).update(includes_district_rebate_cents=REBATE_CENTS)
    member, own = member_for("accountability-member", campaign)
    report(member, own, schedule, campaign, EXPECTED_COLONIES)
    assert confirm(client, campaign, token_for(client, campaign)).context["outcome"]["created"] == 1
    manager, mclient = account("accountability-manager", MANAGE)
    _, reader = account("accountability-reader", READ)
    exporter_user, exporter = account("accountability-exporter", READ, EXPORT)
    _, denied = account("accountability-denied", PermissionCode.MEMBERS_READ)
    page_url = reverse("payments:association_accountability", args=[campaign.pk])
    assert denied.get(page_url).status_code == HTTPStatus.FORBIDDEN
    assert reader.get(page_url).status_code == HTTPStatus.OK
    assert reader.post(reverse("payments:association"), evidence_data()).status_code == HTTPStatus.FORBIDDEN
    assert mclient.get(page_url).status_code == HTTPStatus.OK
    assert "Soll/Ist-Abgleich".encode() in reader.get(page_url).content
    evidence, adjustment = _record_evidence_case(mclient, manager, campaign, reader)
    _assert_immutable(evidence, adjustment)
    _assert_projection(campaign)
    _assert_exports(campaign, reader, exporter_user, exporter)


def test_accountability_is_bounded_and_unknowns_are_not_zero(annual_setup, monkeypatch):
    actor, client, schedule, campaign = annual_setup
    member, own = member_for("bounded-member", campaign)
    report(member, own, schedule, campaign, 10)
    assert confirm(client, campaign, token_for(client, campaign)).context["outcome"]["created"] == 1
    _, reader = account("bounded-reader", READ)
    page_url = reverse("payments:association_accountability", args=[campaign.pk])

    def queries():
        with CaptureQueriesContext(connection) as captured:
            response = reader.get(page_url)
        assert response.status_code == HTTPStatus.OK
        return len(captured)

    baseline = queries()
    for index in range(8):
        AssociationEvidence.objects.create(
            campaign=campaign, kind="remittance", recipient="Imkerverband Rheinland",
            reference=f"Bounded-{index}", occurred_on=date(2027, 1, 2), amount_cents=1,
            actor=actor, snapshot={"synthetic": True},
        )
    grown = queries()
    assert grown <= baseline + 2
    assert grown <= QUERY_BUDGET

    # A legacy line without rebate information is reported as unknown, not zero.
    assessment = __import__("fees.models", fromlist=["AnnualAssessment"]).AnnualAssessment.objects.get(
        campaign=campaign, member=member,
    )
    legacy_lines = [{key: value for key, value in line.items() if key != "district_rebate_cents"}
                    for line in assessment.lines]
    assessment.lines = legacy_lines
    assessment.save(update_fields=["lines"])
    data = association_views.association_accountability(campaign.pk)
    ivr = next(row for row in data["rows"] if row["recipient"] == "Imkerverband Rheinland")
    assert ivr["rebate_known"] is False and ivr["rebate_cents"] is None
    assert data["totals"]["rebate_known"] is False
    assert data["totals"]["rebate_label"] == "unbekannt"
    monkeypatch.setattr(association_views, "MAX_ASSOCIATION_RECIPIENTS", 1)
    with pytest.raises(ValidationError):
        association_views._billed_projection(
            [{"effective_lines": [
                {"item": None, "recipient": "A", "amount_cents": 1, "label": "x", "required": True},
                {"item": None, "recipient": "B", "amount_cents": 1, "label": "x", "required": True},
            ]}], {}, set(), 1,
        )


def _assess_member_with_lines(annual_setup, name, lines):
    _, client, schedule, campaign = annual_setup
    member, own = member_for(name, campaign)
    report(member, own, schedule, campaign, 10)
    assert confirm(client, campaign, token_for(client, campaign)).context["outcome"]["created"] == 1
    assessment = AnnualAssessment.objects.get(campaign=campaign, member=member)
    AnnualAssessment.objects.filter(pk=assessment.pk).update(lines=lines)
    assessment.refresh_from_db()
    return assessment


def _ivr_line(ivr, amount_cents, *, rebate=REBATE_CENTS, count=10, label=None):
    return {
        "item": ivr.pk, "label": label or ivr.name, "recipient": "Imkerverband Rheinland",
        "basis": "annual", "annual_cents": amount_cents, "per_colony_cents": None,
        "colony_count": count, "amount_cents": amount_cents, "required": True,
        "district_rebate_cents": rebate,
    }


def test_package_since_applies_corrections_after_new_base_and_old_base(annual_setup):
    actor, client, schedule, campaign = annual_setup
    member, own = member_for("package-correction", campaign)
    report(member, own, schedule, campaign, 10)
    assert confirm(client, campaign, token_for(client, campaign)).context["outcome"]["created"] == 1
    assessment = AnnualAssessment.objects.get(campaign=campaign, member=member)
    revision = report(member, own, schedule, campaign, 20, reviewer=client)
    detail = reverse("member_admin:colony_member", args=[member.pk]) + f"?jahr={campaign.pk}"
    assert client.post(detail, {
        "action": "adjust", "confirm": "on", "expected_revision": revision.pk,
        "expected_previous": 0, "reason": "Nachmeldung geprüft",
    }).status_code == HTTPStatus.FOUND
    correction = AnnualCorrection.objects.get(assessment=assessment)
    ivr = FeeItem.objects.get(key="IVR")
    AnnualAssessment.objects.filter(pk=assessment.pk).update(
        lines=[_ivr_line(ivr, PACKAGE_BASE_CENTS, count=10)],
        amount_cents=PACKAGE_BASE_CENTS,
    )
    AnnualCorrection.objects.filter(pk=correction.pk).update(
        lines=[_ivr_line(
            ivr, PACKAGE_CORRECTION_CENTS, rebate=PACKAGE_TWO_REBATES_CENTS, count=20,
        )],
        previous_cents=PACKAGE_BASE_CENTS, amount_cents=PACKAGE_CORRECTION_CENTS,
        delta_cents=PACKAGE_CORRECTION_DELTA_CENTS,
    )
    assessment_at = timezone.make_aware(
        datetime(2027, 1, 3, 12, 0), datetime_timezone.utc,
    )
    correction_at = timezone.make_aware(
        datetime(2027, 1, 4, 12, 0), datetime_timezone.utc,
    )
    AnnualAssessment.objects.filter(pk=assessment.pk).update(created_at=assessment_at)
    AnnualCorrection.objects.filter(pk=correction.pk).update(created_at=correction_at)
    package = association_views.package_rows(campaign.pk, since=date(2027, 1, 3))
    row = next(row for row in package["rows"] if row["recipient"] == "Imkerverband Rheinland")
    assert row["delta_cents"] == PACKAGE_CORRECTION_CENTS
    assert row["new_positions"] == 1 and row["correction_positions"] == 1
    assert row["rebate_known"] is True and row["rebate_cents"] == PACKAGE_TWO_REBATES_CENTS
    assert package["total_delta_cents"] == PACKAGE_CORRECTION_CENTS

    # Base before the cutoff contributes only the correction delta.
    AnnualAssessment.objects.filter(pk=assessment.pk).update(
        created_at=timezone.make_aware(datetime(2027, 1, 2, 12, 0), datetime_timezone.utc),
    )
    package = association_views.package_rows(campaign.pk, since=date(2027, 1, 3))
    row = next(row for row in package["rows"] if row["recipient"] == "Imkerverband Rheinland")
    assert row["delta_cents"] == PACKAGE_CORRECTION_DELTA_CENTS
    assert row["new_positions"] == 0 and row["correction_positions"] == 1
    assert row["rebate_cents"] == REBATE_CENTS
    assert package["total_delta_cents"] == PACKAGE_CORRECTION_DELTA_CENTS


def test_package_sums_rebate_over_positions_and_uses_local_date_boundary(annual_setup):
    _, _client, _schedule, campaign = annual_setup
    ivr = FeeItem.objects.get(key="IVR")
    assessment = _assess_member_with_lines(annual_setup, "package-rebate-two", [
        _ivr_line(ivr, PACKAGE_BASE_CENTS),
        _ivr_line(ivr, PACKAGE_BASE_CENTS),
    ])
    package = association_views.package_rows(campaign.pk)
    row = next(row for row in package["rows"] if row["recipient"] == "Imkerverband Rheinland")
    assert row["delta_cents"] == PACKAGE_TWO_POSITIONS_CENTS
    assert row["rebate_known"] is True and row["rebate_cents"] == PACKAGE_TWO_REBATES_CENTS
    # 2027-01-02 23:30 UTC is already 2027-01-03 in local time (Europe/Berlin).
    AnnualAssessment.objects.filter(pk=assessment.pk).update(
        created_at=timezone.make_aware(datetime(2027, 1, 2, 23, 30), datetime_timezone.utc),
    )
    package = association_views.package_rows(campaign.pk, since=date(2027, 1, 3))
    row = next(row for row in package["rows"] if row["recipient"] == "Imkerverband Rheinland")
    assert row["delta_cents"] == PACKAGE_TWO_POSITIONS_CENTS


def test_missing_line_amounts_fail_closed(annual_setup):
    _, _client, _schedule, campaign = annual_setup
    ivr = FeeItem.objects.get(key="IVR")
    assessment = _assess_member_with_lines(annual_setup, "missing-amount", [
        _ivr_line(ivr, 1000, rebate=210),
    ])
    for line in (
        {key: value for key, value in _ivr_line(ivr, 1000).items() if key != "amount_cents"},
        _ivr_line(ivr, 1000) | {"amount_cents": None},
        _ivr_line(ivr, 1000) | {"amount_cents": -1},
        _ivr_line(ivr, 1000) | {"amount_cents": "1000"},
    ):
        AnnualAssessment.objects.filter(pk=assessment.pk).update(lines=[line])
        with pytest.raises(ValidationError):
            association_views.association_accountability(campaign.pk)
        with pytest.raises(ValidationError):
            association_views.package_rows(campaign.pk)
        with pytest.raises(ValidationError):
            association_views.summarize(campaign)


def test_accountability_export_limits_fail_closed_without_audit(annual_setup, monkeypatch):
    _, client, _schedule, campaign = annual_setup
    member, own = member_for("export-limit", campaign)
    report(member, own, _schedule, campaign, 10)
    assert confirm(client, campaign, token_for(client, campaign)).context["outcome"]["created"] == 1
    exporter, export_client = account("export-limit-user", READ, EXPORT)
    url = reverse("payments:association_accountability_export", args=[campaign.pk])
    monkeypatch.setattr(association_views, "MAX_EXPORT_ROWS", 0)
    response = export_client.post(url, {"kind": "breakdown"})
    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert "Exportgrenze überschritten" in response.content.decode()
    assert not AssociationExportRun.objects.exists()
    monkeypatch.setattr(association_views, "MAX_EXPORT_ROWS", 2000)
    monkeypatch.setattr(association_views, "MAX_EXPORT_BYTES", 10)
    response = export_client.post(url, {"kind": "breakdown"})
    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert "zulässige Größe" in response.content.decode()
    assert not AssociationExportRun.objects.exists()
    monkeypatch.undo()
    response = export_client.post(url, {"kind": "breakdown"})
    assert response.status_code == HTTPStatus.OK
    run = AssociationExportRun.objects.get()
    assert run.actor == exporter and run.kind == "breakdown"


def test_invoice_evidence_adjustments_only_change_invoice_comparison(annual_setup):
    _actor, client, schedule, campaign = annual_setup
    member, own = member_for("invoice-adjust", campaign)
    report(member, own, schedule, campaign, 10)
    assert confirm(client, campaign, token_for(client, campaign)).context["outcome"]["created"] == 1
    manager, mclient = account("invoice-adjust-manager", MANAGE)
    evidence_url = reverse("payments:association") + f"?jahr={campaign.pk}"
    assert mclient.post(evidence_url, evidence_data(
        kind="invoice", reference="Verbandsrechnung-1", amount="30.00",
    )).status_code == HTTPStatus.FOUND
    invoice = AssociationEvidence.objects.get(kind="invoice")
    adjust_url = reverse("payments:association_evidence_adjust", args=[campaign.pk, invoice.pk])
    page = mclient.get(adjust_url)
    assert page.status_code == HTTPStatus.OK
    assert "300,00 Cent" not in page.content.decode()
    assert "30,00 €" in page.content.decode()
    assert mclient.post(adjust_url, adjustment_form(
        mclient, adjust_url, amount_delta="-2.50",
        reference="Rechnungskorrektur-1", reason="Nachlass berücksichtigt",
    )).status_code == HTTPStatus.FOUND
    data = association_views.association_accountability(campaign.pk)
    row = next(row for row in data["rows"] if row["recipient"] == "Imkerverband Rheinland")
    assert row["billed_cents"] == IVR_BILLED_CENTS
    assert row["remitted_cents"] == 0 and row["open_cents"] == IVR_BILLED_CENTS
    assert row["invoice_documented"] is True and row["invoice_cents"] == IVR_BILLED_CENTS
    assert row["invoice_difference_cents"] == 0
    adjustment = AssociationEvidenceAdjustment.objects.get()
    assert adjustment.evidence_id == invoice.pk and adjustment.amount_delta_cents == -ADJUSTMENT_CENTS
    assert AssociationAudit.objects.filter(
        action="evidence_adjust", adjustment=adjustment,
    ).exists()


def test_adjustment_dedup_confirmed_state_and_chronological_balance(annual_setup, monkeypatch):
    monkeypatch.setattr(timezone, "localdate", lambda *args, **kwargs: date(2027, 4, 1))
    actor, _client, _schedule, campaign = annual_setup
    manager, mclient = account("adjust-history-manager", MANAGE)
    evidence_url = reverse("payments:association") + f"?jahr={campaign.pk}"
    assert mclient.post(evidence_url, evidence_data(
        occurred_on="2027-01-01", reference="Basis-1", amount="10.00",
    )).status_code == HTTPStatus.FOUND
    evidence = AssociationEvidence.objects.get(kind="remittance")
    adjust_url = reverse("payments:association_evidence_adjust", args=[campaign.pk, evidence.pk])
    initial = form_state(
        mclient.get(adjust_url), "submission_id", "expected_net_cents",
        "expected_adjustment_count",
    )
    missing_state = adjust_data(**initial)
    missing_state.pop("expected_net_cents")
    missing_state.pop("expected_adjustment_count")
    assert mclient.post(adjust_url, missing_state).status_code == HTTPStatus.BAD_REQUEST
    assert mclient.post(adjust_url, adjust_data(**initial) | {
        "expected_net_cents": initial["expected_net_cents"] + 1,
    }).status_code == HTTPStatus.BAD_REQUEST
    assert mclient.post(adjust_url, adjust_data(**initial) | {
        "expected_adjustment_count": initial["expected_adjustment_count"] + 1,
    }).status_code == HTTPStatus.BAD_REQUEST
    assert evidence.adjustments.count() == 0

    def post_adjust(**overrides):
        return mclient.post(adjust_url, adjustment_form(mclient, adjust_url, **overrides))

    assert post_adjust(
        amount_delta="100.00", occurred_on="2027-03-15", reference="Maerz-1",
        reason="Märznachtrag",
    ).status_code == HTTPStatus.FOUND
    assert evidence.adjustments.count() == 1
    # Same stable reference from a fresh form is idempotent, not a second correction.
    assert post_adjust(
        amount_delta="100.00", occurred_on="2027-03-15", reference="Maerz-1",
        reason="Märznachtrag",
    ).status_code == HTTPStatus.FOUND
    assert evidence.adjustments.count() == 1
    assert post_adjust(
        amount_delta="90.00", occurred_on="2027-03-15", reference="Maerz-1",
        reason="Märznachtrag",
    ).status_code == HTTPStatus.BAD_REQUEST
    stale = adjust_data(**initial) | {
        "submission_id": str(uuid.uuid4()), "amount_delta": "1.00",
        "occurred_on": "2027-03-16", "reference": "Stale-1", "reason": "Veralteter Stand",
    }
    assert mclient.post(adjust_url, stale).status_code == HTTPStatus.BAD_REQUEST
    # Backdated -80 EUR after January +10 and March +100 makes February negative.
    assert post_adjust(
        amount_delta="-80.00", occurred_on="2027-02-15", reference="Feb-1",
        reason="Rückdatierter Gegenbetrag",
    ).status_code == HTTPStatus.BAD_REQUEST
    assert evidence.adjustments.count() == 1
    assert evidence.adjustments.get().amount_delta_cents == ADJUSTMENT_BASE_CENTS
    assert actor.pk


def test_adjustment_service_rejects_backdated_negative_and_deduplicates(annual_setup):
    actor, _client, _schedule, campaign = annual_setup
    manager, mclient = account("adjust-service-manager", MANAGE)
    evidence = AssociationEvidence.objects.create(
        campaign=campaign, kind="remittance", recipient="Imkerverband Rheinland",
        reference="Service-Basis", occurred_on=date(2027, 1, 1), amount_cents=1000,
        reason="Basis", actor=actor, snapshot={"synthetic": True},
    )
    request = RequestFactory().post("/")
    request.user = manager
    request.session = mclient.session
    base = {
        "submission_id": uuid.uuid4(), "amount_delta": Decimal("100.00"),
        "occurred_on": date(2027, 1, 10), "reference": "Service-Maerz",
        "reason": "Service-Nachtrag", "expected_net_cents": 1000,
        "expected_adjustment_count": 0,
    }
    for invalid in (
        {key: value for key, value in base.items()
         if key not in {"expected_net_cents", "expected_adjustment_count"}},
        base | {"expected_net_cents": 999},
        base | {"expected_adjustment_count": 1},
        base | {"expected_net_cents": "1000"},
    ):
        with pytest.raises(ValidationError):
            association_views.record_evidence_adjustment(
                request, campaign, evidence,
                invalid | {"submission_id": uuid.uuid4()},
            )
    assert evidence.adjustments.count() == 0
    adjustment = association_views.record_evidence_adjustment(
        request, campaign, evidence, base,
    )
    assert adjustment.amount_delta_cents == SERVICE_ADJUSTMENT_CENTS
    replay = association_views.record_evidence_adjustment(
        request, campaign, evidence, base,
    )
    assert replay.pk == adjustment.pk
    same_reference = association_views.record_evidence_adjustment(
        request, campaign, evidence, base | {
            "submission_id": uuid.uuid4(),
            "expected_net_cents": 11000, "expected_adjustment_count": 1,
        },
    )
    assert same_reference.pk == adjustment.pk
    with pytest.raises(ValidationError):
        association_views.record_evidence_adjustment(request, campaign, evidence, {
            "submission_id": uuid.uuid4(), "amount_delta": Decimal("-80.00"),
            "occurred_on": date(2027, 1, 5), "reference": "Service-Feb",
            "reason": "Rückdatierung", "expected_net_cents": 11000,
            "expected_adjustment_count": 1,
        })
    assert evidence.adjustments.count() == 1


def test_liability_allocation_separates_payment_path_dib_to_ivr(annual_setup):
    _actor, _client, _schedule, campaign = annual_setup
    dib = FeeItem.objects.get(key="DIB")
    ivr = FeeItem.objects.get(key="IVR")
    _assess_member_with_lines(annual_setup, "dib-paid-to-ivr", [
        {
            "item": dib.pk, "label": dib.name, "recipient": "Deutscher Imkerbund",
            "basis": "annual", "annual_cents": DIB_BILLED_CENTS, "per_colony_cents": None,
            "colony_count": 0, "amount_cents": DIB_BILLED_CENTS, "required": True,
            "district_rebate_cents": 0,
        },
        _ivr_line(ivr, IVR_BILLED_CENTS, count=10),
    ])
    manager, mclient = account("dib-path-manager", MANAGE)
    evidence_url = reverse("payments:association") + f"?jahr={campaign.pk}"
    assert mclient.post(evidence_url, evidence_data(
        kind="remittance", liability_recipient="Deutscher Imkerbund",
        recipient="Imkerverband Rheinland", reference="DIB-Zahlung-1",
        amount="3.58", occurred_on="2027-01-02",
        reason="DIB-Beitrag über IVR-Konto gezahlt",
    )).status_code == HTTPStatus.FOUND
    evidence = AssociationEvidence.objects.get(kind="remittance")
    assert evidence.liability_recipient == "Deutscher Imkerbund"
    assert evidence.recipient == "Imkerverband Rheinland"
    data = association_views.association_accountability(campaign.pk)
    rows = {row["recipient"]: row for row in data["rows"]}
    dib_row = rows["Deutscher Imkerbund"]
    ivr_row = rows["Imkerverband Rheinland"]
    assert dib_row["billed_cents"] == DIB_BILLED_CENTS
    assert dib_row["remitted_cents"] == DIB_BILLED_CENTS and dib_row["open_cents"] == 0
    assert dib_row["overpaid_cents"] == 0
    assert dib_row["payment_paths_label"] == "Imkerverband Rheinland: 3,58 €"
    assert ivr_row["billed_cents"] == IVR_BILLED_CENTS
    assert ivr_row["remitted_cents"] == 0 and ivr_row["open_cents"] == IVR_BILLED_CENTS
    assert ivr_row["overpaid_cents"] == 0
    assert ivr_row["payment_paths_label"] == "—"
    page = mclient.get(reverse("payments:association_accountability", args=[campaign.pk]))
    html = page.content.decode()
    assert "Tatsächliche Zahlungswege" in html
    assert "Verbindlichkeitsempfänger (Soll)" in html
    evidence_page = mclient.get(evidence_url)
    evidence_html = evidence_page.content.decode()
    assert "Verbindlichkeit: Deutscher Imkerbund" in evidence_html
    assert "Zahlungsweg: Imkerverband Rheinland" in evidence_html


def test_recipient_aliases_merge_short_code_and_long_name_with_overpayment(annual_setup):
    _actor, _client, _schedule, campaign = annual_setup
    dib = FeeItem.objects.get(key="DIB")
    ivr = FeeItem.objects.get(key="IVR")
    _assess_member_with_lines(annual_setup, "dib-alias-overpaid", [
        {
            "item": dib.pk, "label": dib.name, "recipient": "Deutscher Imkerbund",
            "basis": "annual", "annual_cents": DIB_BILLED_CENTS, "per_colony_cents": None,
            "colony_count": 0, "amount_cents": DIB_BILLED_CENTS, "required": True,
            "district_rebate_cents": 0,
        },
        _ivr_line(ivr, IVR_BILLED_CENTS, count=10),
    ])
    manager, mclient = account("dib-alias-manager", MANAGE)
    evidence_url = reverse("payments:association") + f"?jahr={campaign.pk}"
    assert mclient.post(evidence_url, evidence_data(
        kind="remittance", liability_recipient="DIB", recipient="IVR",
        reference="DIB-Alias-1", amount="3.58", occurred_on="2027-01-02",
        reason="DIB über IVR-Konto",
    )).status_code == HTTPStatus.FOUND
    assert mclient.post(evidence_url, evidence_data(
        kind="remittance", liability_recipient="Deutscher Imkerbund",
        recipient="Deutscher Imkerbund", reference="DIB-Alias-2",
        amount="1.42", occurred_on="2027-01-02",
        reason="Überzahlung dokumentiert",
    )).status_code == HTTPStatus.FOUND
    data = association_views.association_accountability(campaign.pk)
    rows = {row["recipient"]: row for row in data["rows"]}
    assert set(rows) == {"Deutscher Imkerbund", "Imkerverband Rheinland"}
    assert "DIB" not in rows
    dib_row = rows["Deutscher Imkerbund"]
    assert dib_row["identity"] == "recipient:DIB"
    assert dib_row["billed_cents"] == DIB_BILLED_CENTS
    assert dib_row["remitted_cents"] == DIB_BILLED_CENTS + OVERPAID_DIB_CENTS
    assert dib_row["overpaid_cents"] == OVERPAID_DIB_CENTS and dib_row["open_cents"] == 0
    assert dib_row["status"] == "overpaid"
    assert dib_row["payment_paths_label"] == (
        "Deutscher Imkerbund: 1,42 €; Imkerverband Rheinland: 3,58 €"
    )
    ivr_row = rows["Imkerverband Rheinland"]
    assert ivr_row["billed_cents"] == IVR_BILLED_CENTS
    assert ivr_row["remitted_cents"] == 0 and ivr_row["open_cents"] == IVR_BILLED_CENTS
    breakdown = [
        row for row in data["breakdown"]
        if row["item_label"] == "DIB-Mitgliedsbeitrag"
    ]
    assert len(breakdown) == 1 and breakdown[0]["recipient"] == "Deutscher Imkerbund"
    assert breakdown[0]["identity"] == "recipient:DIB"


def test_breakdown_group_uses_historical_snapshot_type_name(annual_setup):
    _actor, client, schedule, campaign = annual_setup
    ordinary = MembershipType.objects.get(key="ORDINARY")
    old_name = ordinary.name
    member1, own1 = member_for("historical-group-1", campaign)
    report(member1, own1, schedule, campaign, 10)
    assert confirm(client, campaign, token_for(client, campaign)).context["outcome"]["created"] == 1
    ordinary.name = "Umbenannter Beitragstyp"
    ordinary.save(update_fields=["name"])
    data = association_views.association_accountability(campaign.pk)
    groups = {
        row["group"] for row in data["breakdown"]
        if row["item_label"] == "IVR-Mitgliedsbeitrag"
    }
    assert old_name in groups and "Umbenannter Beitragstyp" not in groups
    member2, own2 = member_for("historical-group-2", campaign)
    report(member2, own2, schedule, campaign, 10)
    assert confirm(client, campaign, token_for(client, campaign)).context["outcome"]["created"] == 1
    data = association_views.association_accountability(campaign.pk)
    groups = {
        row["group"] for row in data["breakdown"]
        if row["item_label"] == "IVR-Mitgliedsbeitrag"
    }
    assert old_name in groups and "Umbenannter Beitragstyp" in groups


def test_adjustment_history_aggregates_all_rows_and_paginates(annual_setup):
    actor, _client, _schedule, campaign = annual_setup
    evidence = AssociationEvidence.objects.create(
        campaign=campaign, kind="remittance", recipient="Imkerverband Rheinland",
        reference="Historie-1", occurred_on=date(2027, 1, 1),
        amount_cents=ADJUSTMENT_BASE_CENTS, reason="Basis", actor=actor,
        snapshot={"synthetic": True},
    )
    for index in range(ADJUSTMENT_HISTORY_COUNT):
        AssociationEvidenceAdjustment.objects.create(
            evidence=evidence, submission_id=uuid.uuid4(), amount_delta_cents=100,
            occurred_on=date(2027, 1, 2), reference=f"Nachtrag-{index:02d}",
            reason="Teilzahlung", actor=actor,
        )
    _manager, mclient = account("history-manager", MANAGE)
    url = reverse("payments:association_evidence_adjust", args=[campaign.pk, evidence.pk])
    page = mclient.get(url)
    assert page.status_code == HTTPStatus.OK
    assert len(page.context["adjustments"]) == ADJUSTMENT_PAGE_SIZE
    assert page.context["adjustments"].paginator.count == ADJUSTMENT_HISTORY_COUNT
    assert page.context["evidence"].net_label == "160,00 €"
    assert page.context["form"]["expected_net_cents"].value() == ADJUSTMENT_HISTORY_TOTAL_CENTS
    assert page.context["form"]["expected_adjustment_count"].value() == ADJUSTMENT_HISTORY_COUNT
    html = page.content.decode()
    assert "Bisherige Korrekturen (60)" in html and "160,00 €" in html
    page2 = mclient.get(url, {"page": 2})
    assert page2.status_code == HTTPStatus.OK
    assert len(page2.context["adjustments"]) == ADJUSTMENT_PAGE_SIZE
    page3 = mclient.get(url, {"page": 3})
    assert len(page3.context["adjustments"]) == ADJUSTMENT_LAST_PAGE_SIZE


def test_package_page_shows_rebate_and_unknown_colonies(annual_setup):
    _actor, _client, _schedule, campaign = annual_setup
    ivr = FeeItem.objects.get(key="IVR")
    _assess_member_with_lines(annual_setup, "package-unknown-colonies", [{
        "item": ivr.pk, "label": ivr.name, "recipient": "Imkerverband Rheinland",
        "basis": "per_colony", "annual_cents": None, "per_colony_cents": 100,
        "colony_count": None, "amount_cents": 1000, "required": True,
        "district_rebate_cents": REBATE_CENTS,
    }])
    package = association_views.package_rows(campaign.pk)
    row = next(row for row in package["rows"] if row["recipient"] == "Imkerverband Rheinland")
    assert row["colony_known"] is False and row["colony_label"] == "unbekannt"
    assert row["rebate_label"] == "2,10 €"
    _manager, mclient = account("package-display-manager", READ)
    page = mclient.get(reverse("payments:association_accountability", args=[campaign.pk]))
    html = page.content.decode()
    assert "Rückvergütung enthalten" in html and "2,10 €" in html
    assert "unbekannt" in html


def test_accountability_export_limits_checked_before_serialization_and_other_projection(
    annual_setup, monkeypatch,
):
    _actor, _client, _schedule, campaign = annual_setup
    ivr = FeeItem.objects.get(key="IVR")
    _assess_member_with_lines(annual_setup, "export-early-member", [
        _ivr_line(ivr, PACKAGE_BASE_CENTS),
    ])
    _exporter, export_client = account("export-early-user", READ, EXPORT)
    url = reverse("payments:association_accountability_export", args=[campaign.pk])

    def fail(*args, **kwargs):
        raise AssertionError("unzulässige Projektion oder Serialisierung")

    monkeypatch.setattr(association_views, "MAX_EXPORT_ROWS", 0)
    monkeypatch.setattr(association_views, "_breakdown_csv", fail)
    response = export_client.post(url, {"kind": "breakdown"})
    assert response.status_code == HTTPStatus.BAD_REQUEST
    monkeypatch.undo()
    monkeypatch.setattr(association_views, "package_rows", fail)
    response = export_client.post(url, {"kind": "breakdown"})
    assert response.status_code in {HTTPStatus.OK, HTTPStatus.BAD_REQUEST}
    monkeypatch.undo()
    monkeypatch.setattr(association_views, "association_accountability", fail)
    response = export_client.post(url, {"kind": "package"})
    assert response.status_code in {HTTPStatus.OK, HTTPStatus.BAD_REQUEST}


def test_legacy_export_is_audited_limited_and_uses_central_formula_guard(
    annual_setup, monkeypatch,
):
    _actor, client, schedule, campaign = annual_setup
    member, own = member_for("legacy-export-audit", campaign)
    report(member, own, schedule, campaign, 10)
    assert confirm(client, campaign, token_for(client, campaign)).context["outcome"]["created"] == 1
    exporter, export_client = account("legacy-export-user", READ, EXPORT)
    url = reverse("payments:association_export", args=[campaign.pk])
    assert export_client.get(url).status_code == HTTPStatus.METHOD_NOT_ALLOWED
    assert export_client.head(url).status_code == HTTPStatus.METHOD_NOT_ALLOWED
    assert not AssociationExportRun.objects.exists()
    strict = Client(enforce_csrf_checks=True)
    strict.cookies = export_client.cookies
    assert strict.post(url).status_code == HTTPStatus.FORBIDDEN
    assert not AssociationExportRun.objects.exists()
    response = export_client.post(url)
    assert response.status_code == HTTPStatus.OK
    run = AssociationExportRun.objects.get()
    assert run.kind == AssociationExportRun.Kind.SUMMARY and run.actor == exporter
    assert run.row_count > 0
    monkeypatch.setattr(association_views, "MAX_EXPORT_ROWS", 0)
    limited = export_client.post(url)
    assert limited.status_code == HTTPStatus.BAD_REQUEST
    assert AssociationExportRun.objects.count() == 1
    monkeypatch.undo()
    monkeypatch.setattr(association_views, "MAX_EXPORT_BYTES", 10)
    sized = export_client.post(url)
    assert sized.status_code == HTTPStatus.BAD_REQUEST
    assert AssociationExportRun.objects.count() == 1
    monkeypatch.undo()
    assert association_views.safe_cell(" =1+1") == "' =1+1"
    assert association_views.safe_cell("'=1+1") == "''=1+1"
    assert association_views._csv_cell(uuid.uuid4()) != ""


def test_package_csv_keeps_negative_colony_delta_numeric_and_guards_text(annual_setup):
    _actor, _client, _schedule, campaign = annual_setup
    package = {"rows": [{
        "recipient": "=Formel", "group": "+Gruppe", "required_label": "Pflichtbeitrag",
        "item_label": "IVR-Mitgliedsbeitrag", "new_positions": 0,
        "correction_positions": 1, "colony_delta": NEGATIVE_COLONY_DELTA,
        "colony_known": True, "delta_cents": -500, "rebate_cents": 0, "rebate_known": True,
    }]}
    raw = association_views._package_csv(campaign, package, date(2027, 1, 1))
    rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig")), delimiter=";"))
    row = rows[0]
    assert row["Voelker_Delta"] == str(NEGATIVE_COLONY_DELTA)
    assert int(row["Voelker_Delta"]) == NEGATIVE_COLONY_DELTA
    assert row["Betrag_Delta_Cent"] == "-500"
    assert row["Empfaenger"] == "'=Formel"
    assert row["Beitragsgruppe"] == "'+Gruppe"


def test_association_evidence_requires_reason_for_new_entries_and_reads_legacy(annual_setup):
    actor, _client, _schedule, campaign = annual_setup
    manager, mclient = account("evidence-reason-manager", MANAGE)
    url = reverse("payments:association") + f"?jahr={campaign.pk}"
    page = mclient.get(url)
    assert page.status_code == HTTPStatus.OK
    html = page.content.decode()
    assert "Grund / Verwendungszweck" in html
    assert "Grund / Verwendungszweck (optional)" not in html
    missing_reason = evidence_data()
    missing_reason.pop("reason")
    assert mclient.post(url, missing_reason).status_code == HTTPStatus.BAD_REQUEST
    assert mclient.post(url, missing_reason | {"reason": "   "}).status_code == HTTPStatus.BAD_REQUEST
    assert not AssociationEvidence.objects.filter(kind="remittance").exists()
    legacy = AssociationEvidence.objects.create(
        campaign=campaign, kind="report", recipient="IVR", reference="Legacy-1",
        occurred_on=date(2027, 1, 2), reason="", actor=actor, snapshot={"synthetic": True},
    )
    page = mclient.get(url)
    assert page.status_code == HTTPStatus.OK
    assert "Legacy-1" in page.content.decode()
    assert mclient.post(url, evidence_data()).status_code == HTTPStatus.FOUND
    created = AssociationEvidence.objects.get(kind="remittance")
    assert created.reason == "Teilzahlung geprüft"
    assert AssociationAudit.objects.filter(action="evidence_create", evidence=created).exists()
    assert legacy.kind == "report"
