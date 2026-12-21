"""PostgreSQL integration tests for the cashier dashboard (#66)."""
import re
from datetime import date, timedelta
from http import HTTPStatus
from uuid import uuid4

import pytest
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import DirectPermissionGrant
from accounts.permissions import PermissionCode
from cashbook.models import CashAccount, CashEntry, CashReconciliation
from fees.models import (
    AnnualAssessment,
    AssociationEvidence,
    FeeItem,
    FeeRecipient,
    FeeSchedule,
)
from members.models import ColonyReportingYear, Member, MembershipType, MembershipTypeVersion
from payments import balances, ledger
from payments.models import (
    CaptureReview,
    ManualBookingDecision,
)

from .helpers import account

# Fixture accounts use force_login; real authentication tests retain Argon2.
pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]

READ = PermissionCode.PAYMENTS_READ
MANAGE = PermissionCode.PAYMENTS_MANAGE
EXPECTED_OPEN_RECEIVABLES = 3
EXPECTED_OVERDUE_RECEIVABLES = 2
IVR_BILLED_CENTS = 2750
IVR_REMITTED_CENTS = 1000
IVR_OPEN_CENTS = 1750
DIFFERENCE_CENTS = -500
QUERY_BUDGET = 100
OVERFLOW_ACCOUNTS = 101
OVERPAID_EVIDENCE_CENTS = 3000
OVERPAID_OPEN_CENTS = 0
EXPECTED_OVERPAID_CENTS = 1250
EXPECTED_OVERPAID_LABEL = "12,50 €"
EXPECTED_QUARANTINE_CURRENCIES = 2
DASHBOARD_SQL_ROWS = 25


def fee_liability_setup(actor):
    today = timezone.localdate()
    year = today.year
    campaign = ColonyReportingYear.objects.create(
        year=year, reference_date=date(year, 1, 1), opens_on=date(year - 1, 12, 1),
        closes_on=date(year, 1, 15), recorded_by=actor,
    )
    schedule = FeeSchedule.objects.create(
        year=year, version=1, matrix_mode=True, reporting_date=date(year, 1, 1),
        due_date=date(year, 2, 1), late_report_deadline=date(year, 3, 1),
        approved_at=timezone.now(), approved_by=actor, decision="Synthetischer Beschluss",
    )
    kind = MembershipType.objects.get(key="ORDINARY")
    version = MembershipTypeVersion.objects.create(
        membership_type=kind, valid_from=date(year, 1, 1), local_fee_exempt=False,
        approved_at=timezone.now(), approved_by=actor,
    )
    member = Member.objects.create(member_number="DASH-FEE", given_names="Geheim",
                                   family_name="Beitrag", contact_email="geheim-fee@example.invalid")
    ivr = FeeItem.objects.get(key="IVR")
    local = FeeItem.objects.get(key="LOCAL_CLUB")
    lines = [
        {"item": ivr.pk, "label": ivr.name, "recipient": "Imkerverband Rheinland",
         "basis": "annual", "annual_cents": 2750, "per_colony_cents": None, "colony_count": 0,
         "amount_cents": 2750, "required": True},
        {"item": local.pk, "label": local.name, "recipient": "Imkerverein Brohltal",
         "basis": "annual", "annual_cents": 1200, "per_colony_cents": None, "colony_count": 0,
         "amount_cents": 1200, "required": True},
    ]
    receivable = ledger.issue_receivable(
        member=member, source="annual-fee", reference=f"{year}:{member.pk}", amount_cents=3950,
        description=f"Jahresbeitrag {year}", due_on=date(year, 2, 1), actor=actor,
    )
    AnnualAssessment.objects.create(
        member=member, campaign=campaign, schedule=schedule, type_version=version,
        receivable=receivable, lines=lines, amount_cents=3950, due_on=date(year, 2, 1), actor=actor,
    )
    AssociationEvidence.objects.create(
        campaign=campaign, kind="remittance", recipient="Imkerverband Rheinland",
        reference="Abführung-1", occurred_on=today, amount_cents=1000, actor=actor,
        snapshot={"synthetic": True},
    )
    return campaign


