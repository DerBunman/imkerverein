"""PostgreSQL integration tests for the complete finance export (#67)."""
import csv
import io
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta
from http import HTTPStatus
from uuid import uuid4
from zipfile import ZipFile

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import close_old_connections, connection, connections, transaction
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import DirectPermissionGrant, Role, RoleAssignment, RolePermission
from accounts.permissions import PermissionCode
from cashbook import access as cashbook_access
from cashbook import selectors as cashbook_selectors
from cashbook.models import (
    CashAccount,
    CashEntry,
    CashPeriodEvent,
    CashReconciliation,
    CashTransfer,
    FinanceExportRun,
)
from fees.models import (
    AnnualAssessment,
    AssociationEvidence,
    FeeItem,
    FeePaymentPolicy,
    FeeRecipient,
    FeeSchedule,
)
from members.models import ColonyReportingYear, Member, MembershipType, MembershipTypeVersion
from payments import balances, finance_export, ledger
from payments.models import (
    Allocation,
    CaptureReview,
    ManualBookingDecision,
    Payment,
    PaymentMemberCorrection,
    Receivable,
    Refund,
)

from .helpers import account

# Fixture accounts use force_login; real authentication tests retain Argon2.
pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]

READ = PermissionCode.PAYMENTS_READ
MANAGE = PermissionCode.PAYMENTS_MANAGE
EXPORT = PermissionCode.PAYMENTS_EXPORT
PAYMENT_ROW_COUNT = 3
BANK_CLOSING_CENTS = 11400
CASH_CLOSING_CENTS = 1500
BELEG_COUNT = 11
EXPORT_RUN_COUNT = 2
EXPECTED_COLUMNS = 20
QUERY_BUDGET = 120
RACE_PAYMENT_CENTS = 1234
OVERPAY_EXPORT_CENTS = 3500
FUTURE_EXPORT_EVIDENCE_CENTS = 999
NORD_FEE_CENTS = 1000
EXPECTED_OPEN_VERBAND_CENTS = 1000
EXPECTED_OVERPAID_VERBAND_CENTS = 1750
TRANSFER_ENTRY_COUNT = 2
PSEUDONYM_COUNT = 2
REMITTANCE_VARIANTS = 400


def export_data(**changes):
    return {"file_format": "csv", "year": "", "from_date": "", "to_date": "", "account": ""} | changes


def parse_csv(content):
    text = content.decode("utf-8-sig")
    reader = csv.reader(io.StringIO(text), delimiter=";")
    header = next(reader)
    rows = [dict(zip(header, row, strict=True)) for row in reader]
    return header, rows


def make_csv(rows):
    return [row for row in rows if row["Bereich"] == "Summenabgleich"]


def summary_values(rows, art):
    row = next(item for item in rows if item["Bereich"] == "Summenabgleich" and item["Art"] == art)
    return row["Betrag_Cent"]


def setup_full_export(actor):
    today = timezone.localdate()
    year = today.year
    member = Member.objects.create(
        member_number="EXP-1", given_names="Testperson", family_name="Biene",
        contact_email="testperson@example.invalid", street="Geheimstraße 9",
    )
    other_member = Member.objects.create(
        member_number="EXP-2", given_names="Andere", family_name="Person",
        contact_email="andere@example.invalid",
    )
    claim1 = ledger.issue_receivable(
        member=member, source="exp-export", reference="claim-1", amount_cents=1000,
        description="Beitrag 1", due_on=today, actor=actor,
    )
    claim2 = ledger.issue_receivable(
        member=member, source="exp-export", reference="claim-2", amount_cents=500,
        description="Beitrag 2", due_on=today, actor=actor,
    )
    payment1 = ledger.record_manual_payment(
        member=member, source="exp-export", reference="payment-1", amount_cents=3000,
        method="bank", reason="Mitgliedszahlung", actor=actor, donation_cents=500,
        details=ledger.ReceiptDetails(received_on=today, external_reference="Bankbeleg 1"),
    )
    payment2 = ledger.record_manual_payment(
        member=member, source="exp-export", reference="payment-2", amount_cents=1200,
        method="cash", reason="Barzahlung", actor=actor,
        details=ledger.ReceiptDetails(received_on=today, external_reference="Barbeleg 2"),
    )
    ledger.record_manual_payment(
        member=None, source="exp-export", reference="donation-1", amount_cents=300,
        method="cash", reason="Spende", actor=actor, donation_cents=300,
        details=ledger.ReceiptDetails(received_on=today, donor_name="Geheimspender"),
    )
    allocation = ledger.allocate(
        payment=payment1, receivable=claim1, source="exp-export", reference="alloc-1",
        amount_cents=800, reason="Teilzuordnung", actor=actor,
    )
    ledger.release(
        allocation=allocation, source="exp-export", reference="release-1",
        amount_cents=200, reason="Rücknahme", actor=actor,
    )
    ledger.adjust_receivable(
        receivable=claim2, source="exp-export", reference="adjust-1",
        delta_cents=100, reason="Korrektur", actor=actor,
    )
    refund = ledger.record_refund(
        payment=payment1, source="exp-export", reference="refund-1", amount_cents=400,
        kind="refund", reason="Erstattung", actor=actor, donation_cents=100,
        occurred_on=today, external_reference="Auszahlung 1",
    )
    PaymentMemberCorrection.objects.create(
        payment=payment1, previous_member=member, target_member=other_member,
        reference="member-corr-1", reason="Falsches Mitgliedskonto", actor=actor,
    )
    ManualBookingDecision.objects.create(
        payment=payment2, duplicate_reason="Zweiter Beleg geprüft", candidate_ids=[payment1.pk],
    )
    CaptureReview.objects.create(
        provider="mock", capture_reference="cap-export", order_reference="order-export",
        evidence_digest="b" * 64, amount_cents=2500, currency="EUR", code="unknown_order",
        actor=actor,
    )
    # Fees / association liability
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
    fee_receivable = ledger.issue_receivable(
        member=member, source="annual-fee", reference=f"{year}:{member.pk}", amount_cents=3950,
        description=f"Jahresbeitrag {year}", due_on=date(year, 2, 1), actor=actor,
    )
    AnnualAssessment.objects.create(
        member=member, campaign=campaign, schedule=schedule, type_version=version,
        receivable=fee_receivable, lines=lines, amount_cents=3950,
        due_on=date(year, 2, 1), actor=actor,
    )
    AssociationEvidence.objects.create(
        campaign=campaign, kind="remittance", recipient="Imkerverband Rheinland",
        reference="Abführung-Export", occurred_on=today, amount_cents=1000, actor=actor,
        snapshot={"synthetic": True},
    )
    FeePaymentPolicy.objects.create(
        valid_from=today, recipient="Geheimbank", iban="DE89370400440532013000",
        reason="Synthetische Bankverbindung", actor=actor,
    )
    # Cash book
    opening_day = date(year, 1, 1)
    account_a = CashAccount.objects.create(
        name="Export-Bank", kind="bank", description="Synthetisch", opening_on=opening_day,
        opening_cents=10000, opening_reference="Synthetisch", is_active=True, revision=0,
        submission_id=uuid4(), created_by=actor,
    )
    account_b = CashAccount.objects.create(
        name="Export-Kasse", kind="cash", description="Synthetisch", opening_on=opening_day,
        opening_cents=500, opening_reference="Synthetisch", is_active=True, revision=0,
        submission_id=uuid4(), created_by=actor,
    )
    entries = {}

    def add(key, account, number, spec, amount, **extra):
        entry = CashEntry.objects.create(
            account=account, booking_date=today, amount_cents=amount, direction=spec[0],
            category=spec[1], voucher_number=f"KB-{year}-{number:06d}",
            reference=extra.pop("reference", f"B{number}"),
            purpose=extra.pop("purpose", f"Beleg {number}"),
            submission_id=uuid4(), actor=actor, **extra,
        )
        entries[key] = entry
        return entry

    add("income", account_a, 1, ("in", "income"), 5000,
        purpose="=CMD|' /C calc'!A0", reference="@SUM")
    add("expense", account_a, 2, ("out", "expense"), 3000, purpose="Material")
    income2 = add("income2", account_a, 3, ("in", "income"), 1000, purpose="Kleine Einnahme")
    add("reverse_income2", account_a, 4, ("out", "reversal"), 1000,
        purpose="Storno: Kleine Einnahme", reversal_of=income2, reason="Falsch gebucht")
    add("ledger_payment", account_a, 5, ("in", "ledger_payment"), 1200,
        purpose="Zuordnung Barzahlung", payment=payment2, counterparty="Geheime Gegenpartei")
    wrong = add("wrong_expense", account_a, 6, ("out", "expense"), 500, purpose="Falscher Betrag")
    add("reverse_wrong", account_a, 7, ("in", "reversal"), 500,
        purpose="Storno: Falscher Betrag", reversal_of=wrong, reason="Rechenfehler")
    add("replacement", account_a, 8, ("out", "expense"), 400,
        purpose="Korrigierter Betrag", corrects=wrong, reason="Rechenfehler")
    add("ledger_refund", account_a, 9, ("out", "ledger_refund"), 400,
        purpose="Zuordnung Erstattung", refund=refund)
    transfer = CashTransfer.objects.create(
        from_account=account_a, to_account=account_b, booking_date=today, amount_cents=1000,
        reference="Umb-1", purpose="Kasse aufgefüllt", submission_id=uuid4(), actor=actor,
    )
    add("transfer_out", account_a, 10, ("out", "transfer"), 1000,
        purpose="Kasse aufgefüllt", reference="Umb-1", transfer=transfer)
    add("transfer_in", account_b, 11, ("in", "transfer"), 1000,
        purpose="Kasse aufgefüllt", reference="Umb-1", transfer=transfer)
    CashReconciliation.objects.create(
        account=account_a, as_of_date=today, book_balance_cents=11400,
        actual_balance_cents=11300, difference_cents=-100, note="Kassensturz",
        submission_id=uuid4(), actor=actor,
    )
    CashPeriodEvent.objects.create(
        account=account_a, year=year, kind="close", balance_cents=11400,
        reason="Jahresabschluss", submission_id=uuid4(), actor=actor,
    )
    return {
        "today": today, "year": year, "member": member, "payment1": payment1,
        "payment2": payment2, "refund": refund, "account_a": account_a, "account_b": account_b,
        "entries": entries, "claim1": claim1, "claim2": claim2, "campaign": campaign,
    }


