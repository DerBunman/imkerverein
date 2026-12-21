"""Synthetic annual workflow end-to-end across fees, ledger, cash book, association,
two read-only auditors and finance export (#182)."""
import csv
import io
from datetime import date, datetime, timedelta
from datetime import timezone as datetime_timezone
from http import HTTPStatus
from uuid import uuid4

import pytest
from django.db import connection
from django.urls import reverse
from django.utils import timezone

from accounts.permissions import PermissionCode
from annualcycle import projections as cycle_projections
from annualcycle import services as cycle_services
from cashbook import selectors as cashbook_selectors
from cashbook import services as cashbook_services
from cashbook.models import CashAccount, CashLedgerLink, FinanceExportRun
from fees import approval, association_views, catalog
from fees.models import (
    AnnualAssessment,
    AnnualChangeRequest,
    AnnualCorrection,
    AnnualSelection,
    AssessmentDocument,
    AssociationEvidence,
    AssociationEvidenceAdjustment,
    AssociationExportRun,
    AssociationReport,
    FeeItem,
    FeeSchedule,
    ManualNoticeDelivery,
)
from members import lifecycle
from members.models import ColonyCount, ColonyReportingYear, Member, MembershipType
from payments import access as payment_access
from payments import balances, finance_export, finance_integrity, ledger, manual
from payments.models import Allocation

from . import test_annual_batch
from .helpers import account, freeze_business_clock
from .test_annual_batch import confirm, member_for, report, token_for
from .test_association_accountability import adjustment_form, evidence_data
from .test_cashbook import request_for
from .test_fee_catalog import request_for as fee_request_for
from .test_finance_audit import ensure_seed_role, role_client
from .test_finance_export import parse_csv as parse_finance_csv

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.usefixtures("local_cms", "fast_fixture_passwords"),
]

MANAGE = PermissionCode.PAYMENTS_MANAGE
READ = PermissionCode.PAYMENTS_READ
EXPORT = PermissionCode.PAYMENTS_EXPORT
GENERATE = PermissionCode.FEES_ASSESSMENTS_GENERATE
ADJUST = PermissionCode.FEES_ASSESSMENTS_ADJUST
FEES_MANAGE = PermissionCode.FEES_MANAGE
FEES_APPROVE = PermissionCode.FEES_APPROVE
MEMBERS_READ = PermissionCode.MEMBERS_READ
MEMBERS_MANAGE = PermissionCode.MEMBERS_MANAGE
LIFECYCLE = PermissionCode.MEMBER_LIFECYCLE_MANAGE
MAIN_ASSESSMENT_CENTS = 6588
PASSIVE_ASSESSMENT_CENTS = 3750
BASE_COLONY_COUNT = 10
LATE_COLONY_COUNT = 15
LATE_COLONY_DELTA = LATE_COLONY_COUNT - BASE_COLONY_COUNT
CORRECTION_DELTA_CENTS = 880
CORRECTED_ASSESSMENT_CENTS = 7468
CORRECTED_OUTSTANDING_CENTS = 668
FIRST_PAYMENT_CENTS = 7000
FIRST_DONATION_CENTS = 200
FIRST_CREDIT_CENTS = 212
RELEASE_CENTS = 500
REFUND_CENTS = 600
REFUND_DONATION_CENTS = 100
REMAINING_DONATION_CENTS = 100
SECOND_PAYMENT_CENTS = 500
BANK_CLOSING_CENTS = 16400
CASH_CLOSING_CENTS = 1800
ACTIVE_LINKS = 3
ASSOCIATION_REPORT_MEMBERS = 2
IVR_REMITTED_CENTS = 3250
DIB_REMITTED_CENTS = 750
DIB_BILLED_BEFORE_CORRECTION_CENTS = 618
DIB_BILLED_CENTS = 748
DIB_OVERPAID_CENTS = 2
ASSOCIATION_GROSS_CENTS = 8518
ASSOCIATION_REMITTED_CENTS = 4000
ASSOCIATION_OPEN_CENTS = 4520
AUDIT_CLOSING_TOTAL = 18200
EXPECTED_EXPORT_RUNS = 2
EXPECTED_ASSESSMENT_DOCUMENTS = 2
DIB_ADVERTISING_RATE_CENTS = 26
DIB_ADVERTISING_BILLED_CENTS = DIB_ADVERTISING_RATE_CENTS * LATE_COLONY_COUNT
DIB_ADVERTISING_CORRECTION_CENTS = DIB_ADVERTISING_RATE_CENTS * LATE_COLONY_DELTA
DEFAULT_ASSESSMENT_CENTS = 6288
DEFAULT_CORRECTED_CENTS = 7168
PACKAGE_SINCE = date(2027, 1, 2)
E2E_DAYS = (date(2027, 1, 2), date(2027, 1, 3), date(2027, 1, 5))
FULL_REPORT_ROWS = 2
PII_MAIN_NAME = "Demo e2e-main"
PII_PASSIVE_NAME = "Demo e2e-passive"
FULL_REPORT_REFERENCE = "E2E-Verbandsmeldung-1"
PARTIAL_REPORT_REFERENCE = "E2E-Nachmeldung-1"
NEW_MEMBER_COUNT = 3
NEW_MEMBER_OPTION_CENTS = 450
NEW_MEMBER_OPTION_ONE_CENTS = 200
NEW_MEMBER_ASSESSMENT_CENTS = 5506


@pytest.fixture
def annual_setup(request, local_cms, monkeypatch):
    day = getattr(request, "param", E2E_DAYS[0])
    freeze_business_clock(monkeypatch, day)
    actor, client = account("batch-finance", MEMBERS_READ, GENERATE, ADJUST)
    schedule = test_annual_batch.complete_schedule(actor)
    schedule.approved_at = timezone.now()
    schedule.approved_by = actor
    schedule.save(update_fields=["approved_at", "approved_by"])
    campaign = ColonyReportingYear.objects.create(
        year=2027, reference_date=date(2027, 1, 1), opens_on=date(2026, 12, 1),
        closes_on=date(2027, 1, 15), recorded_by=actor,
    )
    return actor, client, schedule, campaign


def prepare_membership_report(client, path, data):
    response = client.post(path, data | {"action": "prepare"})
    assert response.status_code == HTTPStatus.OK, response.content
    return data | {"signature": response.context["confirmation"]["signature"]}