def seed_finance_data(actor):
    today = timezone.localdate()
    member = Member.objects.create(
        member_number="DASH-1", given_names="Geheimname", family_name="Bienenhalter",
        contact_email="geheim@example.invalid", street="Geheimstraße 1",
    )
    claim_overdue = ledger.issue_receivable(
        member=member, source="dash", reference="overdue", amount_cents=1000,
        description="Geheime Forderung überfällig", due_on=today - timedelta(days=5), actor=actor,
    )
    ledger.issue_receivable(
        member=member, source="dash", reference="upcoming", amount_cents=500,
        description="Geheime Forderung bald", due_on=today + timedelta(days=10), actor=actor,
    )
    payment = ledger.record_manual_payment(
        member=member, source="dash", reference="payment", amount_cents=3000, method="bank",
        reason="Geheimer Zweck", actor=actor, donation_cents=500,
        details=ledger.ReceiptDetails(received_on=today),
    )
    ledger.record_manual_payment(
        member=None, source="dash", reference="donation", amount_cents=300, method="cash",
        reason="Spende", actor=actor, donation_cents=300,
        details=ledger.ReceiptDetails(received_on=today, donor_name="Geheimspender"),
    )
    second = ledger.record_manual_payment(
        member=member, source="dash", reference="payment-2", amount_cents=1200, method="cash",
        reason="Zweiter Eingang", actor=actor, details=ledger.ReceiptDetails(received_on=today),
    )
    ledger.allocate(payment=payment, receivable=claim_overdue, source="dash",
                    reference="allocation", amount_cents=800, reason="Zuordnung", actor=actor)
    refund = ledger.record_refund(
        payment=payment, source="dash", reference="refund", amount_cents=400, kind="refund",
        reason="Erstattung", actor=actor, donation_cents=100, occurred_on=today,
    )
    ManualBookingDecision.objects.create(
        payment=second, duplicate_reason="Geprüfter Zweitbeleg", candidate_ids=[payment.pk],
    )
    CaptureReview.objects.create(
        provider="mock", capture_reference="cap-1", order_reference="order-1",
        evidence_digest="a" * 64, amount_cents=2500, currency="EUR", code="unknown_order",
        actor=actor,
    )
    account_obj = CashAccount.objects.create(
        name="Dashboard-Bank", kind="bank", description="Synthetisch", opening_on=today - timedelta(days=30),
        opening_cents=10000, is_active=True, revision=0, submission_id=uuid4(), created_by=actor,
    )
    CashEntry.objects.create(
        account=account_obj, booking_date=today, amount_cents=2000, direction="in",
        category="income", voucher_number=f"KB-{today.year}-000001", reference="B1",
        purpose="Sonstige Einnahme", submission_id=uuid4(), actor=actor,
    )
    CashReconciliation.objects.create(
        account=account_obj, as_of_date=today, book_balance_cents=12000,
        actual_balance_cents=11500, difference_cents=-500, note="Kassensturz",
        submission_id=uuid4(), actor=actor,
    )
    return {
        "member": member, "payment": payment, "claim": claim_overdue, "refund": refund,
        "account": account_obj, "payment_credit": balances.credit(payment),
    }