def test_export_permissions_csrf_filters_and_audit(local_cms):
    actor, manager = account("export-manager", MANAGE, EXPORT)
    _, reader = account("export-reader", READ, EXPORT)
    _, finance_only = account("export-finance-only", MANAGE)
    _, export_only = account("export-only", EXPORT)
    _, scoped = account("export-scoped", READ, EXPORT, scope=("payments", "1"))
    scoped_export_user, scoped_export = account("export-scoped-only", READ)
    DirectPermissionGrant.objects.create(
        user=scoped_export_user, permission=EXPORT, scope_resource="payments", scope_id="1",
    )
    _, no_mfa = account("export-no-mfa", MANAGE, EXPORT, verified=False)
    role_user, role_client = account("export-role-user", READ)
    role = Role.objects.create(name="Finance export role")
    RolePermission.objects.create(role=role, permission=EXPORT)
    RoleAssignment.objects.create(user=role_user, role=role)
    url = reverse("payments:finance_export")
    for denied in (Client(), finance_only, export_only, scoped, scoped_export, no_mfa):
        assert denied.get(url).status_code == HTTPStatus.FORBIDDEN
        assert denied.post(url, export_data()).status_code == HTTPStatus.FORBIDDEN
    for allowed in (manager, reader, role_client):
        assert allowed.get(url).status_code == HTTPStatus.OK
    assert not FinanceExportRun.objects.exists()
    strict = Client(enforce_csrf_checks=True)
    strict.cookies = manager.cookies
    assert strict.post(url, export_data()).status_code == HTTPStatus.FORBIDDEN
    assert not FinanceExportRun.objects.exists()
    # Invalid filters are rejected after authorization and never produce an export/audit.
    for bad in (
        {"year": "2026", "from_date": "2026-01-01"},
        {"from_date": "2026-02-01", "to_date": "2026-01-01"},
        {"to_date": "2999-01-01"},
        {"year": str(timezone.localdate().year + 1)},
        {"year": "9999"},
        {"file_format": "exe"},
    ):
        assert manager.post(url, export_data() | bad).status_code == HTTPStatus.BAD_REQUEST
    assert not FinanceExportRun.objects.exists()
    response = manager.post(url, export_data())
    assert response.status_code == HTTPStatus.OK
    assert response["Content-Type"].startswith("text/csv")
    assert "no-store" in response["Cache-Control"]
    assert response["X-Content-Type-Options"] == "nosniff"
    run = FinanceExportRun.objects.get()
    assert run.actor == actor and run.file_format == "csv" and run.row_count > 0
    assert run.filtered is False and run.sections
    DirectPermissionGrant.objects.filter(user=actor, permission=EXPORT).update(revoked_at=timezone.now())
    assert manager.get(url).status_code == HTTPStatus.FORBIDDEN
    assert manager.post(url, export_data()).status_code == HTTPStatus.FORBIDDEN
    assert FinanceExportRun.objects.count() == 1


def test_export_sections_pii_formula_and_unknown_values(local_cms):
    actor, client = account("export-full", MANAGE, EXPORT)
    data = setup_full_export(actor)
    url = reverse("payments:finance_export")
    payload = export_data(year=str(data["year"]))
    response = client.post(url, payload)
    assert response.status_code == HTTPStatus.OK, response.context["form"].errors if response.context else response.content
    assert response["Content-Disposition"].endswith(f'finanzexport-{data["year"]}.csv"')
    header, rows = parse_csv(response.content)
    assert header == list(finance_export.COLUMNS)
    assert finance_export.MAX_COLUMNS == EXPECTED_COLUMNS
    assert len(finance_export.COLUMNS) == EXPECTED_COLUMNS
    assert all(len(row) == len(header) for row in rows)
    sections = {row["Bereich"] for row in rows}
    expected_sections = {
        "Forderung", "Forderungskorrektur", "Zahlung", "Zahlungszuordnung",
        "Zuordnungsrücknahme", "Rückbuchung", "Guthaben", "Spendenbestand", "Korrektur",
        "Dublettenpruefung", "Prueffall", "Kassenkonto", "Kassenbeleg", "Umbuchung",
        "Kassenbestand", "Kassenabschluss", "Kassenabgleich", "Verband", "Summenabgleich",
    }
    assert sections == expected_sections
    raw = response.content.decode("utf-8-sig")
    for secret in ("Testperson", "Biene", "testperson@example.invalid", "Geheimstraße",
                   "Geheimspender", "andere@example.invalid", "Geheimbank",
                   "DE89370400440532013000", "Geheime Gegenpartei", str(data["member"].pk)):
        assert secret not in raw
    for row in rows:
        for column, value in row.items():
            if column not in {"Betrag_Cent", "Brutto_Cent", "Spende_Cent", "Saldo_Cent",
                              "Akteur_ID", "Gebuehr_Cent", "Netto_Cent"}:
                assert not value.startswith(("=", "+", "@")), (column, value)
    formula_row = next(row for row in rows if row["Bereich"] == "Kassenbeleg"
                       and "CMD" in row["Zweck_Beschreibung"])
    assert formula_row["Zweck_Beschreibung"].startswith("'=")
    assert formula_row["Referenz"] == "'@SUM"
    payment_rows = [row for row in rows if row["Bereich"] == "Zahlung"]
    assert len(payment_rows) == PAYMENT_ROW_COUNT
    assert all(row["Gebuehr_Cent"] == "unbekannt" and row["Netto_Cent"] == "unbekannt"
               for row in payment_rows)
    assert all(row["Waehrung"] == "EUR" for row in payment_rows)
    assert {row["Brutto_Cent"] for row in payment_rows} == {"3000", "1200", "300"}
    fee_row = next(row for row in rows if row["Bereich"] == "Summenabgleich" and row["Art"] == "Gebühren")
    assert fee_row["Richtung_Status"] == "unbekannt"
    account_rows = {row["Konto_Empfaenger"]: row for row in rows if row["Bereich"] == "Kassenkonto"}
    assert account_rows["Export-Bank"]["Belegnummer"] == "Synthetisch"
    assert account_rows["Export-Bank"]["Bezug"] == "Synthetisch"
    fee_ref = next(row["Referenz"] for row in rows if row["Bereich"] == "Forderung"
                   and row["Referenz"].startswith("annual-fee:"))
    assert fee_ref == f"annual-fee:{data['year']}:{finance_export.pseudonym_id(data['member'].pk)}"