def export_rows(content):
    _, rows = parse_finance_csv(content)
    return rows


def summary_value(rows, art):
    return next(
        row["Betrag_Cent"] for row in rows
        if row["Bereich"] == "Summenabgleich" and row["Art"] == art
    )


class _AnnualWorkflow:
    def __init__(self, setup):
        self.batch_actor, self.batch_client, self.original_schedule, self.campaign = setup
        self.finance_actor, self.finance_client = account(
            "e2e-finance", READ, MANAGE, GENERATE, ADJUST, FEES_MANAGE, FEES_APPROVE,
            MEMBERS_READ, MEMBERS_MANAGE, LIFECYCLE,
        )
        self.finance_request = fee_request_for(self.finance_actor, self.finance_client)
        self.today = timezone.localdate()

    def run(self):
        self._tariff_and_type_change()
        self._assessments_and_delivery()
        self._membership_full_report_flow()
        self._ledger_flow()
        self._correction_flow()
        self._cashbook_flow()
        self._association_flow()
        self._cycle_flow()
        self._auditor_flow()
        self._export_flow()
        assert finance_integrity.scan() == {}

    def _tariff_and_type_change(self):
        copied = catalog.create_schedule(
            self.finance_request, 2027, copy_from=self.original_schedule.pk,
            reason="Synthetischer Tarifwechsel",
        )
        catalog.save_schedule(self.finance_request, copied.pk, copied.generation, {
            "reporting_date": self.original_schedule.reporting_date,
            "due_date": self.today,
            "late_report_deadline": self.original_schedule.late_report_deadline,
            "source_note": "Synthetische Quelle Tarifwechsel",
            "decision": "Synthetischer Beschluss Tarifwechsel",
        }, reason="Rahmendaten für Tarifwechsel")
        copied.refresh_from_db()
        local_rate = copied.rates.get(item__key="LOCAL_CLUB", membership_type__key="ORDINARY")
        catalog.save_rate(self.finance_request, copied.pk, copied.generation, {
            "item": local_rate.item, "membership_type": local_rate.membership_type,
            "association_group": None, "annual_cents": 1500,
            "per_colony_cents": local_rate.per_colony_cents,
            "includes_district_rebate_cents": local_rate.includes_district_rebate_cents,
            "enabled": True, "source_note": "Synthetische Tarifänderung",
        }, reason="Ortsbeitrag synthetisch geändert", key=local_rate.pk)
        copied.refresh_from_db()
        approval.approve_schedule(
            self.finance_request, copied.pk, copied.generation,
            reason="Synthetische Tariffreigabe",
        )
        self.schedule = FeeSchedule.objects.get(year=2027, version=copied.version)
        assert self.schedule.approved_at is not None
        self.main, self.main_own = member_for("e2e-main", self.campaign)
        self.passive_member, self.passive_own = member_for("e2e-passive", self.campaign)
        self._assert_initial_fixture_pii()
        response = self.finance_client.post(
            reverse("member_admin:lifecycle", args=[self.passive_member.pk]),
            {
                "expected": lifecycle.revision(self.passive_member),
                "reference": "Synthetischer Typwechsel", "confirm": "on",
                "kind": "type_change", "effective_date": "2027-01-01",
                "membership_type": MembershipType.objects.get(key="PASSIVE").pk,
            },
        )
        assert response.status_code == HTTPStatus.FOUND, response.content.decode()

    def _assert_initial_fixture_pii(self):
        # Guard against bogus PII sentinels that never existed in the fixture.
        assert f"{self.main.given_names} {self.main.family_name}" == PII_MAIN_NAME
        assert f"{self.passive_member.given_names} {self.passive_member.family_name}" == PII_PASSIVE_NAME
        assert self.main.member_number == "IV-e2e-main"
        assert self.passive_member.member_number == "IV-e2e-passive"
        assert self.main.contact_email == "e2e-main@example.invalid"
        assert self.passive_member.contact_email == "e2e-passive@example.invalid"
        assert self.main.street == "Alte Straße 1"

    def _pii_sentinels(self):
        return (
            PII_MAIN_NAME, PII_PASSIVE_NAME,
            "IV-e2e-main", "IV-e2e-passive",
            "e2e-main@example.invalid", "e2e-passive@example.invalid",
            "offline@example.org", "Alte Straße 1",
            str(self.main.pk), str(self.passive_member.pk),
        )

    def _assert_no_pii(self, text):
        for sentinel in self._pii_sentinels():
            assert sentinel not in text, sentinel

    def _assessments_and_delivery(self):
        report(self.main, self.main_own, self.schedule, self.campaign, 10)
        report(self.passive_member, self.passive_own, self.schedule, self.campaign, 0)
        token = token_for(self.batch_client, self.campaign)
        outcome = confirm(self.batch_client, self.campaign, token).context["outcome"]
        assert outcome == {"created": 2, "existing": 0, "skipped": []}
        self.main_assessment = AnnualAssessment.objects.get(
            member=self.main, campaign=self.campaign,
        )
        self.passive_assessment = AnnualAssessment.objects.get(
            member=self.passive_member, campaign=self.campaign,
        )
        assert self.main_assessment.amount_cents == MAIN_ASSESSMENT_CENTS
        assert self.passive_assessment.amount_cents == PASSIVE_ASSESSMENT_CENTS
        assert self.main_assessment.type_version.membership_type.key == "ORDINARY"
        assert self.passive_assessment.type_version.membership_type.key == "PASSIVE"
        assert self.main_assessment.receivable is not None
        assert self.passive_assessment.receivable is not None
        assert AssessmentDocument.objects.filter(
            notice__assessment=self.main_assessment,
        ).count() == 1
        assert AssessmentDocument.objects.filter(
            notice__assessment=self.passive_assessment,
        ).count() == 1
        self.passive_member.user = None
        self.passive_member.contact_email = "offline@example.org"
        self.passive_member.save(update_fields=["user", "contact_email"])
        assert self.passive_member.contact_email == "offline@example.org"
        self.passive_notice = self.passive_assessment.notices.get()
        delivery_base = reverse("member_admin:colony_batch") + "?zustellung=1"
        delivery_detail = delivery_base + f"&beleg={self.passive_notice.pk}"
        page = self.finance_client.get(delivery_detail)
        assert page.status_code == HTTPStatus.OK
        assert "Versand blockiert" in page.content.decode()
        delivery_data = {
            "method": "post", "occurred_on": self.today.isoformat(),
            "reason": "Brief synthetisch tatsächlich übergeben", "confirm": "on",
        }
        assert self.finance_client.post(
            delivery_detail, delivery_data,
        ).status_code == HTTPStatus.FOUND
        assert ManualNoticeDelivery.objects.filter(
            notice=self.passive_notice, revoked_at__isnull=True, method="post",
        ).exists()
        self.passive_notice.refresh_from_db()
        assert self.passive_notice.mail_event is None
        pdf = self.finance_client.get(
            reverse("payments:assessment_pdf", args=[self.passive_assessment.pk]),
        )
        assert pdf.status_code == HTTPStatus.OK and pdf.content.startswith(b"%PDF-")

    def _ledger_flow(self):
        self.payment = payment_access.record(
            request_for(self.finance_actor, self.finance_client),
            manual.Booking(
                member=self.main, reference="e2e-payment-1",
                amount_cents=FIRST_PAYMENT_CENTS, method="bank",
                details=ledger.ReceiptDetails(received_on=self.today),
                donation_cents=FIRST_DONATION_CENTS, keep_credit=False,
            ),
        )
        assert balances.outstanding(self.main_assessment.receivable) == 0
        assert balances.credit(self.payment) == FIRST_CREDIT_CENTS
        assert balances.donation(self.payment) == FIRST_DONATION_CENTS
        first_allocation = Allocation.objects.get(payment=self.payment)
        assert first_allocation.amount_cents == MAIN_ASSESSMENT_CENTS
        ledger.release(
            allocation=first_allocation, source="e2e", reference="release-1",
            amount_cents=RELEASE_CENTS, reason="Synthetische Rücknahme",
            actor=self.finance_actor,
        )
        assert balances.outstanding(self.main_assessment.receivable) == RELEASE_CENTS
        self.refund = ledger.record_refund(
            payment=self.payment, source="e2e", reference="refund-1",
            amount_cents=REFUND_CENTS, donation_cents=REFUND_DONATION_CENTS,
            kind="reversal", reason="Synthetische Rückbuchung",
            actor=self.finance_actor, occurred_on=self.today,
        )
        assert balances.credit(self.payment) == FIRST_CREDIT_CENTS
        assert balances.donation(self.payment) == REMAINING_DONATION_CENTS
        self.second_payment = payment_access.record(
            request_for(self.finance_actor, self.finance_client),
            manual.Booking(
                member=self.main, reference="e2e-payment-2",
                amount_cents=SECOND_PAYMENT_CENTS, method="cash",
                details=ledger.ReceiptDetails(received_on=self.today), keep_credit=False,
            ),
        )
        assert balances.outstanding(self.main_assessment.receivable) == 0
        assert balances.credit(self.payment) == 0
        assert balances.credit(self.second_payment) == FIRST_CREDIT_CENTS

    def _correction_flow(self):
        before = {
            row["recipient"]: row
            for row in association_views.association_liability_rows(self.campaign.pk)
        }
        dib_before = before["Deutscher Imkerbund"]
        assert dib_before["billed_cents"] == DIB_BILLED_BEFORE_CORRECTION_CENTS
        revised = report(
            self.main, self.main_own, self.schedule, self.campaign,
            LATE_COLONY_COUNT, reviewer=self.finance_client,
        )
        detail = (
            reverse("member_admin:colony_member", args=[self.main.pk])
            + f"?jahr={self.campaign.pk}"
        )
        response = self.finance_client.post(detail, {
            "action": "adjust", "confirm": "on",
            "expected_revision": revised.pk, "expected_previous": 0,
            "reason": "Synthetische Nachmeldung geprüft",
        })
        assert response.status_code == HTTPStatus.FOUND
        self.correction = AnnualCorrection.objects.get(assessment=self.main_assessment)
        assert self.correction.previous_cents == MAIN_ASSESSMENT_CENTS
        assert self.correction.delta_cents == CORRECTION_DELTA_CENTS
        assert self.correction.amount_cents == CORRECTED_ASSESSMENT_CENTS
        assert self.correction.receivable_id == self.main_assessment.receivable_id
        adjustment = self.correction.adjustment
        assert adjustment is not None
        assert adjustment.receivable_id == self.main_assessment.receivable_id
        assert adjustment.delta_cents == CORRECTION_DELTA_CENTS
        assert adjustment.source == "annual-correction"
        assert adjustment.reference == f"{self.main_assessment.pk}:{revised.pk}"
        self.main_assessment.refresh_from_db()
        assert self.main_assessment.amount_cents == MAIN_ASSESSMENT_CENTS
        assert balances.outstanding(self.main_assessment.receivable) == CORRECTED_OUTSTANDING_CENTS
        assert balances.credit(self.payment) == 0 and balances.credit(self.second_payment) == 0
        page = self.finance_client.get(detail)
        assert page.status_code == HTTPStatus.OK
        assert page.context["correction_page"].object_list[0].pk == self.correction.pk
        own_page = self.main_own.get(
            reverse("accounts:fees_own_detail", args=[self.campaign.pk]),
        )
        assert own_page.status_code == HTTPStatus.OK
        assert [item.pk for item in own_page.context["history"]] == [self.correction.pk]
        pdf = self.main_own.get(
            reverse("accounts:fees_own_pdf", args=[self.campaign.pk])
            + f"?fassung={self.correction.pk}",
        )
        assert pdf.status_code == HTTPStatus.OK and pdf.content.startswith(b"%PDF-")
        assert AssessmentDocument.objects.filter(
            notice__assessment=self.main_assessment,
        ).count() == EXPECTED_ASSESSMENT_DOCUMENTS
        # Book the base assessments on 2027-01-01 and only the correction on
        # 2027-01-02 so package_rows(since=...) proves the Nachmeldepaket delta
        # instead of mixing in the full base assessment (the model auto_add
        # timestamps otherwise use the wall clock outside the frozen localdate).
        AnnualAssessment.objects.filter(campaign=self.campaign).update(
            created_at=timezone.make_aware(datetime(2027, 1, 1, 12, 0)),
        )
        AnnualCorrection.objects.filter(pk=self.correction.pk).update(
            created_at=timezone.make_aware(datetime(2027, 1, 2, 12, 0)),
        )
        self.package_since = PACKAGE_SINCE

    def _cashbook_flow(self):
        request = request_for(self.finance_actor, self.finance_client)
        self.bank = cashbook_services.create_account(request, cashbook_services.AccountData(
            name="E2E-Bank", kind="bank", description="Synthetisch",
            opening_on=date(2027, 1, 1), opening_cents=10000,
            opening_reference="Synthetischer Kontoauszug", submission_id=uuid4(),
        ))
        self.cash = cashbook_services.create_account(request, cashbook_services.AccountData(
            name="E2E-Kasse", kind="cash", description="Synthetisch",
            opening_on=date(2027, 1, 1), opening_cents=1000,
            opening_reference="Synthetisches Zählprotokoll", submission_id=uuid4(),
        ))

        def book(account_obj, **values):
            payload = {
                "booking_date": self.today, "submission_id": uuid4(),
                "purpose": "Synthetischer E2E-Beleg",
            }
            payload.update(values)
            return cashbook_services.book_entry(
                request, account_obj, cashbook_services.EntryData(**payload),
            )

        book(self.bank, amount_cents=FIRST_PAYMENT_CENTS, direction="in",
             category="ledger_payment", payment=self.payment)
        book(self.bank, amount_cents=REFUND_CENTS, direction="out",
             category="ledger_refund", refund=self.refund)
        book(self.bank, amount_cents=500, direction="in", category="income",
             purpose="Sonstige Einnahme")
        book(self.bank, amount_cents=200, direction="out", category="expense",
             purpose="Sonstige Ausgabe")
        book(self.cash, amount_cents=SECOND_PAYMENT_CENTS, direction="in",
             category="ledger_payment", payment=self.second_payment)
        cashbook_services.create_transfer(request, cashbook_services.TransferData(
            from_account=self.bank, to_account=self.cash, booking_date=self.today,
            amount_cents=300, reference="E2E-Umbuchung",
            purpose="Synthetischer Transfer", submission_id=uuid4(),
        ))
        bank_balance = cashbook_selectors.account_balance(self.bank)
        cash_balance = cashbook_selectors.account_balance(self.cash)
        assert bank_balance == BANK_CLOSING_CENTS and cash_balance == CASH_CLOSING_CENTS
        for account_obj, actual in ((self.bank, bank_balance), (self.cash, cash_balance)):
            reconciliation = cashbook_services.record_reconciliation(
                request, account_obj, cashbook_services.ReconciliationData(
                    as_of_date=self.today, actual_cents=actual,
                    note="Synthetischer Kassenabgleich", submission_id=uuid4(),
                ),
            )
            assert reconciliation.difference_cents == 0
            preview = cashbook_selectors.close_preview(account_obj, 2027)
            assert preview["closing_cents"] == actual
            event = cashbook_services.close_period(
                request, account_obj, cashbook_services.PeriodData(
                    year=2027, reason="Synthetischer Jahresabschluss",
                    submission_id=uuid4(), preview_token=preview["token"],
                    expected_balance_cents=preview["closing_cents"],
                ),
            )
            assert event.kind == "close" and event.balance_cents == actual
        assert CashLedgerLink.objects.filter(released_by__isnull=True).count() == ACTIVE_LINKS

    def _membership_full_report_flow(self):
        report_path = reverse("payments:association_membership_report", args=[self.campaign.pk])
        preview = self.finance_client.get(report_path, {
            "stichtag": "2027-01-01", "recipient": "IVR", "kind": "full",
        })
        assert preview.status_code == HTTPStatus.OK
        report_data = {
            "action": "save", "reporting_date": "2027-01-01", "occurred_on": "2027-01-01",
            "recipient": "IVR", "kind": "full", "predecessor": "",
            "reference": FULL_REPORT_REFERENCE, "original_reviewed": "on", "confirm": "on",
            "digest": preview.context["form"].initial["digest"],
        }
        saved_report = prepare_membership_report(
            self.finance_client, report_path, report_data,
        )
        response = self.finance_client.post(
            report_path, saved_report | {"action": "save", "confirm": "on"},
        )
        assert response.status_code == HTTPStatus.FOUND
        full = AssociationReport.objects.get(reference=FULL_REPORT_REFERENCE)
        assert full.kind == AssociationReport.Kind.FULL
        assert full.predecessor_id is None
        assert full.snapshot_evidence_status == "verified"
        assert full.snapshot_count == full.rows.count() == FULL_REPORT_ROWS
        snapshots = {row.member_id: row.snapshot for row in full.rows.all()}
        assert snapshots[self.main.pk]["count"] == BASE_COLONY_COUNT
        assert snapshots[self.passive_member.pk]["count"] == 0
        self.full_report = full

    def _membership_partial_report_flow(self):
        full = self.full_report
        report_path = reverse("payments:association_membership_report", args=[self.campaign.pk])
        query = {
            "stichtag": "2027-01-02", "recipient": "IVR", "kind": "partial",
            "predecessor": str(full.pk),
        }
        initial = self.finance_client.get(report_path, query)
        assert initial.status_code == HTTPStatus.OK, initial.context.get("error")
        assert [row["id"] for row in initial.context["comparison"]["changed"]] == [
            str(self.main.pk),
        ]
        selection = query | {
            "action": "select",
            "digest": initial.context["form"].initial["digest"],
            "selected": [str(self.main.pk)],
        }
        preview = self.finance_client.post(report_path, selection)
        assert preview.status_code == HTTPStatus.OK
        partial_data = {
            "action": "save", "reporting_date": "2027-01-02", "occurred_on": "2027-01-02",
            "recipient": "IVR", "kind": "partial", "predecessor": str(full.pk),
            "reference": PARTIAL_REPORT_REFERENCE, "original_reviewed": "",
            "confirm": "on", "selected": [str(self.main.pk)],
            "digest": preview.context["form"].initial["digest"],
        }
        prepared = prepare_membership_report(
            self.finance_client, report_path, partial_data,
        )
        response = self.finance_client.post(
            report_path, prepared | {"action": "save", "confirm": "on"},
        )
        assert response.status_code == HTTPStatus.FOUND
        partial = AssociationReport.objects.get(reference=PARTIAL_REPORT_REFERENCE)
        assert partial.kind == AssociationReport.Kind.PARTIAL
        assert partial.predecessor_id == full.pk
        assert partial.snapshot_evidence_status == "verified"
        assert set(partial.rows.values_list("member_id", flat=True)) == {self.main.pk}
        row = partial.rows.get()
        assert row.snapshot["count"] == LATE_COLONY_COUNT
        assert row.snapshot["family_name"] == "e2e-main"
        assert partial.snapshot_count == 1
        assert full.rows.count() == FULL_REPORT_ROWS
        assert full.rows.get(member_id=self.main.pk).snapshot["count"] == BASE_COLONY_COUNT

    def _association_flow(self):
        self._membership_partial_report_flow()
        evidence_url = reverse("payments:association") + f"?jahr={self.campaign.pk}"
        for payload in (
            evidence_data(
                kind="report", reference="E2E-Meldung-1", amount="",
                liability_recipient="IVR", reason="Meldung dokumentiert",
            ),
            evidence_data(
                kind="remittance", reference="E2E-Abführung-IVR-1", amount="30.00",
                liability_recipient="IVR", reason="Teilzahlung IVR",
            ),
            evidence_data(
                kind="remittance", recipient="Deutscher Imkerbund",
                reference="E2E-Abführung-DIB-1", amount="7.50",
                liability_recipient="Deutscher Imkerbund", reason="Abschlag DIB",
            ),
        ):
            assert self.finance_client.post(
                evidence_url, payload,
            ).status_code == HTTPStatus.FOUND
        assert AssociationEvidence.objects.filter(
            campaign=self.campaign, kind="report",
        ).count() == 1
        ivr_evidence = AssociationEvidence.objects.get(
            campaign=self.campaign, reference="E2E-Abführung-IVR-1",
        )
        adjust_url = reverse(
            "payments:association_evidence_adjust",
            args=[self.campaign.pk, ivr_evidence.pk],
        )
        adjustment_payload = adjustment_form(
            self.finance_client, adjust_url, amount_delta="2.50",
            reference="E2E-Nachtrag-1", reason="Synthetischer Nachtrag",
            occurred_on="2027-01-02",
        )
        assert self.finance_client.post(
            adjust_url, adjustment_payload,
        ).status_code == HTTPStatus.FOUND
        assert AssociationEvidenceAdjustment.objects.filter(
            evidence=ivr_evidence, amount_delta_cents=250,
        ).exists()
        liability_rows = association_views.association_liability_rows(self.campaign.pk)
        by_name = {row["recipient"]: row for row in liability_rows}
        ivr_row = by_name["Imkerverband Rheinland"]
        assert ivr_row["remitted_cents"] == IVR_REMITTED_CENTS
        assert ivr_row["open_cents"] == ivr_row["billed_cents"] - IVR_REMITTED_CENTS
        assert ivr_row["overpaid_cents"] == 0
        dib_row = by_name["Deutscher Imkerbund"]
        assert dib_row["billed_cents"] == DIB_BILLED_CENTS
        assert dib_row["remitted_cents"] == DIB_REMITTED_CENTS
        assert dib_row["overpaid_cents"] == DIB_OVERPAID_CENTS
        assert dib_row["remitted_cents"] - dib_row["billed_cents"] == DIB_OVERPAID_CENTS
        assert dib_row["open_cents"] == 0
        accountability = association_views.association_accountability(self.campaign.pk)
        assert accountability["totals"]["gross_cents"] == ASSOCIATION_GROSS_CENTS
        assert accountability["totals"]["remitted_cents"] == ASSOCIATION_REMITTED_CENTS
        assert accountability["totals"]["open_cents"] == ASSOCIATION_OPEN_CENTS
        assert accountability["totals"]["open_cents"] == sum(
            row["open_cents"] for row in liability_rows
        )
        assert accountability["totals"]["overpaid_cents"] == DIB_OVERPAID_CENTS
        self.accountability = accountability
        package = association_views.package_rows(self.campaign.pk)
        assert package["total_delta_cents"] == ASSOCIATION_GROSS_CENTS
        assert all(row["recipient"] != "Imkerverein Brohltal" for row in package["rows"])
        dib_full = next(
            row for row in package["rows"]
            if row["item_label"] == "DIB-Werbebeitrag" and row["delta_cents"] > 0
        )
        assert dib_full["new_positions"] == 1
        assert dib_full["correction_positions"] == 0
        assert dib_full["delta_cents"] == DIB_ADVERTISING_BILLED_CENTS
        package_since = association_views.package_rows(
            self.campaign.pk, since=self.package_since,
        )
        assert package_since["total_delta_cents"] == CORRECTION_DELTA_CENTS
        assert all(row["new_positions"] == 0 for row in package_since["rows"])
        assert all(row["correction_positions"] >= 1 for row in package_since["rows"])
        dib_advertising = next(
            row for row in package_since["rows"]
            if row["item_label"] == "DIB-Werbebeitrag" and row["delta_cents"] > 0
        )
        assert dib_advertising["recipient"] == "Deutscher Imkerbund"
        assert dib_advertising["correction_positions"] == 1
        assert dib_advertising["new_positions"] == 0
        assert dib_advertising["colony_delta"] == LATE_COLONY_DELTA
        assert dib_advertising["delta_cents"] == DIB_ADVERTISING_CORRECTION_CENTS

    def _cycle_flow(self):
        request = request_for(self.finance_actor, self.finance_client)
        version = cycle_services.create_version(
            request, year=2027, reason="Synthetischer Jahresablauf",
        )
        cycle_services.activate_version(
            request, version, reason="Synthetischer Jahresablauf aktiviert",
        )
        indicators = cycle_projections._completion_statuses({2027})[2027]
        assert "Meldung und Abführung dokumentiert" in (
            indicators["association_report_remittance"]["state_label"]
        )
        assert "Alle Kassenkonten abgeschlossen" in (
            indicators["cash_close_audit"]["state_label"]
        )

    def _auditor_flow(self):
        auditor_role = ensure_seed_role()
        assert list(auditor_role.permissions.values_list("permission", flat=True)) == [READ]
        auditors = [
            role_client(name, valid_until=timezone.now() + timedelta(days=30))
            for name in ("e2e-auditor-one", "e2e-auditor-two")
        ]
        audit_url = reverse("payments:finance_audit")
        for auditor_user, auditor_client, assignment, _role in auditors:
            assert assignment.user_id == auditor_user.pk
            response = auditor_client.get(audit_url, {"jahr": "2027"})
            assert response.status_code == HTTPStatus.OK
            assert response.context["cash"]["totals"]["closing_cents"] == AUDIT_CLOSING_TOTAL
            assert response.context["ledger"]["unknown"] is False
            assert auditor_client.get(
                reverse("cashbook:annual_report"), {"jahr": "2027"},
            ).status_code == HTTPStatus.OK
            self._assert_auditor_read_only(auditor_client)
        assert auditors[0][0].pk != auditors[1][0].pk
        auditor_ids = [item[0].pk for item in auditors]
        assert not AssociationExportRun.objects.filter(actor_id__in=auditor_ids).exists()
        self.auditors = auditors

    def _assert_auditor_read_only(self, auditor_client):
        assert auditor_client.get(
            reverse("payments:finance_export"),
        ).status_code == HTTPStatus.FORBIDDEN
        assert auditor_client.post(
            reverse("payments:finance_export"), {"file_format": "csv", "year": "2027"},
        ).status_code == HTTPStatus.FORBIDDEN
        assert auditor_client.post(
            reverse("payments:association_accountability_export", args=[2027]),
            {"kind": "breakdown"},
        ).status_code == HTTPStatus.FORBIDDEN
        assert auditor_client.post(
            reverse("payments:association"), evidence_data(reference="Verboten"),
        ).status_code == HTTPStatus.FORBIDDEN
        assert auditor_client.post(
            reverse("cashbook:account_create"),
            {
                "name": "Verbotenes Konto", "kind": "bank", "description": "",
                "opening_on": "2027-01-01", "opening": "10.00",
                "opening_reference": "Verboten", "submission_id": str(uuid4()),
            },
        ).status_code == HTTPStatus.FORBIDDEN
        assert not CashAccount.objects.filter(name="Verbotenes Konto").exists()
        assert auditor_client.post(
            reverse("payments:credit"), {"confirm": "on"},
        ).status_code == HTTPStatus.FORBIDDEN

    def _export_flow(self):
        exporter, exporter_client = account("e2e-exporter", READ, EXPORT)
        assert exporter.pk not in {item[0].pk for item in self.auditors}
        self._association_export(exporter, exporter_client)
        self._finance_export(exporter, exporter_client)

    def _association_export(self, exporter, exporter_client):
        breakdown = exporter_client.post(
            reverse("payments:association_accountability_export", args=[2027]),
            {"kind": "breakdown"},
        )
        assert breakdown.status_code == HTTPStatus.OK
        breakdown_text = breakdown.content.decode("utf-8-sig")
        assert "Imkerverband Rheinland" in breakdown_text
        self._assert_no_pii(breakdown_text)
        assert AssociationExportRun.objects.filter(
            kind="breakdown", actor=exporter,
        ).count() == 1
        package = exporter_client.post(
            reverse("payments:association_accountability_export", args=[2027]),
            {"kind": "package", "seit": self.package_since.isoformat()},
        )
        assert package.status_code == HTTPStatus.OK
        package_text = package.content.decode("utf-8-sig")
        self._assert_no_pii(package_text)
        rows = list(csv.reader(io.StringIO(package_text), delimiter=";"))
        assert rows[0] == [
            "Jahr", "Nachmeldung_seit", "Empfaenger", "Beitragsgruppe", "Art",
            "Position", "Neue_Positionen", "Korrekturpositionen", "Voelker_Delta",
            "Betrag_Delta_Cent", "Rueckverguetung_Cent", "Rueckverguetung_bekannt",
        ]
        package_rows = rows[1:]
        assert sum(int(row[9]) for row in package_rows) == CORRECTION_DELTA_CENTS
        dib_rows = [
            row for row in package_rows
            if row[2] == "Deutscher Imkerbund" and row[5] == "DIB-Werbebeitrag"
        ]
        assert len(dib_rows) == 1
        assert dib_rows[0][1] == self.package_since.isoformat()
        assert dib_rows[0][6] == "0"
        assert dib_rows[0][7] == "1"
        assert dib_rows[0][8] == str(LATE_COLONY_DELTA)
        assert dib_rows[0][9] == str(DIB_ADVERTISING_CORRECTION_CENTS)
        assert AssociationExportRun.objects.filter(
            kind="package", actor=exporter, filtered=True,
        ).count() == 1

    def _finance_export(self, exporter, exporter_client):
        export_url = reverse("payments:finance_export")
        export_filter = {"from_date": "2026-12-01", "to_date": self.today.isoformat()}
        response = exporter_client.post(
            export_url, {"file_format": "csv"} | export_filter,
        )
        assert response.status_code == HTTPStatus.OK
        rows = export_rows(response.content)
        header = list(rows[0].keys()) if rows else []
        assert header == list(finance_export.COLUMNS)
        self._assert_export_sections_and_sums(rows)
        raw = response.content.decode("utf-8-sig")
        self._assert_no_pii(raw)
        assert self.finance_client.post(
            export_url, {"file_format": "csv"} | export_filter,
        ).status_code == HTTPStatus.FORBIDDEN
        second = exporter_client.post(
            export_url, {"file_format": "csv"} | export_filter,
        )
        assert second.status_code == HTTPStatus.OK
        assert second.content == response.content
        assert FinanceExportRun.objects.filter(
            actor=exporter,
        ).count() == EXPECTED_EXPORT_RUNS

    def _assert_export_sections_and_sums(self, rows):
        sections = {row["Bereich"] for row in rows}
        for expected in (
            "Forderung", "Forderungskorrektur", "Zahlung", "Zuordnungsrücknahme",
            "Rückbuchung", "Spendenbestand", "Kassenkonto", "Kassenbeleg", "Umbuchung",
            "Kassenbestand", "Kassenabschluss", "Kassenabgleich", "Verband",
            "Summenabgleich",
        ):
            assert expected in sections, (expected, "|".join(sorted(sections)))
        assert summary_value(rows, "Forderungen gesamt") == str(
            self.main_assessment.amount_cents + self.passive_assessment.amount_cents
        )
        assert summary_value(rows, "Forderungskorrekturen") == str(CORRECTION_DELTA_CENTS)
        assert summary_value(rows, "Zahlungen brutto") == str(7500)
        assert summary_value(rows, "Rückbuchungen") == "-600"
        assert summary_value(rows, "Rückbuchungs-Spenden") == "-100"
        assert summary_value(rows, "Zuordnungen") == "-7300"
        assert summary_value(rows, "Zuordnungsrücknahmen") == "500"
        assert summary_value(rows, "Freies Guthaben (Export)") == "0"
        assert summary_value(rows, "Verbleibender Spendenanteil (Export)") == "100"
        assert summary_value(rows, "Kasse Endbestand: E2E-Bank") == "16400"
        assert summary_value(rows, "Kasse Endbestand: E2E-Kasse") == "1800"
        assert summary_value(rows, "Verband Soll gesamt") == str(
            self.accountability["totals"]["gross_cents"]
        )
        assert summary_value(rows, "Verband Ist gesamt") == str(
            self.accountability["totals"]["remitted_cents"]
        )