def test_cashier_dashboard_aggregates_permissions_and_no_pii(local_cms):
    actor, reader = account("dashboard-reader", READ)
    _, manager = account("dashboard-manager", MANAGE)
    _, scoped = account("dashboard-scoped", MANAGE, scope=("payments", "1"))
    _, no_mfa = account("dashboard-no-mfa", READ, verified=False)
    _, outsider = account("dashboard-outsider", PermissionCode.MEMBERS_READ)
    campaign = fee_liability_setup(actor)
    seed_finance_data(actor)
    url = reverse("payments:cashier_dashboard")
    for denied in (Client(), scoped, no_mfa, outsider):
        assert denied.get(url).status_code == HTTPStatus.FORBIDDEN
    assert reader.post(url).status_code == HTTPStatus.METHOD_NOT_ALLOWED
    response = reader.get(url, {"jahr": campaign.year})
    assert response.status_code == HTTPStatus.OK
    context = response.context
    assert context["open_receivables_count"] == EXPECTED_OPEN_RECEIVABLES
    assert context["open_receivables_total"] == "46,50 €"
    assert context["overdue_count"] == EXPECTED_OVERDUE_RECEIVABLES and context["overdue_total"] == "41,50 €"
    assert context["due_soon_count"] == 1 and context["due_soon_total"] == "5,00 €"
    # 3000 bank - 500 donation - 800 allocation - 400 refund + 100 donation refund + 1200 cash = 2600
    assert context["credit_total"] == "26,00 €"
    assert context["payment_gross"] == "45,00 €"
    assert context["payment_fee"] == "unbekannt" and context["payment_net"] == "unbekannt"
    assert context["donation_remaining"] == "7,00 €"
    assert context["donation_original"] == "8,00 €"
    assert context["refund_total"] == "4,00 €"
    assert context["quarantine_count"] == 1 and context["duplicate_count"] == 1
    assert context["liabilities_error"] == ""
    rows = {row["recipient"]: row for row in context["liabilities"]}
    assert set(rows) == {"Imkerverband Rheinland"}
    assert rows["Imkerverband Rheinland"]["billed_cents"] == IVR_BILLED_CENTS
    assert rows["Imkerverband Rheinland"]["remitted_cents"] == IVR_REMITTED_CENTS
    assert rows["Imkerverband Rheinland"]["open_cents"] == IVR_OPEN_CENTS
    assert context["liability_open_total"] == "17,50 €"
    assert context["liability_rebate_total"] == "unbekannt"
    assert context["cashbook_total"] == "120,00 €"
    assert context["discrepancies"][0].name == "Dashboard-Bank"
    assert context["discrepancies"][0].difference_cents == DIFFERENCE_CENTS
    html = response.content.decode()
    assert len(re.findall(r'\bid="([^"]+)"', html)) == len(set(re.findall(r'\bid="([^"]+)"', html)))
    assert "Kassierer-Dashboard" in html
    assert "unbekannt" in html and "Imkerverband Rheinland" in html
    assert "Geheimname" not in html and "Bienenhalter" not in html
    assert "geheim@example.invalid" not in html and "Geheimstraße" not in html
    assert "Geheimspender" not in html and "Geheime Forderung" not in html
    assert "Geheimer Zweck" not in html
    # Ledger and cashbook are separate values; neither is folded into a combined balance.
    assert context["payment_gross"] != context["cashbook_total"]
    assert reader.get(url, {"jahr": "9999"}).status_code == HTTPStatus.BAD_REQUEST
    assert Client().get(reverse("accounts:home")).status_code == HTTPStatus.FOUND
    # Dashboard is read-only and does not mutate audit/rows.
    assert CashEntry.objects.count() == 1 and CashReconciliation.objects.count() == 1
    # Revocation takes effect immediately even for the same authorized account.
    DirectPermissionGrant.objects.filter(user=actor, permission=READ).update(revoked_at=timezone.now())
    assert reader.get(url).status_code == HTTPStatus.FORBIDDEN
    assert manager.get(url).status_code == HTTPStatus.OK


def test_cashier_dashboard_liabilities_fail_closed_on_invalid_snapshot(local_cms, monkeypatch):
    actor, client = account("dashboard-liab-reader", READ)
    campaign = fee_liability_setup(actor)
    from django.core.exceptions import ValidationError

    from fees import association_views

    def fail(*args, **kwargs):
        raise ValidationError("Auswertungsgrenze überschritten; keine unvollständige Summe.")

    monkeypatch.setattr(association_views, "snapshot_rows", fail)
    response = client.get(reverse("payments:cashier_dashboard"), {"jahr": campaign.year})
    assert response.status_code == HTTPStatus.OK
    assert response.context["liabilities"] is None
    assert response.context["liabilities_error"]
    assert response.context["liability_rows"] == []
    assert response.context["liability_open_total"] == "unbekannt"
    assert response.context["liability_rebate_total"] == "unbekannt"
    assert "unbekannt" in response.content.decode()
    invalid = client.get(reverse("payments:cashier_dashboard"), {"jahr": "9999"})
    assert invalid.status_code == HTTPStatus.BAD_REQUEST
    assert invalid.context["liability_open_total"] == "unbekannt"
    assert invalid.context["liability_rebate_total"] == "unbekannt"


def test_cashier_dashboard_queries_are_constant_with_growing_rows(local_cms):
    actor, client = account("dashboard-query", READ)
    today = timezone.localdate()
    member = Member.objects.create(member_number="DASH-Q", given_names="Query", family_name="Test")
    account_obj = CashAccount.objects.create(
        name="Query-Bank", kind="bank", opening_on=today - timedelta(days=30),
        opening_cents=100000, is_active=True, revision=0, submission_id=uuid4(), created_by=actor,
    )

    def book(index):
        ledger.record_manual_payment(
            member=member, source="dash-q", reference=f"q-{index}", amount_cents=100,
            method="cash", reason="Query", actor=actor,
            details=ledger.ReceiptDetails(received_on=today),
        )
        ledger.issue_receivable(
            member=member, source="dash-q", reference=f"r-{index}", amount_cents=50,
            description="Query", due_on=today, actor=actor,
        )
        CashEntry.objects.create(
            account=account_obj, booking_date=today, amount_cents=10, direction="in",
            category="income", voucher_number=f"KB-{today.year}-{index + 1:06d}",
            reference=f"Q-{index}", purpose="Query", submission_id=uuid4(), actor=actor,
        )

    url = reverse("payments:cashier_dashboard")
    for index in range(3):
        book(index)

    def queries():
        with CaptureQueriesContext(connection) as captured:
            response = client.get(url)
        assert response.status_code == HTTPStatus.OK
        return len(captured)

    baseline = queries()
    for index in range(3, 18):
        book(index)
    grown = queries()
    assert grown <= baseline + 1, (baseline, grown)
    assert grown <= QUERY_BUDGET, grown