def test_export_sums_reconcile_with_ledger_cashbook_and_fees(local_cms):
    actor, client = account("export-sums", MANAGE, EXPORT)
    data = setup_full_export(actor)
    url = reverse("payments:finance_export")
    response = client.post(url, export_data(year=str(data["year"])))
    assert response.status_code == HTTPStatus.OK
    _, rows = parse_csv(response.content)
    assert summary_values(rows, "Forderungen gesamt") == "5450"
    assert summary_values(rows, "Forderungskorrekturen") == "100"
    assert summary_values(rows, "Zahlungen brutto") == "4500"
    assert summary_values(rows, "Spenden ursprünglich") == "800"
    assert summary_values(rows, "Rückbuchungen") == "-400"
    assert summary_values(rows, "Rückbuchungs-Spenden") == "-100"
    assert summary_values(rows, "Zuordnungen") == "-800"
    assert summary_values(rows, "Zuordnungsrücknahmen") == "200"
    assert summary_values(rows, "Freies Guthaben (Export)") == "2800"
    assert summary_values(rows, "Verbleibender Spendenanteil (Export)") == "700"
    assert summary_values(rows, "Offene Forderungen (exportierte Forderungen)") == "4950"
    ledger_totals = balances.member_totals(data["member"])
    assert ledger_totals["outstanding"] == 400 + 600 + 3950
    credit_total = sum(
        row.credit_cents for row in balances.payment_rows(Payment.objects.all())
        if row.credit_cents > 0
    )
    assert int(summary_values(rows, "Freies Guthaben (Export)")) == credit_total
    cash_a = cashbook_selectors.period_summary(data["year"], [data["account_a"].pk])[0].summary
    cash_b = cashbook_selectors.period_summary(data["year"], [data["account_b"].pk])[0].summary
    assert cash_a["closing_cents"] == BANK_CLOSING_CENTS
    assert cash_b["closing_cents"] == CASH_CLOSING_CENTS
    assert summary_values(rows, "Kasse Endbestand: Export-Bank") == "11400"
    assert summary_values(rows, "Kasse Endbestand: Export-Kasse") == "1500"
    assert summary_values(rows, "Verband Soll gesamt") == "2750"
    assert summary_values(rows, "Verband Ist gesamt") == "1000"
    assert summary_values(rows, "Verband Offen gesamt") == "1750"
    assert not any(row["Bereich"] == "Verband" and row["Konto_Empfaenger"] == "Imkerverein Brohltal"
                   for row in rows)
    belege = [row for row in rows if row["Bereich"] == "Kassenbeleg"]
    assert len(belege) == BELEG_COUNT
    signed_by_account = {}
    for row in belege:
        signed_by_account[row["Konto_Empfaenger"]] = (
            signed_by_account.get(row["Konto_Empfaenger"], 0) + int(row["Betrag_Cent"])
        )
    assert signed_by_account == {"Export-Bank": 1400, "Export-Kasse": 1000}
    transfer_rows = [row for row in rows if row["Bereich"] == "Umbuchung"]
    assert len(transfer_rows) == 1 and transfer_rows[0]["Richtung_Status"] == "neutral"
    reconciliation_rows = [row for row in rows if row["Bereich"] == "Kassenabgleich"]
    assert len(reconciliation_rows) == 1
    assert reconciliation_rows[0]["Betrag_Cent"] == "-100"
    assert reconciliation_rows[0]["Saldo_Cent"] == "11400"
    assert reconciliation_rows[0]["Brutto_Cent"] == "11300"
    close_rows = [row for row in rows if row["Bereich"] == "Kassenabschluss"]
    assert len(close_rows) == 1 and close_rows[0]["Betrag_Cent"] == "11400"


def test_export_audit_determinism_and_xlsx(local_cms):
    actor, client = account("export-audit", MANAGE, EXPORT)
    data = setup_full_export(actor)
    url = reverse("payments:finance_export")
    payload = export_data(year=str(data["year"]))
    response = client.post(url, payload)
    assert response.status_code == HTTPStatus.OK
    _, rows = parse_csv(response.content)
    run = FinanceExportRun.objects.get()
    assert run.year == data["year"] and run.row_count == len(rows)
    assert run.filtered is True
    assert "Testperson" not in str(run.sections) and "CMD" not in str(run.sections)
    second = client.post(url, payload)
    assert second.status_code == HTTPStatus.OK
    assert second.content == response.content
    assert FinanceExportRun.objects.count() == EXPORT_RUN_COUNT
    with pytest.raises(ValueError):
        run.delete()
    with pytest.raises(ValueError):
        FinanceExportRun.objects.filter(pk=run.pk).update(row_count=1)
    xlsx = client.post(url, payload | {"file_format": "xlsx"})
    assert xlsx.status_code == HTTPStatus.OK
    assert xlsx["Content-Type"] == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    assert xlsx["Content-Disposition"].endswith(f'finanzexport-{data["year"]}.xlsx"')
    with ZipFile(io.BytesIO(xlsx.content)) as archive:
        assert archive.testzip() is None
        workbook = archive.read("xl/workbook.xml").decode()
        sheet = archive.read("xl/worksheets/sheet1.xml").decode()
    assert 'name="Finanzexport"' in workbook
    assert "<f>" not in sheet and 't="inlineStr"' in sheet
    assert "unbekannt" in sheet
    assert client.post(url, payload | {"file_format": "xlsx"}).content == xlsx.content
    for secret in ("Testperson", "testperson@example.invalid", "Geheimstraße", "Geheimspender",
                   "Geheimbank", "DE89370400440532013000", "Geheime Gegenpartei"):
        assert secret not in sheet


def test_export_filters_historical_state_unknown_dates_and_account_filter(local_cms):
    actor, client = account("export-filter", MANAGE, EXPORT)
    data = setup_full_export(actor)
    today = data["today"]
    year = data["year"]
    previous_year = year - 1
    prior_day = date(previous_year, 12, 31)
    prior_account = CashAccount.objects.create(
        name="Altkonto", kind="cash", opening_on=date(previous_year, 1, 1),
        opening_cents=700, is_active=True, revision=0, submission_id=uuid4(), created_by=actor,
    )
    CashEntry.objects.create(
        account=prior_account, booking_date=prior_day, amount_cents=300, direction="in",
        category="income", voucher_number=f"KB-{previous_year}-000001", reference="ALT",
        purpose="Vorjahr", submission_id=uuid4(), actor=actor,
    )
    unknown_payment = ledger.record_manual_payment(
        member=data["member"], source="exp-export", reference="unknown-date", amount_cents=111,
        method="bank", reason="Ohne Datum", actor=actor,
    )
    previous_payment = ledger.record_manual_payment(
        member=data["member"], source="exp-export", reference="previous-date", amount_cents=222,
        method="cash", reason="Vorjahr", actor=actor,
        details=ledger.ReceiptDetails(received_on=prior_day),
    )
    url = reverse("payments:finance_export")
    current = client.post(url, export_data(year=str(year)))
    assert current.status_code == HTTPStatus.OK
    _, current_rows = parse_csv(current.content)
    assert all(row["Datum"] != prior_day.isoformat() for row in current_rows)
    unknown_rows = [row for row in current_rows if row["Bereich"] == "Zahlung"
                    and row["Referenz"] == "exp-export:unknown-date"]
    assert len(unknown_rows) == 1
    assert unknown_rows[0]["Datum"] == "" and unknown_rows[0]["Richtung_Status"] == "Datum unbekannt"
    assert not any(row["Bezug"] == "Zahlung exp-export:previous-date" for row in current_rows)
    # Historical previous year export includes prior entry/payment but carries balances correctly.
    previous = client.post(url, export_data(year=str(previous_year)))
    assert previous.status_code == HTTPStatus.OK
    _, previous_rows = parse_csv(previous.content)
    prior_belege = [row for row in previous_rows if row["Bereich"] == "Kassenbeleg"
                    and row["Konto_Empfaenger"] == "Altkonto"]
    assert len(prior_belege) == 1
    assert summary_values(previous_rows, "Kasse Endbestand: Altkonto") == "1000"
    assert not any(row["Bereich"] in {"Kassenbeleg", "Zahlung"}
                   for row in previous_rows
                   if row.get("Konto_Empfaenger") == "Export-Bank")
    # Current year includes carried opening balance of the prior account, without its entry.
    assert summary_values(current_rows, "Kasse Anfangsbestand: Altkonto") == "1000"
    assert not any(row["Bereich"] == "Kassenbeleg" and row["Konto_Empfaenger"] == "Altkonto"
                   for row in current_rows)
    # Date range and account filter apply to cashbook sections only.
    ranged = client.post(url, export_data(
        from_date=date(year, 1, 1).isoformat(), to_date=today.isoformat(),
    ))
    _, ranged_rows = parse_csv(ranged.content)
    assert any(row["Bereich"] == "Kassenbeleg" for row in ranged_rows)
    filtered = client.post(url, export_data(year=str(year), account=str(data["account_b"].pk)))
    _, filtered_rows = parse_csv(filtered.content)
    assert all(row["Konto_Empfaenger"] in {"Export-Kasse", ""} or row["Bereich"] != "Kassenbeleg"
               for row in filtered_rows)
    assert {row["Konto_Empfaenger"] for row in filtered_rows if row["Bereich"] == "Kassenbeleg"} == {"Export-Kasse"}
    assert any(row["Bereich"] == "Zahlung" for row in filtered_rows)
    assert summary_values(filtered_rows, "Kasse Endbestand: Export-Kasse") == "1500"
    assert not any(row["Art"].startswith("Kasse Endbestand: Export-Bank") for row in filtered_rows)
    assert unknown_payment.pk and previous_payment.pk