@pytest.mark.parametrize(
    "annual_setup", E2E_DAYS, ids=lambda day: day.isoformat(), indirect=True,
)
def test_synthetic_annual_workflow_end_to_end(annual_setup):
    _AnnualWorkflow(annual_setup).run()


def _admit_new_member(manager_client, schedule, campaign):
    admission_path = reverse("member_admin:manual_admission")
    admission_data = {
        "person_kind": "adult", "given_names": "Demo", "family_name": "e2e-new",
        "street": "Neue Straße 3", "postal_code": "01234", "locality": "Musterort",
        "birth_date": "", "membership_type": MembershipType.objects.get(key="ORDINARY").pk,
        "entry_date": "2027-01-01", "decision_date": "2027-01-02",
        "resolution_reference": "Beschluss 2027-01-02",
        "paper_reference": "Papierantrag 2027-01-02",
        "beekeeping": "keeping", "colony_count": str(NEW_MEMBER_COUNT), "confirm": "on",
    }
    response = manager_client.post(admission_path, admission_data)
    assert response.status_code == HTTPStatus.FOUND, response.content.decode()
    member = Member.objects.get(family_name="e2e-new")
    assert member.user_id is None and member.contact_email == ""
    membership = member.memberships.get()
    assert membership.valid_from == date(2027, 1, 1)
    assert membership.membership_type.key == "ORDINARY"
    assert member.initial_beekeeping == "keeping"
    assert member.initial_colony_count == NEW_MEMBER_COUNT
    assert member.changes.get(action="manual_admission").details["paper_reference"] == (
        "Papierantrag 2027-01-02"
    )
    assert schedule.pk is not None and campaign.pk is not None
    return member