def test_cashier_dashboard_formats_overpaid_liabilities(local_cms):
    actor, client = account("dashboard-overpaid", READ)
    campaign = fee_liability_setup(actor)
    AssociationEvidence.objects.create(
        campaign=campaign, kind="remittance", recipient="Imkerverband Rheinland",
        reference="Überzahlung", occurred_on=timezone.localdate(),
        amount_cents=OVERPAID_EVIDENCE_CENTS, actor=actor, snapshot={"synthetic": True},
    )
    response = client.get(reverse("payments:cashier_dashboard"), {"jahr": campaign.year})
    assert response.status_code == HTTPStatus.OK
    row = response.context["liabilities"][0]
    assert row["open_cents"] == OVERPAID_OPEN_CENTS
    assert row["overpaid_cents"] == EXPECTED_OVERPAID_CENTS
    assert row["overpaid_label"] == EXPECTED_OVERPAID_LABEL
    rendered = response.content.decode()
    assert f"Überzahlt: {EXPECTED_OVERPAID_LABEL}" in rendered
    assert "Überzahlt: " in rendered and " Cent" not in rendered


def test_cashier_dashboard_overflow_marks_cashbook_unknown(local_cms):
    actor, client = account("dashboard-overflow", READ)
    today = timezone.localdate()
    CashAccount.objects.bulk_create([
        CashAccount(
            name=f"Dashboard-Überlauf {index:03d}", kind="cash",
            opening_on=today - timedelta(days=5), opening_cents=100,
            submission_id=uuid4(), created_by=actor,
        )
        for index in range(OVERFLOW_ACCOUNTS)
    ])
    response = client.get(reverse("payments:cashier_dashboard"))
    assert response.status_code == HTTPStatus.OK
    context = response.context
    assert context["accounts_overflow"] is True
    assert context["cashbook_incomplete"] is True
    assert context["cashbook_total"] == "unbekannt"
    assert context["discrepancies"] is None and context["unreconciled"] is None
    html = response.content.decode()
    assert "Mehr als 100 Kassenkonten" in html and "unbekannt" in html


def test_cashier_dashboard_separates_quarantine_currencies(local_cms):
    actor, client = account("dashboard-currency", READ)
    today = timezone.localdate()
    CaptureReview.objects.create(
        provider="mock", capture_reference="eur-1", order_reference="order-eur",
        evidence_digest="c" * 64, amount_cents=2500, currency="EUR", code="unknown_order",
        actor=actor,
    )
    CaptureReview.objects.create(
        provider="mock", capture_reference="usd-1", order_reference="order-usd",
        evidence_digest="d" * 64, amount_cents=1000, currency="USD", code="unknown_order",
        actor=actor,
    )
    response = client.get(reverse("payments:cashier_dashboard"))
    assert response.status_code == HTTPStatus.OK
    context = response.context
    assert context["quarantine_count"] == EXPECTED_QUARANTINE_CURRENCIES
    assert context["quarantine_total"] == "unbekannt (Währungen nicht addiert)"
    rows = {row["currency"]: row for row in context["quarantine_rows"]}
    assert rows["EUR"]["amount_label"] == "25,00 €"
    assert rows["USD"]["amount_label"] == "10,00 USD"
    html = response.content.decode()
    assert "EUR: 25,00 €" in html and "USD: 10,00 USD" in html
    assert "35,00 €" not in html
    assert today


def test_cashier_dashboard_association_recipient_overflow_is_unknown(local_cms, monkeypatch):
    actor, client = account("dashboard-liability-overflow", READ)
    campaign = fee_liability_setup(actor)
    from fees import association_views

    def many_recipients(year):
        return [{
            "effective_lines": [{
                "item": None, "recipient": f"Empfänger {index:03d}",
                "amount_cents": 100, "label": "Position",
            }],
        } for index in range(101)]

    monkeypatch.setattr(association_views, "snapshot_rows", many_recipients)
    response = client.get(reverse("payments:cashier_dashboard"), {"jahr": campaign.year})
    assert response.status_code == HTTPStatus.OK
    assert response.context["liabilities"] is None
    assert "Mehr als 100" in response.context["liabilities_error"]
    assert response.context["liability_open_total"] == "unbekannt"
    assert "unbekannt" in response.content.decode()