def test_export_limits_fail_closed_without_audit(local_cms, monkeypatch):
    actor, client = account("export-limits", MANAGE, EXPORT)
    setup_full_export(actor)
    url = reverse("payments:finance_export")
    monkeypatch.setattr(finance_export, "MAX_ROWS", 5)
    response = client.post(url, export_data())
    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert "maximal" in response.content.decode().lower() or "überschreitet" in response.content.decode().lower()
    assert not FinanceExportRun.objects.exists()
    monkeypatch.setattr(finance_export, "MAX_ROWS", 2000)
    monkeypatch.setattr(finance_export, "MAX_CSV_BYTES", 20)
    response = client.post(url, export_data())
    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert not FinanceExportRun.objects.exists()
    monkeypatch.setattr(finance_export, "MAX_CSV_BYTES", 2 * 1024 * 1024)
    monkeypatch.setattr(finance_export, "MAX_XLSX_BYTES", 20)
    response = client.post(url, export_data(file_format="xlsx"))
    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert FinanceExportRun.objects.count() == 0
    monkeypatch.setattr(finance_export, "MAX_XLSX_BYTES", 4 * 1024 * 1024)
    response = client.post(url, export_data(file_format="xlsx"))
    assert response.status_code == HTTPStatus.OK
    assert FinanceExportRun.objects.count() == 1


def test_role_based_export_post_is_allowed_and_revoked(local_cms):
    user, client = account("export-role-post", READ)
    role = Role.objects.create(name="Export role post")
    RolePermission.objects.create(role=role, permission=EXPORT)
    assignment = RoleAssignment.objects.create(user=user, role=role)
    url = reverse("payments:finance_export")
    response = client.post(url, export_data())
    assert response.status_code == HTTPStatus.OK
    run = FinanceExportRun.objects.get(actor=user)
    assert run.file_format == "csv"
    RoleAssignment.objects.filter(pk=assignment.pk).update(revoked_at=timezone.now())
    assert client.post(url, export_data()).status_code == HTTPStatus.FORBIDDEN
    assert FinanceExportRun.objects.count() == 1


def test_export_get_form_preserves_filters_and_is_read_only(local_cms):
    actor, client = account("export-get-form", MANAGE, EXPORT)
    url = reverse("payments:finance_export")
    year = timezone.localdate().year
    response = client.get(url, {"year": str(year)})
    assert response.status_code == HTTPStatus.OK
    assert str(response.context["form"]["year"].value()) == str(year)
    assert not FinanceExportRun.objects.exists()
    alias = client.get(url, {"jahr": str(year)})
    assert alias.status_code == HTTPStatus.OK
    assert str(alias.context["form"]["year"].value()) == str(year)
    html = response.content.decode()
    assert 'name="year"' in html and 'name="file_format"' in html
    assert not CashAccount.objects.exists()


def test_export_open_ended_date_ranges_include_later_opening_accounts(local_cms):
    actor, client = account("export-open-range", MANAGE, EXPORT)
    today = timezone.localdate()
    from_day = today - timedelta(days=10)
    late_day = today - timedelta(days=2)
    opening_early = today - timedelta(days=40)
    CashAccount.objects.create(
        name="Fruehkonto", kind="bank", opening_on=opening_early,
        opening_cents=1000, submission_id=uuid4(), created_by=actor,
    )
    CashAccount.objects.create(
        name="Spaetkonto", kind="cash", opening_on=late_day,
        opening_cents=777, submission_id=uuid4(), created_by=actor,
    )
    url = reverse("payments:finance_export")
    only_from = client.post(url, export_data(from_date=from_day.isoformat()))
    assert only_from.status_code == HTTPStatus.OK
    _, from_rows = parse_csv(only_from.content)
    assert summary_values(from_rows, "Kasse Eröffnungsbestand: Spaetkonto") == "777"
    assert summary_values(from_rows, "Kasse Endbestand: Spaetkonto") == "777"
    late_rows = [row for row in from_rows if row["Bereich"] == "Kassenbestand"
                 and row["Konto_Empfaenger"] == "Spaetkonto"]
    assert any(row["Art"] == "Endbestand" and row["Datum"] == ""
               and row["Bezug"] == "Offenes Ende" for row in late_rows)
    only_to_early = client.post(url, export_data(to_date=from_day.isoformat()))
    assert only_to_early.status_code == HTTPStatus.OK
    _, early_rows = parse_csv(only_to_early.content)
    assert not any(row["Konto_Empfaenger"] == "Spaetkonto"
                   for row in early_rows if row["Bereich"].startswith("Kassen"))
    only_to_today = client.post(url, export_data(to_date=today.isoformat()))
    assert only_to_today.status_code == HTTPStatus.OK
    _, today_rows = parse_csv(only_to_today.content)
    assert summary_values(from_rows, "Kasse Eröffnungsbestände gesamt") == "777"
    assert summary_values(today_rows, "Kasse Anfangsbestand: Spaetkonto") == "777"
    assert summary_values(today_rows, "Kasse Endbestand: Spaetkonto") == "777"


@pytest.mark.django_db(transaction=True)
def test_export_post_is_transactional_and_uses_consistent_snapshot(local_cms, monkeypatch):
    actor, client = account("export-snapshot", MANAGE, EXPORT)
    today = timezone.localdate()
    member = Member.objects.create(member_number="EXP-RACE", given_names="Race", family_name="Snapshot")
    writer = get_user_model().objects.create_user("export-writer@example.invalid")
    original_allocation_rows = finance_export._add_allocation_rows

    def insert_between_sections(add, bounds):
        def insert():
            close_old_connections()
            try:
                local_member = Member.objects.get(pk=member.pk)
                local_actor = type(writer).objects.get(pk=writer.pk)
                ledger.record_manual_payment(
                    member=local_member, source="exp-race", reference="race-payment",
                    amount_cents=RACE_PAYMENT_CENTS, method="bank", reason="RACE-MARKER",
                    actor=local_actor, details=ledger.ReceiptDetails(received_on=today),
                )
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(insert).result(timeout=30)
        original_allocation_rows(add, bounds)

    monkeypatch.setattr(finance_export, "_add_allocation_rows", insert_between_sections)
    response = client.post(reverse("payments:finance_export"), export_data())
    assert response.status_code == HTTPStatus.OK
    _, rows = parse_csv(response.content)
    assert not any("RACE-MARKER" in row["Zweck_Beschreibung"]
                   or "exp-race:race-payment" in row["Referenz"] for row in rows)
    assert FinanceExportRun.objects.count() == 1


def test_export_queries_do_not_grow_per_row(local_cms):
    actor, client = account("export-query", MANAGE, EXPORT)
    today = timezone.localdate()
    account_obj = CashAccount.objects.create(
        name="Export-Query-Bank", kind="bank", opening_on=today - timedelta(days=30),
        opening_cents=100000, submission_id=uuid4(), created_by=actor,
    )
    url = reverse("payments:finance_export")

    def post_export():
        with CaptureQueriesContext(connection) as captured:
            response = client.post(url, export_data(year=str(today.year)))
        assert response.status_code == HTTPStatus.OK
        return len(captured)

    baseline = post_export()
    for index in range(15):
        CashEntry.objects.create(
            account=account_obj, booking_date=today, amount_cents=10, direction="in",
            category="income", voucher_number=f"KB-{today.year}-{index + 1:06d}",
            purpose="Query", submission_id=uuid4(), actor=actor,
        )
    grown = post_export()
    assert grown <= baseline + 2
    assert grown <= QUERY_BUDGET