def _report_and_switch_insurance(manager_client, member, schedule, campaign):
    report_url = reverse("member_admin:colony_member", args=[member.pk]) + (
        f"?jahr={campaign.pk}"
    )
    option_one = FeeItem.objects.get(key="IGV_EXTRA_200")
    option_two = FeeItem.objects.get(key="IGV_EXTRA_450")
    response = manager_client.post(report_url, {
        "action": "save", "count": NEW_MEMBER_COUNT, "expected": 0,
        "expected_selection": 0, "schedule_id": schedule.pk,
        "reason": "Synthetische Erstmeldung Neuaufnahme", "options": [option_one.pk],
    })
    assert response.status_code == HTTPStatus.FOUND, response.content.decode()
    selection_one = AnnualSelection.objects.get(member=member, campaign=campaign)
    assert selection_one.number == 1 and selection_one.items == [option_one.pk]
    revision = ColonyCount.objects.get(
        member=member, reporting_year=campaign,
    ).current_revision
    response = manager_client.post(report_url, {
        "action": "save", "count": NEW_MEMBER_COUNT, "expected": revision.pk,
        "expected_selection": selection_one.pk, "schedule_id": schedule.pk,
        "reason": "Synthetischer Versicherungswechsel vor Abrechnung",
        "options": [option_two.pk],
    })
    assert response.status_code == HTTPStatus.FOUND, response.content.decode()
    selections = list(AnnualSelection.objects.filter(
        member=member, campaign=campaign,
    ).order_by("number"))
    assert [item.items for item in selections] == [[option_one.pk], [option_two.pk]]
    selection_two = selections[-1]
    assert ColonyCount.objects.get(
        member=member, reporting_year=campaign,
    ).current_revision_id == revision.pk
    token = token_for(manager_client, campaign)
    outcome = confirm(manager_client, campaign, token).context["outcome"]
    assert outcome == {"created": 1, "existing": 0, "skipped": []}
    assessment = AnnualAssessment.objects.get(member=member, campaign=campaign)
    assert assessment.amount_cents == NEW_MEMBER_ASSESSMENT_CENTS
    assert assessment.selection_id == selection_two.pk
    option_lines = [line for line in assessment.lines if line["item"] == option_two.pk]
    assert len(option_lines) == 1
    assert option_lines[0]["amount_cents"] == NEW_MEMBER_OPTION_CENTS
    assert sum(line["amount_cents"] for line in assessment.lines) == NEW_MEMBER_ASSESSMENT_CENTS
    assert balances.outstanding(assessment.receivable) == NEW_MEMBER_ASSESSMENT_CENTS
    return assessment, selection_two, option_one