def test_cashier_dashboard_groups_association_recipient_case_variants(local_cms):
    actor, client = account("dashboard-case-recipient", READ)
    campaign = fee_liability_setup(actor)
    AssociationEvidence.objects.create(
        campaign=campaign, kind="remittance", recipient="  IMKERVERBAND RHEINLAND  ",
        reference="Case-Variante", occurred_on=timezone.localdate(),
        amount_cents=IVR_OPEN_CENTS, actor=actor, snapshot={"synthetic": True},
    )
    response = client.get(reverse("payments:cashier_dashboard"), {"jahr": campaign.year})
    assert response.status_code == HTTPStatus.OK
    rows = response.context["liabilities"]
    assert len(rows) == 1
    assert rows[0]["recipient"] == "Imkerverband Rheinland"
    assert rows[0]["billed_cents"] == IVR_BILLED_CENTS
    assert rows[0]["remitted_cents"] == IVR_BILLED_CENTS
    assert rows[0]["open_cents"] == 0
    assert rows[0]["overpaid_cents"] == 0
    assert response.context["liability_open_total"] == "0,00 €"
    assert response.context["liability_rebate_total"] == "unbekannt"
    assert "Überzahlt" not in response.content.decode()


def test_cashier_dashboard_metric_failure_is_unknown(local_cms, monkeypatch):
    actor, client = account("dashboard-metric-failure", READ)

    def fail(*args, **kwargs):
        raise ValidationError("Aggregationsgrenze überschritten; keine unvollständige Summe.")

    monkeypatch.setattr(balances, "receivable_metrics", fail)
    monkeypatch.setattr(balances, "credit_metrics", fail)
    response = client.get(reverse("payments:cashier_dashboard"))
    assert response.status_code == HTTPStatus.OK
    context = response.context
    assert context["open_receivables_total"] == "unbekannt"
    assert context["overdue_total"] == "unbekannt"
    assert context["credit_total"] == "unbekannt"
    assert "Aggregationsgrenze" in context["metrics_error"]
    rendered = response.content.decode()
    assert "unbekannt" in rendered and "Aggregationsgrenze" in rendered


def test_cashier_dashboard_metrics_use_sql_aggregation_with_many_rows(local_cms):
    actor, client = account("dashboard-sql-metrics", READ)
    today = timezone.localdate()
    member = Member.objects.create(member_number="DASH-SQL", given_names="Sql", family_name="Test")
    for index in range(DASHBOARD_SQL_ROWS):
        ledger.issue_receivable(
            member=member, source="dash-sql", reference=f"r-{index}", amount_cents=100,
            description="SQL", due_on=today, actor=actor,
        )
        ledger.record_manual_payment(
            member=member, source="dash-sql", reference=f"p-{index}", amount_cents=200,
            method="bank", reason="SQL", actor=actor,
            details=ledger.ReceiptDetails(received_on=today),
        )
    with CaptureQueriesContext(connection) as captured:
        response = client.get(reverse("payments:cashier_dashboard"))
    assert response.status_code == HTTPStatus.OK
    assert response.context["open_receivables_count"] == DASHBOARD_SQL_ROWS
    assert response.context["open_receivables_total"] == "25,00 €"
    assert response.context["credit_count"] == DASHBOARD_SQL_ROWS
    assert response.context["credit_total"] == "50,00 €"
    assert len(captured) <= QUERY_BUDGET


def test_cashier_dashboard_uses_historical_recipient_snapshot_after_catalog_change(local_cms):
    actor, client = account("dashboard-recipient-change", READ)
    campaign = fee_liability_setup(actor)
    new_recipient = FeeRecipient.objects.create(key="NEW_ASSOC_DASH", name="Neuer Verband Dashboard")
    ivr = FeeItem.objects.get(key="IVR")
    ivr.recipient = new_recipient
    ivr.save(update_fields=["recipient"])
    response = client.get(reverse("payments:cashier_dashboard"), {"jahr": campaign.year})
    assert response.status_code == HTTPStatus.OK
    rows = response.context["liabilities"]
    assert len(rows) == 1
    row = rows[0]
    assert row["recipient"] == "Imkerverband Rheinland"
    assert row["billed_cents"] == IVR_BILLED_CENTS
    assert row["remitted_cents"] == IVR_REMITTED_CENTS
    assert row["open_cents"] == IVR_OPEN_CENTS
    assert row["overpaid_cents"] == 0
    assert "Neuer Verband Dashboard" not in response.content.decode()