@pytest.mark.django_db(transaction=True)
def test_export_revocation_between_checks_blocks_export_and_audit(local_cms, monkeypatch):
    actor, client = account("export-revoke-between", MANAGE, EXPORT)
    original_allows = cashbook_access.policy.allows_request

    def revoke_then_check(request, permission, *, context=None):
        def revoke():
            close_old_connections()
            try:
                DirectPermissionGrant.objects.filter(
                    user_id=actor.pk, permission=EXPORT,
                ).update(revoked_at=timezone.now())
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(revoke).result(timeout=30)
        return original_allows(request, permission, context=context)

    monkeypatch.setattr(cashbook_access.policy, "allows_request", revoke_then_check)
    response = client.post(reverse("payments:finance_export"), export_data())
    assert response.status_code == HTTPStatus.FORBIDDEN
    assert not FinanceExportRun.objects.exists()


def test_export_historical_cutoff_for_receivables_credit_and_fees(local_cms):
    actor, client = account("export-asof", MANAGE, EXPORT)
    today = timezone.localdate()
    cutoff = today - timedelta(days=1)
    member = Member.objects.create(member_number="EXP-ASOF", given_names="Hist", family_name="Test")
    claim = ledger.issue_receivable(
        member=member, source="export-asof", reference="claim", amount_cents=1000,
        description="Historische Forderung", due_on=cutoff, actor=actor,
    )
    claim2 = ledger.issue_receivable(
        member=member, source="export-asof", reference="claim-2", amount_cents=1000,
        description="Historische Forderung 2", due_on=cutoff, actor=actor,
    )
    payment_later = ledger.record_manual_payment(
        member=member, source="export-asof", reference="payment-later", amount_cents=1000,
        method="bank", reason="Spätere Zahlung", actor=actor,
        details=ledger.ReceiptDetails(received_on=today),
    )
    ledger.allocate(payment=payment_later, receivable=claim, source="export-asof",
                    reference="alloc-later", amount_cents=1000, reason="Später", actor=actor)
    payment_hist = ledger.record_manual_payment(
        member=member, source="export-asof", reference="payment-hist", amount_cents=1000,
        method="bank", reason="Historische Zahlung", actor=actor,
        details=ledger.ReceiptDetails(received_on=cutoff),
    )
    ledger.allocate(payment=payment_hist, receivable=claim2, source="export-asof",
                    reference="alloc-hist-later", amount_cents=1000, reason="Später", actor=actor)
    cutoff_at = timezone.make_aware(datetime.combine(cutoff, time(12, 0)))
    Receivable.objects.filter(pk__in=[claim.pk, claim2.pk]).update(created_at=cutoff_at)
    response = client.post(reverse("payments:finance_export"), export_data(
        to_date=cutoff.isoformat(),
    ))
    assert response.status_code == HTTPStatus.OK
    _, rows = parse_csv(response.content)
    receivable_rows = {row["Referenz"]: row for row in rows if row["Bereich"] == "Forderung"}
    assert receivable_rows["export-asof:claim"]["Saldo_Cent"] == "1000"
    assert receivable_rows["export-asof:claim"]["Richtung_Status"] == "offen"
    assert receivable_rows["export-asof:claim-2"]["Saldo_Cent"] == "1000"
    assert summary_values(rows, "Offene Forderungen (exportierte Forderungen)") == "2000"
    credit_rows = [row for row in rows if row["Bereich"] == "Guthaben"]
    assert any(row["Referenz"] == "export-asof:payment-hist" and row["Betrag_Cent"] == "1000"
               for row in credit_rows)
    assert not any(row["Referenz"] == "export-asof:payment-later" for row in credit_rows)
    # Separate association evidence cutoff and non-netting per recipient.
    data = setup_full_export(actor)
    year = data["year"]
    campaign = data["campaign"]
    schedule = FeeSchedule.objects.get(year=year)
    version = MembershipTypeVersion.objects.filter(
        membership_type__key="ORDINARY",
    ).order_by("-pk").first()
    ivr = FeeItem.objects.get(key="IVR")
    member2 = Member.objects.create(member_number="EXP-NORD", given_names="Nord", family_name="Test")
    receivable2 = ledger.issue_receivable(
        member=member2, source="annual-fee", reference=f"{year}:{member2.pk}",
        amount_cents=NORD_FEE_CENTS, description="Nordbeitrag", due_on=date(year, 2, 1), actor=actor,
    )
    AnnualAssessment.objects.create(
        member=member2, campaign=campaign, schedule=schedule, type_version=version,
        receivable=receivable2, amount_cents=NORD_FEE_CENTS, due_on=date(year, 2, 1), actor=actor,
        lines=[{
            "item": None, "label": ivr.name, "recipient": "Imkerverband Nord",
            "basis": "annual", "annual_cents": NORD_FEE_CENTS, "per_colony_cents": None,
            "colony_count": 0, "amount_cents": NORD_FEE_CENTS, "required": True,
        }],
    )
    AssociationEvidence.objects.create(
        campaign=campaign, kind="remittance", recipient="Imkerverband Rheinland",
        reference="Overpay-Export", occurred_on=today, amount_cents=OVERPAY_EXPORT_CENTS,
        actor=actor, snapshot={"synthetic": True},
    )
    AssociationEvidence.objects.create(
        campaign=campaign, kind="remittance", recipient="Imkerverband Rheinland",
        reference="Future-Export", occurred_on=today + timedelta(days=1),
        amount_cents=FUTURE_EXPORT_EVIDENCE_CENTS, actor=actor, snapshot={"synthetic": True},
    )
    response = client.post(reverse("payments:finance_export"), export_data(
        to_date=today.isoformat(),
    ))
    assert response.status_code == HTTPStatus.OK
    _, rows = parse_csv(response.content)
    verband = {row["Konto_Empfaenger"]: row for row in rows if row["Bereich"] == "Verband"}
    assert verband["Imkerverband Rheinland"]["Betrag_Cent"] == str(OVERPAY_EXPORT_CENTS + 1000)
    assert verband["Imkerverband Rheinland"]["Richtung_Status"] == "Überzahlung"
    assert verband["Imkerverband Nord"]["Betrag_Cent"] == "0"
    assert verband["Imkerverband Nord"]["Saldo_Cent"] == str(NORD_FEE_CENTS)
    assert summary_values(rows, "Verband Offen gesamt") == str(EXPECTED_OPEN_VERBAND_CENTS)
    assert summary_values(rows, "Verband Überzahlung gesamt") == str(EXPECTED_OVERPAID_VERBAND_CENTS)
    assert summary_values(rows, "Verband Ist gesamt") == str(OVERPAY_EXPORT_CENTS + 1000)


def test_export_account_overflow_fails_closed(local_cms):
    actor, client = account("export-account-overflow", MANAGE, EXPORT)
    today = timezone.localdate()
    CashAccount.objects.bulk_create([
        CashAccount(
            name=f"Export-Überlauf {index:03d}", kind="cash",
            opening_on=today - timedelta(days=5), opening_cents=100,
            opening_reference="Synthetisch", submission_id=uuid4(), created_by=actor,
        )
        for index in range(finance_export.MAX_ACCOUNTS + 1)
    ])
    url = reverse("payments:finance_export")
    page = client.get(url)
    assert page.status_code == HTTPStatus.OK
    assert page.context["account_overflow"] is True
    assert "Mehr als 100 Kassenkonten" in page.content.decode()
    response = client.post(url, export_data(year=str(today.year)))
    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert not FinanceExportRun.objects.exists()