def _request_blocked_insurance_change(manager_client, context):
    member, schedule, campaign, assessment, selection_two, option_one = context
    detail = reverse("member_admin:colony_member", args=[member.pk]) + f"?jahr={campaign.pk}"
    change_page = manager_client.get(detail + "&aenderung=1")
    assert change_page.status_code == HTTPStatus.OK
    form = change_page.context["report_form"]
    assert form is not None
    response = manager_client.post(detail, {
        "action": "request", "count": NEW_MEMBER_COUNT,
        "expected": assessment.colony_revision_id,
        "expected_selection": selection_two.pk, "schedule_id": schedule.pk,
        "submission_id": form["submission_id"].value(),
        "reason": "Synthetischer Versicherungswechsel nach Abrechnung",
        "options": [option_one.pk],
    })
    assert response.status_code == HTTPStatus.FOUND, response.content.decode()
    change = AnnualChangeRequest.objects.get(assessment=assessment)
    assert change.status == "pending"
    assert change.proposed_items == [option_one.pk]
    assert change.proposed_cents == (
        NEW_MEMBER_ASSESSMENT_CENTS - NEW_MEMBER_OPTION_CENTS + NEW_MEMBER_OPTION_ONE_CENTS
    )
    pending = manager_client.get(detail).context["pending_change"]
    assert pending.approval_blocker
    decision = {
        "action": "decide_change", "key": change.pk, "outcome": "approved",
        "reason": "Geprüft", "confirm": "on",
    }
    assert manager_client.post(detail, decision).status_code == HTTPStatus.FOUND
    change.refresh_from_db()
    assert change.status == "pending"
    assert not assessment.corrections.exists()
    assert AnnualSelection.objects.filter(
        member=member, campaign=campaign,
    ).order_by("-number").first().pk == selection_two.pk
    assert balances.outstanding(assessment.receivable) == NEW_MEMBER_ASSESSMENT_CENTS
    assert manager_client.post(
        detail, decision | {"outcome": "rejected"},
    ).status_code == HTTPStatus.FOUND
    change.refresh_from_db()
    assert change.status == "rejected"