def test_export_transfer_and_reversal_uuids_are_cross_referenced(local_cms):
    actor, client = account("export-transfer-link", MANAGE, EXPORT)
    today = timezone.localdate()
    source = CashAccount.objects.create(
        name="Link-Quelle", kind="bank", opening_on=today - timedelta(days=10),
        opening_cents=10000, opening_reference="Synthetisch", submission_id=uuid4(), created_by=actor,
    )
    target = CashAccount.objects.create(
        name="Link-Ziel", kind="cash", opening_on=today - timedelta(days=10),
        opening_cents=0, opening_reference="Synthetisch", submission_id=uuid4(), created_by=actor,
    )
    with transaction.atomic():
        transfer = CashTransfer.objects.create(
            from_account=source, to_account=target, booking_date=today, amount_cents=1000,
            reference="Umb-1", purpose="Transfer", submission_id=uuid4(), actor=actor,
        )
        CashEntry.objects.create(
            account=source, booking_date=today, amount_cents=1000, direction="out",
            category="transfer", voucher_number=f"KB-{today.year}-000001",
            reference="Umb-1", purpose="Transfer", transfer=transfer, submission_id=uuid4(), actor=actor,
        )
        CashEntry.objects.create(
            account=target, booking_date=today, amount_cents=1000, direction="in",
            category="transfer", voucher_number=f"KB-{today.year}-000002",
            reference="Umb-1", purpose="Transfer", transfer=transfer, submission_id=uuid4(), actor=actor,
        )
        reversal = CashTransfer.objects.create(
            from_account=target, to_account=source, booking_date=today, amount_cents=1000,
            reference="Umb-1", purpose="Storno: Transfer", reason="Falsch",
            reversal_of=transfer, submission_id=uuid4(), actor=actor,
        )
        CashEntry.objects.create(
            account=target, booking_date=today, amount_cents=1000, direction="out",
            category="transfer", voucher_number=f"KB-{today.year}-000003",
            reference="Umb-1", purpose="Storno: Transfer", transfer=reversal,
            submission_id=uuid4(), actor=actor,
        )
        CashEntry.objects.create(
            account=source, booking_date=today, amount_cents=1000, direction="in",
            category="transfer", voucher_number=f"KB-{today.year}-000004",
            reference="Umb-1", purpose="Storno: Transfer", transfer=reversal,
            submission_id=uuid4(), actor=actor,
        )
    response = client.post(reverse("payments:finance_export"), export_data(year=str(today.year)))
    assert response.status_code == HTTPStatus.OK
    _header, rows = parse_csv(response.content)
    transfer_key = finance_export.pseudonym_id(transfer.pk)
    reversal_key = finance_export.pseudonym_id(reversal.pk)
    original_rows = [row for row in rows if row["Bereich"] == "Umbuchung"
                     and row["Bezug"] == f"Umbuchung {transfer_key}"]
    reversal_rows = [row for row in rows if row["Bereich"] == "Umbuchung"
                     and row["Bezug"] == f"Umbuchung {reversal_key}; Storno von {transfer_key}"]
    assert original_rows and reversal_rows
    entry_rows = [row for row in rows if row["Bereich"] == "Kassenbeleg"
                  and transfer_key in row["Bezug"]]
    assert len(entry_rows) == TRANSFER_ENTRY_COUNT
    raw = response.content.decode("utf-8-sig")
    assert str(transfer.pk) not in raw and str(reversal.pk) not in raw


def test_export_association_recipient_overflow_fails_closed(local_cms, monkeypatch):
    actor, client = account("export-fee-overflow", MANAGE, EXPORT)
    today = timezone.localdate()
    year = today.year
    ColonyReportingYear.objects.create(
        year=year, reference_date=date(year, 1, 1), opens_on=date(year - 1, 12, 1),
        closes_on=date(year, 1, 15), recorded_by=actor,
    )
    from fees import association_views

    def many_recipients(campaign, *, details=False, as_of=None):
        return [{
            "effective_lines": [{
                "item": None, "recipient": f"Empfänger {index:03d}",
                "amount_cents": 100, "label": "Position",
            }],
        } for index in range(finance_export.MAX_FEE_RECIPIENTS + 1)]

    monkeypatch.setattr(association_views, "snapshot_rows", many_recipients)
    response = client.post(reverse("payments:finance_export"), export_data(year=str(year)))
    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert "Mehr als 100" in response.content.decode()
    assert not FinanceExportRun.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_export_revocation_of_base_right_between_checks_blocks(local_cms, monkeypatch):
    actor, client = account("export-revoke-base", READ, EXPORT)
    original_allows = cashbook_access.policy.allows_request

    def revoke_then_check(request, permission, *, context=None):
        def revoke():
            close_old_connections()
            try:
                DirectPermissionGrant.objects.filter(
                    user_id=actor.pk, permission=READ,
                ).update(revoked_at=timezone.now())
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(revoke).result(timeout=30)
        return original_allows(request, permission, context=context)

    monkeypatch.setattr(cashbook_access.policy, "allows_request", revoke_then_check)
    response = client.post(reverse("payments:finance_export"), export_data())
    assert response.status_code == HTTPStatus.FORBIDDEN
    assert not FinanceExportRun.objects.exists()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("base_code", "revoked_code"),
    [
        (MANAGE, EXPORT),
        (READ, READ),
    ],
    ids=("revoke-export-right", "revoke-base-right"),
)
def test_export_revocation_after_authorization_commit_keeps_running_export(
    local_cms, monkeypatch, base_code, revoked_code,
):
    """Document the deliberate Option A boundary after the authorization commit.

    ``require_export_actor`` commits its own RoleControl-serialized
    authorization transaction before ``build_export`` opens the REPEATABLE READ
    snapshot. A revocation committed in that window therefore must not abort
    the already authorized export (CSV plus exactly one audit row), but it must
    block every follow-up request without creating another audit row.
    """
    actor, client = account(
        f"export-revoke-after-auth-{revoked_code.value}", base_code, EXPORT,
    )
    original_build = finance_export.build_export
    revoked = []

    def revoke_then_build(actor_user, data):
        assert not connection.in_atomic_block
        assert actor_user.pk == actor.pk

        def revoke():
            close_old_connections()
            try:
                updated = DirectPermissionGrant.objects.filter(
                    user_id=actor.pk, permission=revoked_code,
                ).update(revoked_at=timezone.now())
                assert updated == 1
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(revoke).result(timeout=30)
        revoked.append(revoked_code)
        return original_build(actor_user, data)

    monkeypatch.setattr(finance_export, "build_export", revoke_then_build)
    url = reverse("payments:finance_export")
    response = client.post(url, export_data())
    assert revoked == [revoked_code]
    assert response.status_code == HTTPStatus.OK
    assert response["Content-Type"].startswith("text/csv")
    assert response["Content-Disposition"].endswith('.csv"')
    header, rows = parse_csv(response.content)
    assert header == list(finance_export.COLUMNS)
    run = FinanceExportRun.objects.get()
    assert run.actor == actor and run.file_format == "csv"
    assert run.row_count == len(rows)
    assert FinanceExportRun.objects.count() == 1
    follow_up = client.post(url, export_data())
    assert follow_up.status_code == HTTPStatus.FORBIDDEN
    assert FinanceExportRun.objects.count() == 1


def test_export_cutoff_filters_receivable_creation_period_events_and_refund_release(local_cms):
    actor, client = account("export-stichtag-consistent", MANAGE, EXPORT)
    today = timezone.localdate()
    cutoff = today - timedelta(days=2)
    cutoff_at = timezone.make_aware(datetime.combine(cutoff, time(12, 0)))
    member = Member.objects.create(member_number="EXP-CUT", given_names="Cut", family_name="Off")
    ledger.issue_receivable(
        member=member, source="export-cut", reference="late-created", amount_cents=500,
        description="Später angelegt", due_on=cutoff, actor=actor,
    )
    account_obj = CashAccount.objects.create(
        name="Cutoff-Bank", kind="bank", opening_on=cutoff - timedelta(days=10),
        opening_cents=10000, opening_reference="Cutoff", submission_id=uuid4(), created_by=actor,
    )
    CashPeriodEvent.objects.create(
        account=account_obj, year=cutoff.year, kind="close", balance_cents=10000,
        reason="Später Abschluss", submission_id=uuid4(), actor=actor,
    )
    payment = ledger.record_manual_payment(
        member=member, source="export-cut", reference="payment", amount_cents=2000,
        method="bank", reason="Zahlung", actor=actor,
        details=ledger.ReceiptDetails(received_on=cutoff),
    )
    claim1 = ledger.issue_receivable(
        member=member, source="export-cut", reference="claim-1", amount_cents=1000,
        description="Forderung 1", due_on=cutoff, actor=actor,
    )
    claim2 = ledger.issue_receivable(
        member=member, source="export-cut", reference="claim-2", amount_cents=1000,
        description="Forderung 2", due_on=cutoff, actor=actor,
    )
    alloc1 = ledger.allocate(payment=payment, receivable=claim1, source="export-cut",
                             reference="alloc-1", amount_cents=1000, reason="Alt", actor=actor)
    alloc2 = ledger.allocate(payment=payment, receivable=claim2, source="export-cut",
                             reference="alloc-2", amount_cents=1000, reason="Alt", actor=actor)
    Receivable.objects.filter(pk__in=[claim1.pk, claim2.pk]).update(created_at=cutoff_at)
    Allocation.objects.filter(pk__in=[alloc1.pk, alloc2.pk]).update(created_at=cutoff_at)
    ledger.record_refund(
        payment=payment, source="export-cut", reference="refund", amount_cents=1000,
        kind="refund", reason="Rückdatierte Erstattung", actor=actor, releases={alloc1.pk: 1000},
        occurred_on=cutoff,
    )
    response = client.post(reverse("payments:finance_export"), export_data(
        to_date=cutoff.isoformat(),
    ))
    assert response.status_code == HTTPStatus.OK
    _header, rows = parse_csv(response.content)
    receivables = {row["Referenz"]: row for row in rows if row["Bereich"] == "Forderung"}
    assert "export-cut:late-created" not in receivables
    assert receivables["export-cut:claim-1"]["Saldo_Cent"] == "1000"
    assert receivables["export-cut:claim-1"]["Richtung_Status"] == "offen"
    assert receivables["export-cut:claim-2"]["Saldo_Cent"] == "0"
    assert not any(row["Bereich"] == "Guthaben" for row in rows)
    assert any(row["Bereich"] == "Rückbuchung" for row in rows)
    assert any(row["Bereich"] == "Zuordnungsrücknahme" for row in rows)
    assert not any(row["Bereich"] == "Kassenabschluss" for row in rows)


def test_export_ledger_references_use_unique_stable_pseudonyms(local_cms):
    actor, client = account("export-pseudonym", MANAGE, EXPORT)
    today = timezone.localdate()
    member = Member.objects.create(member_number="EXP-PSEUDO", given_names="Pseudo", family_name="Test")
    raw_ids = [str(uuid4()), str(uuid4())]
    allocation_id, release_id, refund_id = str(uuid4()), str(uuid4()), str(uuid4())
    payments = [
        ledger.record_manual_payment(
            member=member, source="manual-portal", reference=raw_id, amount_cents=1000,
            method="bank", reason="Pseudonym", actor=actor,
            details=ledger.ReceiptDetails(received_on=today),
        ) for raw_id in raw_ids
    ]
    claim = ledger.issue_receivable(
        member=member, source="annual-fee", reference=f"{today.year}:{member.pk}",
        amount_cents=1000, description="Pseudonym", due_on=today, actor=actor,
    )
    allocation = ledger.allocate(
        payment=payments[0], receivable=claim, source="manual-portal",
        reference=allocation_id, amount_cents=400, reason="Pseudonym", actor=actor,
    )
    ledger.release(
        allocation=allocation, source="manual-portal", reference=release_id,
        amount_cents=100, reason="Pseudonym", actor=actor,
    )
    refund = ledger.record_refund(
        payment=payments[0], source="manual-portal", reference=refund_id,
        amount_cents=200, kind="refund", reason="Pseudonym", actor=actor, occurred_on=today,
    )
    account_obj = CashAccount.objects.create(
        name="Pseudonym-Bank", kind="bank", opening_on=today - timedelta(days=5),
        opening_cents=0, opening_reference="Pseudo", submission_id=uuid4(), created_by=actor,
    )
    CashEntry.objects.create(
        account=account_obj, booking_date=today, amount_cents=1000, direction="in",
        category="ledger_payment", voucher_number=f"KB-{today.year}-000001",
        purpose="Pseudonym", submission_id=uuid4(), actor=actor, payment=payments[0],
    )
    response = client.post(reverse("payments:finance_export"), export_data(year=str(today.year)))
    assert response.status_code == HTTPStatus.OK
    raw = response.content.decode("utf-8-sig")
    for secret in (*raw_ids, allocation_id, release_id, refund_id, str(member.pk)):
        assert secret not in raw
    assert "[UUID-redigiert]" not in raw
    _header, rows = parse_csv(response.content)
    refs = [f"manual-portal:{finance_export.pseudonym_id(raw_id)}" for raw_id in raw_ids]
    assert len(set(refs)) == PSEUDONYM_COUNT
    payment_refs = {row["Referenz"] for row in rows if row["Bereich"] == "Zahlung"}
    assert set(refs) <= payment_refs
    credit_refs = {row["Referenz"] for row in rows if row["Bereich"] == "Guthaben"}
    assert set(refs) <= credit_refs
    beleg = next(row for row in rows if row["Bereich"] == "Kassenbeleg")
    assert beleg["Bezug"] == f"Zahlung {refs[0]}"
    allocation_ref = f"manual-portal:{finance_export.pseudonym_id(allocation_id)}"
    fee_ref = f"annual-fee:{today.year}:{finance_export.pseudonym_id(member.pk)}"
    allocation_row = next(row for row in rows if row["Bereich"] == "Zahlungszuordnung")
    assert allocation_row["Referenz"] == allocation_ref
    assert allocation_row["Bezug"] == f"{refs[0]} -> {fee_ref}"
    release_row = next(row for row in rows if row["Bereich"] == "Zuordnungsrücknahme")
    assert release_row["Referenz"] == f"manual-portal:{finance_export.pseudonym_id(release_id)}"
    assert allocation_ref in release_row["Bezug"] and refs[0] in release_row["Bezug"]
    assert fee_ref in release_row["Bezug"]
    refund_row = next(row for row in rows if row["Bereich"] == "Rückbuchung")
    assert refund_row["Referenz"] == f"manual-portal:{finance_export.pseudonym_id(refund_id)}"
    assert refund_row["Bezug"] == refs[0]
    assert finance_export.pseudonym_id(raw_ids[0]) in raw
    assert finance_export.pseudonym_id(member.pk) in raw
    assert refund.pk and allocation.pk


def test_export_association_recipient_case_variants_grouped(local_cms):
    actor, client = account("export-fee-case", MANAGE, EXPORT)
    today = timezone.localdate()
    year = today.year
    campaign = ColonyReportingYear.objects.create(
        year=year, reference_date=date(year, 1, 1), opens_on=date(year - 1, 12, 1),
        closes_on=date(year, 1, 15), recorded_by=actor,
    )
    schedule = FeeSchedule.objects.create(
        year=year, version=1, matrix_mode=True, reporting_date=date(year, 1, 1),
        due_date=date(year, 2, 1), late_report_deadline=date(year, 3, 1),
        approved_at=timezone.now(), approved_by=actor, decision="Synthetisch",
    )
    kind = MembershipType.objects.get(key="ORDINARY")
    version = MembershipTypeVersion.objects.create(
        membership_type=kind, valid_from=date(year, 1, 1), local_fee_exempt=False,
        approved_at=timezone.now(), approved_by=actor,
    )
    member = Member.objects.create(member_number="EXP-CASE", given_names="Case", family_name="Test")
    ivr = FeeItem.objects.get(key="IVR")
    claim = ledger.issue_receivable(
        member=member, source="annual-fee", reference=f"{year}:{member.pk}", amount_cents=2750,
        description="Jahresbeitrag", due_on=date(year, 2, 1), actor=actor,
    )
    AnnualAssessment.objects.create(
        member=member, campaign=campaign, schedule=schedule, type_version=version,
        receivable=claim, amount_cents=2750, due_on=date(year, 2, 1), actor=actor,
        lines=[{
            "item": ivr.pk, "label": ivr.name, "recipient": "Imkerverband Rheinland",
            "basis": "annual", "annual_cents": 2750, "per_colony_cents": None,
            "colony_count": 0, "amount_cents": 2750, "required": True,
        }],
    )
    AssociationEvidence.objects.create(
        campaign=campaign, kind="remittance", recipient="  IMKERVERBAND RHEINLAND  ",
        reference="Case-1", occurred_on=today, amount_cents=2750, actor=actor,
        snapshot={"synthetic": True},
    )
    response = client.post(reverse("payments:finance_export"), export_data(year=str(year)))
    assert response.status_code == HTTPStatus.OK
    _header, rows = parse_csv(response.content)
    verband = [row for row in rows if row["Bereich"] == "Verband"]
    assert len(verband) == 1
    assert verband[0]["Konto_Empfaenger"] == "Imkerverband Rheinland"
    assert verband[0]["Brutto_Cent"] == "2750"
    assert verband[0]["Betrag_Cent"] == "2750"
    assert verband[0]["Saldo_Cent"] == "0"
    assert summary_values(rows, "Verband Offen gesamt") == "0"
    assert summary_values(rows, "Verband Überzahlung gesamt") == "0"