def test_synthetic_new_admission_and_insurance_switch_end_to_end(annual_setup):
    _, _, schedule, campaign = annual_setup
    manager, manager_client = account(
        "e2e-new-member-manager", MEMBERS_READ, MEMBERS_MANAGE,
        PermissionCode.MEMBERS_APPLICATIONS, GENERATE, ADJUST,
    )
    member = _admit_new_member(manager_client, schedule, campaign)
    assessment, selection_two, option_one = _report_and_switch_insurance(
        manager_client, member, schedule, campaign,
    )
    _request_blocked_insurance_change(
        manager_client, (member, schedule, campaign, assessment, selection_two, option_one),
    )
    assert finance_integrity.scan() == {}


def test_fin11_stale_evidence_post_still_binds_current_finance_snapshot(annual_setup):
    """FIN-11 remains an explicitly open P2 boundary; this pins current behavior.

    `record_evidence` recomputes `snapshot=summarize(year)` at POST time and has
    no preview digest. A stale form from an earlier reviewed state therefore
    stores the changed finance state. If FIN-11 is fixed later, the stale POST
    must be rejected and this test must be replaced by the new binding test.
    """
    _, client, schedule, campaign = annual_setup
    manager, manager_client = account(
        "fin11-manager", MANAGE, MEMBERS_READ, ADJUST,
    )
    member, own = member_for("fin11-member", campaign)
    report(member, own, schedule, campaign, 10)
    assert confirm(client, campaign, token_for(client, campaign)).context[
        "outcome"
    ]["created"] == 1
    evidence_url = reverse("payments:association") + f"?jahr={campaign.pk}"
    reviewed_page = manager_client.get(evidence_url)
    assert reviewed_page.status_code == HTTPStatus.OK
    reviewed = association_views.summarize(campaign.pk)
    assert reviewed["colonies"] == BASE_COLONY_COUNT
    assert sum(group["cents"] for group in reviewed["groups"]) == DEFAULT_ASSESSMENT_CENTS

    revised = report(member, own, schedule, campaign, 15, reviewer=manager_client)
    detail = reverse("member_admin:colony_member", args=[member.pk]) + f"?jahr={campaign.pk}"
    response = manager_client.post(detail, {
        "action": "adjust", "confirm": "on", "expected_revision": revised.pk,
        "expected_previous": 0, "reason": "FIN-11 synthetische Finanzänderung",
    })
    assert response.status_code == HTTPStatus.FOUND
    changed = association_views.summarize(campaign.pk)
    assert changed["colonies"] == LATE_COLONY_COUNT
    assert sum(group["cents"] for group in changed["groups"]) == DEFAULT_CORRECTED_CENTS
    assert reviewed != changed

    response = manager_client.post(evidence_url, evidence_data(
        kind="report", reference="FIN-11-Grenzpfad", amount="",
        liability_recipient="IVR", reason="FIN-11 aktueller Stand beim POST",
    ))
    assert response.status_code == HTTPStatus.FOUND
    evidence = AssociationEvidence.objects.get(
        campaign=campaign, reference="FIN-11-Grenzpfad",
    )
    assert evidence.snapshot == changed
    assert evidence.snapshot["colonies"] == LATE_COLONY_COUNT
    assert evidence.snapshot["groups"] == changed["groups"]
    assert finance_integrity.scan() == {}