def test_export_remittance_variant_overflow_fails_closed(local_cms):
    actor, client = account("export-remittance-overflow", MANAGE, EXPORT)
    today = timezone.localdate()
    campaign = ColonyReportingYear.objects.create(
        year=today.year, reference_date=date(today.year, 1, 1),
        opens_on=date(today.year - 1, 12, 1), closes_on=date(today.year, 1, 15),
        recorded_by=actor,
    )
    AssociationEvidence.objects.bulk_create([
        AssociationEvidence(
            campaign=campaign, kind="remittance",
            recipient=f"Empfänger Variante {index:04d}", reference=f"Overflow-{index}",
            occurred_on=today, amount_cents=1, actor=actor, snapshot={"synthetic": True},
        )
        for index in range(REMITTANCE_VARIANTS + 1)
    ])
    response = client.post(reverse("payments:finance_export"), export_data(year=str(today.year)))
    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert "Mehr als 400" in response.content.decode()
    assert not FinanceExportRun.objects.exists()


def test_export_cutoff_refund_release_before_allocation_is_rejected_and_pairwise_consistent(local_cms):
    actor, client = account("export-cutoff-order", MANAGE, EXPORT)
    today = timezone.localdate()
    cutoff = today - timedelta(days=2)
    cutoff_at = timezone.make_aware(datetime.combine(cutoff, time(12, 0)))
    received = today - timedelta(days=5)
    member = Member.objects.create(member_number="EXP-ORDER", given_names="Cut", family_name="Order")
    claim_obj = ledger.issue_receivable(
        member=member, source="export-cut-order", reference="claim", amount_cents=1000,
        description="Forderung", due_on=received, actor=actor,
    )
    Receivable.objects.filter(pk=claim_obj.pk).update(created_at=cutoff_at)
    payment = ledger.record_manual_payment(
        member=member, source="export-cut-order", reference="payment", amount_cents=1000,
        method="bank", reason="Zahlung", actor=actor,
        details=ledger.ReceiptDetails(received_on=received),
    )
    allocation = ledger.allocate(
        payment=payment, receivable=claim_obj, source="export-cut-order",
        reference="allocation", amount_cents=1000, reason="Zuordnung", actor=actor,
    )
    with pytest.raises(ValidationError, match="Zuordnung"):
        ledger.record_refund(
            payment=payment, source="export-cut-order", reference="rejected",
            amount_cents=1000, kind="refund", reason="Vor Zuordnung", actor=actor,
            releases={allocation.pk: 1000}, occurred_on=cutoff,
        )
    assert not Refund.objects.filter(reference="rejected").exists()
    refund = ledger.record_refund(
        payment=payment, source="export-cut-order", reference="legacy",
        amount_cents=1000, kind="refund", reason="Rückdatierter Altbestand", actor=actor,
        releases={allocation.pk: 1000}, occurred_on=today,
    )
    Refund.objects.filter(pk=refund.pk).update(occurred_on=cutoff)
    response = client.post(reverse("payments:finance_export"), export_data(
        to_date=cutoff.isoformat(),
    ))
    assert response.status_code == HTTPStatus.OK
    _header, rows = parse_csv(response.content)
    receivables = {row["Referenz"]: row for row in rows if row["Bereich"] == "Forderung"}
    assert receivables["export-cut-order:claim"]["Saldo_Cent"] == "1000"
    assert receivables["export-cut-order:claim"]["Richtung_Status"] == "offen"
    assert not any(row["Bereich"] in {"Guthaben", "Zahlungszuordnung", "Zuordnungsrücknahme"}
                   for row in rows)
    assert any(row["Bereich"] == "Rückbuchung" for row in rows)
    assert summary_values(rows, "Offene Forderungen (exportierte Forderungen)") == "1000"
    full = client.post(reverse("payments:finance_export"), export_data(
        to_date=today.isoformat(),
    ))
    assert full.status_code == HTTPStatus.OK
    _header, full_rows = parse_csv(full.content)
    receivable = next(row for row in full_rows if row["Bereich"] == "Forderung")
    assert receivable["Saldo_Cent"] == "1000" and receivable["Richtung_Status"] == "offen"
    assert not any(row["Bereich"] == "Guthaben" for row in full_rows)
    assert any(row["Bereich"] == "Zahlungszuordnung" for row in full_rows)
    release_row = next(row for row in full_rows if row["Bereich"] == "Zuordnungsrücknahme")
    assert release_row["Datum"] == cutoff.isoformat()


def test_export_pseudonymizes_compact_uuids_and_links_duplicate_candidates(local_cms):
    actor, client = account("export-compact-pseudonym", MANAGE, EXPORT)
    today = timezone.localdate()
    member = Member.objects.create(member_number="EXP-COMPACT", given_names="Compact", family_name="Test")
    other = Member.objects.create(member_number="EXP-COMPACT-2", given_names="Other", family_name="Test")
    compact = uuid4().hex
    payment = ledger.record_manual_payment(
        member=member, source="manual-portal", reference=compact, amount_cents=1000,
        method="bank", reason="Kompakte UUID", actor=actor,
        details=ledger.ReceiptDetails(received_on=today),
    )
    candidate_payment = ledger.record_manual_payment(
        member=member, source="manual-portal", reference="payment-candidate", amount_cents=1000,
        method="bank", reason="Kandidat", actor=actor,
        details=ledger.ReceiptDetails(received_on=today),
    )
    correction_compact = uuid4().hex
    correction_ref = f"korr-{correction_compact}"
    PaymentMemberCorrection.objects.create(
        payment=payment, previous_member=member, target_member=other,
        reference=correction_ref, reason="Kompakte UUID", actor=actor,
    )
    ManualBookingDecision.objects.create(
        payment=candidate_payment, duplicate_reason="Geprüfter Kandidat", candidate_ids=[payment.pk],
    )
    response = client.post(reverse("payments:finance_export"), export_data(year=str(today.year)))
    assert response.status_code == HTTPStatus.OK
    raw = response.content.decode("utf-8-sig")
    assert compact not in raw and correction_compact not in raw
    _header, rows = parse_csv(response.content)
    payment_ref = f"manual-portal:{finance_export.pseudonym_id(compact)}"
    assert any(row["Bereich"] == "Zahlung" and row["Referenz"] == payment_ref for row in rows)
    correction_row = next(row for row in rows if row["Bereich"] == "Korrektur")
    assert correction_row["Referenz"] == f"korr-{finance_export.pseudonym_id(correction_compact)}"
    assert correction_row["Bezug"] == payment_ref
    duplicate_row = next(row for row in rows if row["Bereich"] == "Dublettenpruefung")
    assert duplicate_row["Bezug"] == f"Geprüfte Belege: {payment_ref}"
    assert finance_export.pseudonym_id(compact) in raw


def test_export_uses_historical_recipient_snapshot_after_catalog_change(local_cms):
    actor, client = account("export-recipient-change", MANAGE, EXPORT)
    data = setup_full_export(actor)
    new_recipient = FeeRecipient.objects.create(key="NEW_ASSOC_EXPORT", name="Neuer Verband Export")
    ivr = FeeItem.objects.get(key="IVR")
    ivr.recipient = new_recipient
    ivr.save(update_fields=["recipient"])
    response = client.post(reverse("payments:finance_export"), export_data(year=str(data["year"])))
    assert response.status_code == HTTPStatus.OK
    _header, rows = parse_csv(response.content)
    verband = [row for row in rows if row["Bereich"] == "Verband"]
    assert len(verband) == 1
    assert verband[0]["Konto_Empfaenger"] == "Imkerverband Rheinland"
    assert verband[0]["Brutto_Cent"] == "2750"
    assert verband[0]["Betrag_Cent"] == "1000"
    assert verband[0]["Saldo_Cent"] == "1750"
    assert verband[0]["Richtung_Status"] == "offen"
    assert "Neuer Verband Export" not in response.content.decode()


def test_export_pseudonymizes_uuid_directly_after_hex_character():
    raw_uuid = uuid4()
    compact = uuid4().hex
    dashed = finance_export._export_value(f"Beleg A{raw_uuid}")
    assert str(raw_uuid) not in dashed
    assert finance_export.pseudonym_id(raw_uuid) in dashed
    trailing = finance_export._export_value(f"Beleg {raw_uuid}A")
    assert str(raw_uuid) not in trailing
    assert finance_export.pseudonym_id(raw_uuid) in trailing
    compact_value = finance_export._export_value(f"Chargen-ID X{compact}")
    assert compact not in compact_value
    assert finance_export.pseudonym_id(compact) in compact_value
    long_hash = "a" * 64
    assert finance_export._export_value(long_hash) == long_hash