def test_frozen_business_clock_preserves_explicit_timestamps_for_refunds(monkeypatch):
    freeze_business_clock(monkeypatch, date(2027, 1, 5))
    historical = datetime(2027, 1, 2, 11, 0, tzinfo=datetime_timezone.utc)
    assert timezone.localdate() == date(2027, 1, 5)
    assert timezone.localtime().date() == date(2027, 1, 5)
    assert timezone.localdate(historical) == date(2027, 1, 2)
    assert timezone.localtime(historical).date() == date(2027, 1, 2)
    actor, _client = account("clock-refund")
    member = Member.objects.create(
        member_number="CLK-1", given_names="Clock", family_name="Refund",
        contact_email="clock-refund@example.invalid",
    )
    receivable = ledger.issue_receivable(
        member=member, source="clock", reference="clock-fee", amount_cents=1000,
        description="Synthetisch", due_on=date(2027, 1, 2), actor=actor,
    )
    payment = ledger.record_manual_payment(
        member=member, source="clock", reference="clock-payment", amount_cents=1000,
        method="bank", reason="Synthetisch", actor=actor,
        details=ledger.ReceiptDetails(received_on=date(2027, 1, 2)),
    )
    allocation = ledger.allocate(
        payment=payment, receivable=receivable, source="clock",
        reference="clock-allocation", amount_cents=1000,
        reason="Synthetisch", actor=actor,
    )
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE payments_allocation SET created_at = %s WHERE id = %s",
            (historical, allocation.pk),
        )
    refund = ledger.record_refund(
        payment=payment, source="clock", reference="clock-refund",
        amount_cents=100, kind="refund", reason="Synthetisch", actor=actor,
        occurred_on=date(2027, 1, 4), releases={allocation.pk: 100},
    )
    assert refund.occurred_on == date(2027, 1, 4)
