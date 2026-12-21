"""Domain-spanning read-only finance integrity scanner (#182)."""
import json
from datetime import date, timedelta
from http import HTTPStatus
from io import StringIO
from uuid import uuid4

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from accounts.models import User
from accounts.permissions import PermissionCode
from cashbook import selectors as cashbook_selectors
from cashbook import services
from cashbook.models import (
    CashAccount,
    CashEntry,
    CashPeriodEvent,
    CashReconciliation,
    CashTransfer,
)
from fees import association_views, corrections
from fees.models import (
    AnnualAssessment,
    AnnualCorrection,
    AssociationEvidence,
    AssociationEvidenceAdjustment,
    FeeItem,
    FeeRecipient,
    FeeSchedule,
)
from members.models import (
    ColonyCount,
    ColonyCountRevision,
    ColonyReportingYear,
    Member,
    MembershipType,
    MembershipTypeVersion,
)
from payments import finance_integrity, ledger
from payments.models import (
    Allocation,
    AllocationRelease,
    PaymentMemberCorrection,
    Receivable,
    ReceivableAdjustment,
)

from . import test_annual_batch
from .helpers import account
from .test_annual_batch import confirm, member_for, report, token_for
from .test_cashbook import request_for
from .test_fee_catalog import request_for as fee_request_for

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.usefixtures("local_cms", "fast_fixture_passwords"),
]

MANAGE = PermissionCode.PAYMENTS_MANAGE
annual_setup = test_annual_batch.annual_setup
BANK_OPENING_CENTS = 10_000
CORRUPT_INCOME_CENTS = 200_000
GREW_SAMPLE_LIMIT = finance_integrity.SAMPLE_LIMIT
GENERATED_VIOLATIONS = 30
QUERY_BUDGET = 250
QUERY_GROWTH_ROWS = 25
VALID_EVIDENCE_SNAPSHOT = {
    "members": 0, "colonies": 0, "missing_counts": 0, "groups": [],
}
MEMBERSHIP_TYPE_KEY = "ORDINARY"
SNAPSHOT_LINE_AMOUNT = 100
SNAPSHOT_ADJUSTMENT_CENTS = 10
GROWTH_EVIDENCE_AMOUNT = 100
CORRUPT_SNAPSHOT_GROUPS = {"groups": "broken"}
EVIDENCE_AMOUNT_CENTS = 500
EVIDENCE_ADJUSTMENT_CENTS = 250
HUGE_JSON_NUMBER = "9" * 5000
HISTORICAL_PERIOD_CENTS = 1000


def build_ledger(actor):
    first = Member.objects.create(member_number="INT-1", given_names="Demo", family_name="Eins")
    second = Member.objects.create(member_number="INT-2", given_names="Demo", family_name="Zwei")
    claim = ledger.issue_receivable(
        member=first, source="integrity", reference="fee-1", amount_cents=1200,
        description="Synthetischer Beitrag", due_on=timezone.localdate(), actor=actor,
    )
    payment = ledger.record_manual_payment(
        member=first, source="integrity", reference="payment-1", amount_cents=2000,
        method="bank", reason="Synthetische Zahlung", actor=actor, donation_cents=200,
    )
    allocation = ledger.allocate(
        payment=payment, receivable=claim, source="integrity", reference="allocation-1",
        amount_cents=900, reason="Synthetische Zuordnung", actor=actor,
    )
    ledger.release(
        allocation=allocation, source="integrity", reference="release-1",
        amount_cents=100, reason="Synthetische Rücknahme", actor=actor,
    )
    refund = ledger.record_refund(
        payment=payment, source="integrity", reference="refund-1", amount_cents=100,
        donation_cents=50, kind="refund", reason="Synthetische Erstattung", actor=actor,
        occurred_on=timezone.localdate(),
    )
    return first, second, claim, payment, allocation, refund


def build_cashbook(actor, client):
    today = timezone.localdate()
    request = request_for(actor, client)
    bank = services.create_account(request, services.AccountData(
        name="Integritätsbank", kind="bank", description="Synthetisch",
        opening_on=today - timedelta(days=10), opening_cents=10000,
        opening_reference="Synthetischer Belegnachweis", submission_id=uuid4(),
    ))
    cash = services.create_account(request, services.AccountData(
        name="Integritätskasse", kind="cash", description="Synthetisch",
        opening_on=today - timedelta(days=10), opening_cents=2000,
        opening_reference="Synthetischer Belegnachweis", submission_id=uuid4(),
    ))
    income = services.book_entry(request, bank, services.EntryData(
        booking_date=today, amount_cents=500, direction="in", category="income",
        purpose="Synthetische Einnahme", submission_id=uuid4(),
    ))
    services.book_entry(request, bank, services.EntryData(
        booking_date=today, amount_cents=200, direction="out", category="expense",
        purpose="Synthetische Ausgabe", submission_id=uuid4(),
    ))
    services.create_transfer(request, services.TransferData(
        from_account=bank, to_account=cash, booking_date=today, amount_cents=300,
        reference="Umbuchung 1", purpose="Synthetischer Transfer", submission_id=uuid4(),
    ))
    reconciliation = services.record_reconciliation(request, bank, services.ReconciliationData(
        as_of_date=today, actual_cents=10300, note="Synthetischer Abgleich",
        submission_id=uuid4(),
    ))
    return bank, cash, income, reconciliation


@pytest.mark.django_db(transaction=True)
def test_empty_scan_and_command_are_clean():
    assert finance_integrity.scan() == {}
    out = StringIO()
    call_command("audit_finance_integrity", stdout=out)
    assert '"ok": true' in out.getvalue()
    assert '"findings": {}' in out.getvalue()


def test_valid_ledger_and_cashbook_scan_clean():
    actor, client = account("integrity-manager", MANAGE)
    build_ledger(actor)
    build_cashbook(actor, client)
    assert finance_integrity.scan() == {}


def test_valid_assessment_correction_and_association_scan_clean(annual_setup):
    actor, client, schedule, campaign = annual_setup
    member, own = member_for("integrity-fees", campaign)
    report(member, own, schedule, campaign, 10)
    assert confirm(client, campaign, token_for(client, campaign)).status_code == HTTPStatus.OK
    assessment = AnnualAssessment.objects.get(member=member, campaign=campaign)
    revised = report(member, own, schedule, campaign, 15, reviewer=client)
    correction = corrections.apply(
        fee_request_for(actor, client), member, campaign,
        expected_revision=revised.pk, expected_previous=0, reason="Synthetische Nachmeldung",
    )
    assert correction.delta_cents > 0
    evidence = AssociationEvidence.objects.create(
        campaign=campaign, kind="remittance", recipient="Imkerverband Rheinland",
        liability_recipient="Imkerverband Rheinland", reference="Abführung-1",
        occurred_on=timezone.localdate(), amount_cents=3000, reason="Synthetisch",
        actor=actor, snapshot=association_views.summarize(campaign),
    )
    AssociationEvidenceAdjustment.objects.create(
        evidence=evidence, submission_id=uuid4(), amount_delta_cents=250,
        occurred_on=timezone.localdate(), reference="Nachtrag-1",
        reason="Synthetische Korrektur", actor=actor,
    )
    assert assessment.receivable_id is not None
    assert finance_integrity.scan() == {}


def test_ledger_extended_corruption_is_detected_without_repair():
    actor, _ = account("integrity-ledger", MANAGE)
    first, second, claim, payment, allocation, refund = build_ledger(actor)
    assert finance_integrity.scan() == {}
    # Invalid reserved refund source and member correction on a donation receipt.
    raw = AllocationRelease.objects.create(
        allocation=allocation, source="refund:999999", reference="broken", amount_cents=1,
        reason="Korrupt", actor=actor,
    )
    correction = PaymentMemberCorrection.objects.create(
        payment=payment, previous_member=first, target_member=second,
        reference="broken-correction", reason="Korrupt", actor=actor,
    )
    findings = finance_integrity.scan()
    assert findings["invalid_refund_release_source"] == {
        "count": 1, "sample_ids": [raw.pk],
    }
    assert findings["invalid_member_correction"] == {
        "count": 1, "sample_ids": [correction.pk],
    }
    assert AllocationRelease.objects.filter(pk=raw.pk, source="refund:999999").exists()
    assert PaymentMemberCorrection.objects.filter(pk=correction.pk).exists()


def test_cashbook_chronology_reconciliation_and_period_corruption_detected():
    actor, client = account("integrity-cash", MANAGE)
    bank, cash, income, reconciliation = build_cashbook(actor, client)
    assert finance_integrity.scan() == {}
    today = timezone.localdate()
    expense = CashEntry.objects.get(account=bank, category="expense")
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE cashbook_cashentry SET amount_cents = %s WHERE id = %s",
            (CORRUPT_INCOME_CENTS, expense.pk),
        )
    findings = finance_integrity.scan()
    assert findings["cashbook_reconciliation_invalid"] == {
        "count": 1, "sample_ids": [str(reconciliation.pk)],
    }
    assert findings["cashbook_chronology_invalid"] == {
        "count": 1, "sample_ids": [f"{bank.pk}:{today}"],
    }
    assert CashEntry.objects.get(pk=expense.pk).amount_cents == CORRUPT_INCOME_CENTS
    assert CashReconciliation.objects.get(pk=reconciliation.pk).book_balance_cents == BANK_OPENING_CENTS
    # Reset the amount, then add a corrupt close event and late entry.
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE cashbook_cashentry SET amount_cents = 200 WHERE id = %s",
            (expense.pk,),
        )
    close = CashPeriodEvent.objects.create(
        account=bank, year=today.year, kind="close", balance_cents=1,
        reason="Korrupt", submission_id=uuid4(), actor=actor,
    )
    late = CashEntry.objects.create(
        account=bank, booking_date=today, amount_cents=10, direction="in",
        category="income", voucher_number="KB-CORRUPT-1", purpose="Korrupt",
        submission_id=uuid4(), actor=actor,
    )
    findings = finance_integrity.scan()
    assert findings["cashbook_period_close_invalid"] == {
        "count": 1, "sample_ids": [f"period:{close.pk}"],
    }
    assert findings["cashbook_closed_period_late_entry"] == {
        "count": 1, "sample_ids": [str(late.pk)],
    }
    assert CashPeriodEvent.objects.filter(pk=close.pk, balance_cents=1).exists()
    assert CashEntry.objects.filter(pk=late.pk).exists()


def test_cashbook_transfer_and_ledger_link_corruption_detected():
    actor, client = account("integrity-cashlinks", MANAGE)
    first, second, claim, payment, allocation, refund = build_ledger(actor)
    bank, cash, income, reconciliation = build_cashbook(actor, client)
    today = timezone.localdate()
    transfer = CashTransfer.objects.get(from_account=bank, to_account=cash)
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE cashbook_cashentry SET amount_cents = amount_cents + 1 "
            "WHERE transfer_id = %s AND direction = 'in'",
            (transfer.pk,),
        )
    broken = CashEntry.objects.create(
        account=bank, booking_date=today, amount_cents=payment.amount_cents + 1,
        direction="out", category="ledger_refund", voucher_number="KB-LINK-1",
        purpose="Korrupte Verknüpfung", refund=refund, submission_id=uuid4(), actor=actor,
    )
    findings = finance_integrity.scan()
    assert findings["cashbook_transfer_invalid"] == {
        "count": 1, "sample_ids": [str(transfer.pk)],
    }
    assert findings["cashbook_transfer_unbalanced"]["count"] == 1
    link = broken.ledger_link
    assert findings["cashbook_ledger_link_invalid"] == {
        "count": 1, "sample_ids": [str(link.pk)],
    }
    assert CashEntry.objects.filter(pk=broken.pk).exists()
    # Restore only the deliberately corrupted transfer leg so the test's
    # deferred DB trigger does not fire during teardown.
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE cashbook_cashentry SET amount_cents = amount_cents - 1 "
            "WHERE transfer_id = %s AND direction = 'in'",
            (transfer.pk,),
        )


def test_fee_snapshot_and_adjustment_chronology_corruption_detected(annual_setup):
    actor, client, schedule, campaign = annual_setup
    member, own = member_for("integrity-fee-corrupt", campaign)
    report(member, own, schedule, campaign, 10)
    assert confirm(client, campaign, token_for(client, campaign)).status_code == HTTPStatus.OK
    assessment = AnnualAssessment.objects.get(member=member, campaign=campaign)
    assert finance_integrity.scan() == {}
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE fees_annualassessment SET amount_cents = amount_cents - 1 WHERE id = %s",
            (assessment.pk,),
        )
    findings = finance_integrity.scan()
    assert findings["assessment_total_mismatch"] == {
        "count": 1, "sample_ids": [assessment.pk],
    }
    assert findings["assessment_receivable_mismatch"] == {
        "count": 1, "sample_ids": [assessment.pk],
    }
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE fees_annualassessment SET lines = %s::jsonb WHERE id = %s",
            ('[{"amount_cents": "unbekannt"}]', assessment.pk),
        )
    evidence = AssociationEvidence.objects.create(
        campaign=campaign, kind="remittance", recipient="Imkerverband Rheinland",
        liability_recipient="Imkerverband Rheinland", reference="Abführung-korrupt",
        occurred_on=timezone.localdate(), amount_cents=1000, reason="Synthetisch",
        actor=actor, snapshot=VALID_EVIDENCE_SNAPSHOT,
    )
    AssociationEvidenceAdjustment.objects.create(
        evidence=evidence, submission_id=uuid4(), amount_delta_cents=-2000,
        occurred_on=timezone.localdate(), reference="Nachtrag-korrupt",
        reason="Synthetischer Fehlbetrag", actor=actor,
    )
    corrupted_evidence = AssociationEvidence.objects.create(
        campaign=campaign, kind="report", recipient="   ",
        reference="Meldung-korrupt", occurred_on=timezone.localdate(),
        reason="Synthetisch", actor=actor, snapshot=VALID_EVIDENCE_SNAPSHOT,
    )
    findings = finance_integrity.scan()
    assert findings["invalid_assessment_snapshot"] == {
        "count": 1, "sample_ids": [assessment.pk],
    }
    assert findings["assessment_receivable_mismatch"] == {
        "count": 1, "sample_ids": [assessment.pk],
    }
    assert findings["association_evidence_invalid"] == {
        "count": 1, "sample_ids": [corrupted_evidence.pk],
    }
    assert findings["association_evidence_adjustment_invalid"] == {
        "count": 1, "sample_ids": [evidence.pk],
    }
    assert "association_liability_invalid" not in findings
    assert AnnualAssessment.objects.get(pk=assessment.pk).amount_cents == assessment.amount_cents - 1


def test_correction_chain_and_adjustment_link_corruption_detected(annual_setup):
    actor, client, schedule, campaign = annual_setup
    member, own = member_for("integrity-correction-chain", campaign)
    report(member, own, schedule, campaign, 10)
    assert confirm(client, campaign, token_for(client, campaign)).status_code == HTTPStatus.OK
    revised = report(member, own, schedule, campaign, 15, reviewer=client)
    correction = corrections.apply(
        fee_request_for(actor, client), member, campaign,
        expected_revision=revised.pk, expected_previous=0, reason="Synthetische Korrektur",
    )
    assert finance_integrity.scan() == {}
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE fees_annualcorrection SET previous_cents = previous_cents + 1, "
            "delta_cents = delta_cents - 1 WHERE id = %s",
            (correction.pk,),
        )
    findings = finance_integrity.scan()
    assert findings["correction_chain_mismatch"] == {
        "count": 1, "sample_ids": [correction.pk],
    }
    assert findings["correction_adjustment_mismatch"] == {
        "count": 1, "sample_ids": [correction.pk],
    }
    assert AnnualCorrection.objects.get(pk=correction.pk).previous_cents == (
        correction.previous_cents + 1
    )


@pytest.mark.django_db(transaction=True)
def test_command_returns_nonzero_on_findings_without_mutation():
    actor, client = account("integrity-command", MANAGE)
    first, second, claim, payment, allocation, refund = build_ledger(actor)
    bad = Allocation.objects.create(
        payment=payment, receivable=ledger.issue_receivable(
            member=second, source="integrity", reference="foreign", amount_cents=500,
            description="Fremdforderung", due_on=timezone.localdate(), actor=actor,
        ),
        source="integrity", reference="foreign-allocation", amount_cents=100,
        reason="Fremdzuordnung", actor=actor,
    )
    out = StringIO()
    with pytest.raises(CommandError):
        call_command("audit_finance_integrity", stdout=out)
    assert '"ok": false' in out.getvalue()
    assert "foreign_effective_allocation" in out.getvalue()
    assert Allocation.objects.filter(pk=bad.pk).exists()


def test_scan_queries_do_not_grow_with_valid_rows():
    actor, client = account("integrity-growth", MANAGE)
    build_ledger(actor)
    build_cashbook(actor, client)
    with CaptureQueriesContext(connection) as initial:
        assert finance_integrity.scan() == {}
    today = timezone.localdate()
    extra_account = CashAccount.objects.create(
        name="Wachstumskasse", kind="cash", opening_on=today - timedelta(days=1),
        opening_cents=1_000_000, opening_reference="Synthetisch", is_active=True,
        revision=0, submission_id=uuid4(), created_by=actor,
    )
    for index in range(25):
        member = Member.objects.create(
            member_number=f"GROW-{index}", given_names="Wachstum", family_name=str(index),
        )
        claim = ledger.issue_receivable(
            member=member, source="integrity", reference=f"growth-{index}",
            amount_cents=100, description="Wachstumsforderung",
            due_on=date(2027, 2, 1), actor=actor,
        )
        payment = ledger.record_manual_payment(
            member=member, source="integrity", reference=f"growth-payment-{index}",
            amount_cents=100, method="cash", reason="Wachstum", actor=actor,
        )
        ledger.allocate(
            payment=payment, receivable=claim, source="integrity",
            reference=f"growth-allocation-{index}", amount_cents=100,
            reason="Wachstum", actor=actor,
        )
        CashEntry.objects.create(
            account=extra_account, booking_date=today, amount_cents=10,
            direction="in", category="income", voucher_number=f"KB-GROW-{index:06d}",
            purpose="Synthetische Einnahme", submission_id=uuid4(), actor=actor,
        )
    with CaptureQueriesContext(connection) as grown:
        assert finance_integrity.scan() == {}
    assert len(grown) == len(initial)
    assert len(grown) <= QUERY_BUDGET


def test_sample_ids_are_bounded_to_25():
    actor, client = account("integrity-sample", MANAGE)
    build_ledger(actor)
    build_cashbook(actor, client)
    today = timezone.localdate()
    for index in range(30):
        account_obj = CashAccount.objects.create(
            name=f"Grenzkonto {index}", kind="cash",
            opening_on=today - timedelta(days=1), opening_cents=0,
            opening_reference="Synthetisch", is_active=True, revision=0,
            submission_id=uuid4(), created_by=actor,
        )
        CashEntry.objects.create(
            account=account_obj, booking_date=today, amount_cents=100,
            direction="out", category="expense", voucher_number=f"KB-LIMIT-{index:06d}",
            purpose="Synthetische Überziehung", submission_id=uuid4(), actor=actor,
        )
    findings = finance_integrity.scan()
    assert findings["cashbook_chronology_invalid"]["count"] == GENERATED_VIOLATIONS
    assert len(findings["cashbook_chronology_invalid"]["sample_ids"]) == GREW_SAMPLE_LIMIT
    assert all(isinstance(item, str) for item in findings["cashbook_chronology_invalid"]["sample_ids"])


def _make_correction_fixture(annual_setup, name):
    actor, client, schedule, campaign = annual_setup
    member, own = member_for(name, campaign)
    report(member, own, schedule, campaign, 10)
    assert confirm(client, campaign, token_for(client, campaign)).status_code == HTTPStatus.OK
    revised = report(member, own, schedule, campaign, 15, reviewer=client)
    correction = corrections.apply(
        fee_request_for(actor, client), member, campaign,
        expected_revision=revised.pk, expected_previous=0, reason="Synthetische Korrektur",
    )
    return actor, member, campaign, correction


def _bad_snapshot_lines(item):
    return [{
        "item": item, "label": "Synthetische Position", "recipient": "IVR",
        "basis": "annual", "amount_cents": SNAPSHOT_LINE_AMOUNT, "required": True,
        "annual_cents": SNAPSHOT_LINE_AMOUNT, "per_colony_cents": None,
        "colony_count": None,
    }]


def _bad_snapshot_field(field, value):
    line = _bad_snapshot_lines(1)[0]
    line[field] = value
    return [line]


def _missing_mandatory_with_optional():
    line = _bad_snapshot_lines(1)[0]
    line["rate"] = 1
    del line["label"]
    return [line]


def _update_assessment_lines(assessment, lines):
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE fees_annualassessment SET lines = %s::jsonb WHERE id = %s",
            (json.dumps(lines), assessment.pk),
        )


def _update_correction_lines(correction, lines):
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE fees_annualcorrection SET lines = %s::jsonb WHERE id = %s",
            (json.dumps(lines), correction.pk),
        )


def _update_assessment_lines_raw(assessment, raw_json):
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE fees_annualassessment SET lines = %s::jsonb WHERE id = %s",
            (raw_json, assessment.pk),
        )


def _update_correction_lines_raw(correction, raw_json):
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE fees_annualcorrection SET lines = %s::jsonb WHERE id = %s",
            (raw_json, correction.pk),
        )


def _raw_number_json(payload, marker_key, marker_value):
    raw = json.dumps(payload)
    marker = f'"{marker_key}": {marker_value}'
    assert raw.count(marker) == 1, marker
    return raw.replace(marker, f'"{marker_key}": {HUGE_JSON_NUMBER}', 1)


def test_snapshot_schema_validation_is_fail_closed_without_crash(annual_setup):
    _actor, client, schedule, campaign = annual_setup
    member, own = member_for("integrity-snapshot-schema", campaign)
    report(member, own, schedule, campaign, 10)
    assert confirm(client, campaign, token_for(client, campaign)).status_code == HTTPStatus.OK
    assessment = AnnualAssessment.objects.get(member=member, campaign=campaign)
    original_lines = assessment.lines
    bad_variants = (
        _bad_snapshot_lines({"nested": "dict"}),
        _bad_snapshot_lines(["unhashable"]),
        _bad_snapshot_lines(None),
        [{"amount_cents": SNAPSHOT_LINE_AMOUNT}],
        {"amount_cents": SNAPSHOT_LINE_AMOUNT},
        _bad_snapshot_lines(1) + [{"amount": "falsch"}],
        _bad_snapshot_field("basis", ["unhashable"]),
        _bad_snapshot_field("basis", {"nested": "dict"}),
        _bad_snapshot_field("label", ["unhashable"]),
        _bad_snapshot_field("recipient", {"nested": "dict"}),
        _bad_snapshot_field("amount_cents", ["unhashable"]),
        _bad_snapshot_field("required", ["unhashable"]),
        _bad_snapshot_field("colony_count", {"nested": "dict"}),
        _bad_snapshot_field("annual_cents", ["unhashable"]),
        _bad_snapshot_field("district_rebate_cents", ["unhashable"]),
        _bad_snapshot_field("membership_type_id", ["unhashable"]),
        _bad_snapshot_field("membership_type_name", ["unhashable"]),
        _bad_snapshot_field("annual_cents", None),
        _bad_snapshot_lines(10**30),
        _bad_snapshot_field("amount_cents", 10**30),
        _missing_mandatory_with_optional(),
    )
    for variant in bad_variants:
        _update_assessment_lines(assessment, variant)
        findings = finance_integrity.scan()
        assert findings["invalid_assessment_snapshot"] == {
            "count": 1, "sample_ids": [assessment.pk],
        }
        assert findings["association_projection_invalid"] == {
            "count": 1, "sample_ids": [f"assessment:{assessment.pk}"],
        }
        assert "assessment_total_mismatch" not in findings
    _update_assessment_lines(assessment, original_lines)
    _, _, _, correction = _make_correction_fixture(annual_setup, "integrity-snapshot-correction")
    _update_correction_lines(correction, [{"amount_cents": SNAPSHOT_LINE_AMOUNT}])
    findings = finance_integrity.scan()
    assert findings["invalid_correction_snapshot"] == {
        "count": 1, "sample_ids": [correction.pk],
    }
    assert findings["association_projection_invalid"] == {
        "count": 1, "sample_ids": [f"assessment:{correction.assessment_id}"],
    }
    assert "correction_total_mismatch" not in findings


def test_invalid_evidence_and_adjustments_fail_closed_without_pii(annual_setup):
    actor, _, _, campaign = annual_setup
    secret = "Some Secret Club Name"
    first = AssociationEvidence.objects.create(
        campaign=campaign, kind="remittance", recipient="   ",
        liability_recipient=secret, reference="invalid-recipient",
        occurred_on=timezone.localdate(), amount_cents=EVIDENCE_AMOUNT_CENTS,
        reason="Synthetisch", actor=actor, snapshot=VALID_EVIDENCE_SNAPSHOT,
    )
    AssociationEvidenceAdjustment.objects.create(
        evidence=first, submission_id=uuid4(), amount_delta_cents=EVIDENCE_ADJUSTMENT_CENTS,
        occurred_on=timezone.localdate(), reference="adj-1", reason="Synthetisch", actor=actor,
    )
    second = AssociationEvidence.objects.create(
        campaign=campaign, kind="remittance", recipient="IVR",
        liability_recipient=secret, reference="invalid-snapshot",
        occurred_on=timezone.localdate(), amount_cents=EVIDENCE_AMOUNT_CENTS,
        reason="Synthetisch", actor=actor, snapshot=CORRUPT_SNAPSHOT_GROUPS,
    )
    AssociationEvidenceAdjustment.objects.create(
        evidence=second, submission_id=uuid4(), amount_delta_cents=EVIDENCE_ADJUSTMENT_CENTS,
        occurred_on=timezone.localdate(), reference="adj-2", reason="Synthetisch", actor=actor,
    )
    findings = finance_integrity.scan()
    assert set(findings) == {"association_evidence_invalid"}
    assert findings["association_evidence_invalid"] == {
        "count": 2, "sample_ids": [first.pk, second.pk],
    }
    rendered = json.dumps(findings)
    assert secret not in rendered
    assert "secret" not in rendered.lower()


def _valid_evidence_item():
    return {
        "label": "Synthetische Position", "key": "synthetic-key",
        "amount": EVIDENCE_AMOUNT_CENTS, "members": 1, "colonies": 0,
        "total": "5,00 €",
    }


def _valid_evidence_group():
    return {
        "recipient": "IVR", "cents": EVIDENCE_AMOUNT_CENTS, "total": "5,00 €",
        "items": [_valid_evidence_item()],
    }


def test_evidence_snapshot_schema_variants_are_fail_closed(annual_setup):
    actor, _, _, campaign = annual_setup
    valid = {
        "members": 1, "colonies": 0, "missing_counts": 0,
        "groups": [_valid_evidence_group()],
    }
    bad_variants = (
        {"groups": "broken"},
        {"members": 1, "colonies": 0, "missing_counts": 0, "groups": "broken"},
        {"members": 1, "colonies": 0, "missing_counts": 0},
        {**valid, "extra": True},
        {**valid, "members": -1},
        {**valid, "members": finance_integrity.MAX_CENTS + 1},
        {**valid, "colonies": True},
        {"members": 0, "colonies": 0, "missing_counts": 1, "groups": []},
        {**valid, "groups": [{"recipient": "IVR"}]},
        {**valid, "groups": [{**_valid_evidence_group(), "cents": EVIDENCE_AMOUNT_CENTS + 1}]},
        {**valid, "groups": [{**_valid_evidence_group(), "cents": finance_integrity.MAX_CENTS + 1}]},
        {**valid, "groups": [{**_valid_evidence_group(), "items": [{"amount": 1}]}]},
        {**valid, "groups": [{**_valid_evidence_group(), "items": [
            {**_valid_evidence_item(), "amount": True},
        ]}]},
        {**valid, "groups": [{**_valid_evidence_group(), "recipient": "   "}]},
        {**valid, "groups": "broken"},
        {"members": 1, "colonies": 0, "missing_counts": 0, "groups": [
            {**_valid_evidence_group(), "items": [{**_valid_evidence_item(), "key": ["x"]}]},
        ]},
    )
    created = []
    for index, snapshot in enumerate(bad_variants):
        created.append(AssociationEvidence.objects.create(
            campaign=campaign, kind="remittance", recipient="IVR",
            reference=f"invalid-snapshot-{index}", occurred_on=timezone.localdate(),
            amount_cents=EVIDENCE_AMOUNT_CENTS, reason="Synthetisch",
            actor=actor, snapshot=snapshot,
        ))
    valid_evidence = AssociationEvidence.objects.create(
        campaign=campaign, kind="remittance", recipient="IVR",
        reference="valid-snapshot-variant", occurred_on=timezone.localdate(),
        amount_cents=EVIDENCE_AMOUNT_CENTS, reason="Synthetisch",
        actor=actor, snapshot=valid,
    )
    findings = finance_integrity.scan()
    assert findings["association_evidence_invalid"] == {
        "count": len(created), "sample_ids": [item.pk for item in created],
    }
    assert valid_evidence.pk not in findings["association_evidence_invalid"]["sample_ids"]
    assert "association_evidence_adjustment_invalid" not in findings
    assert "association_liability_invalid" not in findings


def test_valid_evidence_snapshot_and_association_scan_clean(annual_setup):
    actor, client, schedule, campaign = annual_setup
    member, own = member_for("integrity-valid-association", campaign)
    report(member, own, schedule, campaign, 10)
    assert confirm(client, campaign, token_for(client, campaign)).status_code == HTTPStatus.OK
    evidence = AssociationEvidence.objects.create(
        campaign=campaign, kind="remittance", recipient="Imkerverband Rheinland",
        liability_recipient="Imkerverband Rheinland", reference="valid-snapshot",
        occurred_on=timezone.localdate(), amount_cents=EVIDENCE_AMOUNT_CENTS,
        reason="Synthetisch", actor=actor, snapshot=association_views.summarize(campaign),
    )
    AssociationEvidenceAdjustment.objects.create(
        evidence=evidence, submission_id=uuid4(), amount_delta_cents=EVIDENCE_ADJUSTMENT_CENTS,
        occurred_on=timezone.localdate(), reference="valid-adj", reason="Synthetisch", actor=actor,
    )
    assert finance_integrity.scan() == {}


def test_association_liability_invalid_detects_db_divergence_and_never_leaks_names(
    annual_setup, monkeypatch,
):
    actor, client, schedule, campaign = annual_setup
    member, own = member_for("integrity-liability-db", campaign)
    report(member, own, schedule, campaign, 10)
    assert confirm(client, campaign, token_for(client, campaign)).status_code == HTTPStatus.OK
    assert finance_integrity.scan() == {}
    monkeypatch.setattr(
        finance_integrity, "_db_billed_rows",
        lambda *args: {campaign.pk: {"recipient:IVR": 1}},
    )
    findings = finance_integrity.scan()
    assert findings["association_liability_invalid"] == {
        "count": 1, "sample_ids": [f"year:{campaign.pk}"],
    }


def test_association_liability_invalid_uses_synthetic_ids_for_bad_projection(monkeypatch):
    secret = "Some Secret Club Name"
    monkeypatch.setattr(
        finance_integrity, "_association_billed",
        lambda *args: ({2027: {f"name:{secret}": -1}}, set()),
    )
    monkeypatch.setattr(finance_integrity, "_db_billed_rows", lambda *args: {})
    monkeypatch.setattr(finance_integrity, "_db_remitted_rows", lambda *args: {})
    findings = finance_integrity.scan()
    assert "association_liability_invalid" in findings
    rendered = json.dumps(findings)
    assert secret not in rendered
    assert "secret" not in rendered.lower()
    assert all(
        str(item).startswith("year:2027")
        for item in findings["association_liability_invalid"]["sample_ids"]
    )


def test_association_liability_invalid_detects_swapped_recipients_same_sum(
    annual_setup, monkeypatch,
):
    actor, client, schedule, campaign = annual_setup
    member, own = member_for("integrity-liability-swap", campaign)
    report(member, own, schedule, campaign, 10)
    assert confirm(client, campaign, token_for(client, campaign)).status_code == HTTPStatus.OK
    assert finance_integrity.scan() == {}
    real_billed = finance_integrity._association_billed

    def swapped(*args):
        billed, invalid = real_billed(*args)
        year_rows = dict(billed[campaign.pk])
        keys = sorted(year_rows)
        first, second = keys[0], keys[1]
        year_rows[first], year_rows[second] = year_rows[second], year_rows[first]
        return {campaign.pk: year_rows}, invalid

    monkeypatch.setattr(finance_integrity, "_association_billed", swapped)
    findings = finance_integrity.scan()
    assert findings["association_liability_invalid"] == {
        "count": 1, "sample_ids": [f"year:{campaign.pk}"],
    }


def test_association_liability_still_checks_valid_ist_with_damaged_evidence(
    annual_setup, monkeypatch,
):
    actor, _client, _schedule, campaign = annual_setup
    first = AssociationEvidence.objects.create(
        campaign=campaign, kind="remittance", recipient="Imkerverband Rheinland",
        liability_recipient="Imkerverband Rheinland", reference="valid-ivr",
        occurred_on=timezone.localdate(), amount_cents=300, reason="Synthetisch",
        actor=actor, snapshot=VALID_EVIDENCE_SNAPSHOT,
    )
    second = AssociationEvidence.objects.create(
        campaign=campaign, kind="remittance", recipient="Deutscher Imkerbund",
        liability_recipient="Deutscher Imkerbund", reference="valid-dib",
        occurred_on=timezone.localdate(), amount_cents=500, reason="Synthetisch",
        actor=actor, snapshot=VALID_EVIDENCE_SNAPSHOT,
    )
    damaged = AssociationEvidence.objects.create(
        campaign=campaign, kind="remittance", recipient="IVR",
        liability_recipient="Some Secret Club Name", reference="damaged",
        occurred_on=timezone.localdate(), amount_cents=700, reason="Synthetisch",
        actor=actor, snapshot=CORRUPT_SNAPSHOT_GROUPS,
    )
    assert first.pk and second.pk
    original_scan = finance_integrity._scan_evidence_bases

    def swapped(lookup, remitted, evidence_invalid, today):
        valid = original_scan(lookup, remitted, evidence_invalid, today)
        group = remitted[campaign.pk]
        group["recipient:IVR"], group["recipient:DIB"] = (
            group.get("recipient:DIB", 0), group.get("recipient:IVR", 0),
        )
        return valid

    monkeypatch.setattr(finance_integrity, "_scan_evidence_bases", swapped)
    findings = finance_integrity.scan()
    assert findings["association_evidence_invalid"] == {
        "count": 1, "sample_ids": [damaged.pk],
    }
    assert findings["association_liability_invalid"] == {
        "count": 1, "sample_ids": [f"year:{campaign.pk}"],
    }
    assert "Some Secret Club Name" not in json.dumps(findings)


def test_cashbook_date_period_reversal_and_state_findings():
    actor, client = account("integrity-cash-extra", MANAGE)
    bank, cash, income, _reconciliation = build_cashbook(actor, client)
    today = timezone.localdate()
    future_account = CashAccount.objects.create(
        name="Zukunftskonto", kind="cash", opening_on=today + timedelta(days=1),
        opening_cents=100, opening_reference="Synthetisch", is_active=True,
        revision=0, submission_id=uuid4(), created_by=actor,
    )
    early = CashEntry.objects.create(
        account=bank, booking_date=today - timedelta(days=20), amount_cents=10,
        direction="in", category="income", voucher_number="KB-EARLY-1",
        purpose="Früh", submission_id=uuid4(), actor=actor,
    )
    reversal = CashEntry.objects.create(
        account=bank, booking_date=today, amount_cents=999, direction="out",
        category="reversal", voucher_number="KB-REV-1", purpose="Korrupt",
        reversal_of=income, reason="Korrupt", submission_id=uuid4(), actor=actor,
    )
    closing = cashbook_selectors.account_balance(cash)
    close_event = CashPeriodEvent.objects.create(
        account=cash, year=today.year, kind="close", balance_cents=closing,
        reason="Synthetisch", submission_id=uuid4(), actor=actor,
    )
    CashPeriodEvent.objects.create(
        account=cash, year=today.year, kind="reopen", reason="Wieder",
        reopens=close_event, submission_id=uuid4(), actor=actor,
    )
    bad_reopen = CashPeriodEvent.objects.create(
        account=cash, year=today.year, kind="reopen", reason="Doppelt",
        reopens=close_event, submission_id=uuid4(), actor=actor,
    )
    findings = finance_integrity.scan()
    assert findings["cashbook_invalid_state"] == {
        "count": 1, "sample_ids": [f"account:{future_account.pk}"],
    }
    assert findings["cashbook_entry_date_invalid"] == {
        "count": 1, "sample_ids": [str(early.pk)],
    }
    assert findings["cashbook_reversal_invalid"] == {
        "count": 1, "sample_ids": [str(reversal.pk)],
    }
    assert findings["cashbook_period_chain_invalid"] == {
        "count": 1, "sample_ids": [f"period:{bad_reopen.pk}"],
    }


def test_cashbook_unlinked_and_backdated_relink_are_findings():
    actor, client = account("integrity-cash-unlinked", MANAGE)
    first, second, claim, payment, allocation, refund = build_ledger(actor)
    bank, cash, income, reconciliation = build_cashbook(actor, client)
    today = timezone.localdate()
    unlinked = uuid4()
    now = timezone.now()
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO cashbook_cashentry "
            "(id, account_id, booking_date, amount_cents, direction, category, voucher_number, "
            "reference, purpose, counterparty, transfer_id, payment_id, refund_id, "
            "reversal_of_id, corrects_id, reason, submission_id, actor_id, created_at) "
            "VALUES (%s, %s, %s, %s, 'in', 'ledger_payment', %s, '', 'Unlinked', '', "
            "NULL, %s, NULL, NULL, NULL, '', %s, %s, %s)",
            (
                unlinked, bank.pk, today, payment.amount_cents, "KB-UNLINK-1",
                payment.pk, uuid4(), actor.pk, now,
            ),
        )
    findings = finance_integrity.scan()
    assert findings["cashbook_ledger_entry_unlinked"] == {
        "count": 1, "sample_ids": [str(unlinked)],
    }
    with connection.cursor() as cursor:
        cursor.execute("DELETE FROM cashbook_cashentry WHERE id = %s", (unlinked,))
    request = request_for(actor, client)
    account_obj = services.create_account(request, services.AccountData(
        name="Relink-Bank", kind="bank", description="Synthetisch",
        opening_on=today - timedelta(days=10), opening_cents=10000,
        opening_reference="Synthetisch", submission_id=uuid4(),
    ))
    first_entry = services.book_entry(request, account_obj, services.EntryData(
        booking_date=today, amount_cents=payment.amount_cents, direction="in",
        category="ledger_payment", payment=payment, purpose="Synthetischer Ledger-Beleg",
        submission_id=uuid4(),
    ))
    services.reverse_entry(request, first_entry, services.ReverseData(
        booking_date=today, reason="Synthetischer Storno", submission_id=uuid4(),
    ))
    second_entry = services.book_entry(request, account_obj, services.EntryData(
        booking_date=today, amount_cents=payment.amount_cents, direction="in",
        category="ledger_payment", payment=payment, purpose="Synthetischer Ledger-Beleg",
        submission_id=uuid4(),
    ))
    assert finance_integrity.scan() == {}
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE cashbook_cashentry SET booking_date = %s WHERE id = %s",
            (today - timedelta(days=1), second_entry.pk),
        )
    findings = finance_integrity.scan()
    link = second_entry.ledger_link
    assert findings["cashbook_ledger_link_invalid"] == {
        "count": 1, "sample_ids": [str(link.pk)],
    }


def test_ledger_extra_balance_and_nonmember_findings():
    actor, _ = account("integrity-ledger-extra", MANAGE)
    first, second, claim, payment, allocation, refund = build_ledger(actor)
    AllocationRelease.objects.create(
        allocation=allocation, source="integrity", reference="over-release",
        amount_cents=1200, reason="Korrupt", actor=actor,
    )
    findings = finance_integrity.scan()
    assert findings["payment_balance_out_of_range"] == {
        "count": 1, "sample_ids": [payment.pk],
    }
    other_claim = ledger.issue_receivable(
        member=first, source="integrity", reference="nonmember-claim",
        amount_cents=100, description="Synthetisch", due_on=timezone.localdate(), actor=actor,
    )
    nonmember_payment = ledger.record_manual_payment(
        member=None, source="integrity", reference="nonmember-credit",
        amount_cents=1000, method="cash", reason="Synthetisch", actor=actor,
        donation_cents=1000, details=ledger.ReceiptDetails(received_on=timezone.localdate()),
    )
    foreign_allocation = Allocation.objects.create(
        payment=nonmember_payment, receivable=other_claim, source="integrity",
        reference="nonmember-alloc", amount_cents=100, reason="Korrupt", actor=actor,
    )
    AllocationRelease.objects.create(
        allocation=foreign_allocation, source="integrity", reference="nonmember-reel",
        amount_cents=300, reason="Korrupt", actor=actor,
    )
    findings = finance_integrity.scan()
    assert findings["nonmember_payment_credit"] == {
        "count": 1, "sample_ids": [nonmember_payment.pk],
    }


def test_correction_snapshot_total_and_receivable_findings(annual_setup):
    _actor, member, campaign, correction = _make_correction_fixture(
        annual_setup, "integrity-correction-extra",
    )
    original_lines = correction.lines
    _update_correction_lines(correction, [{"amount_cents": SNAPSHOT_LINE_AMOUNT}])
    findings = finance_integrity.scan()
    assert findings["invalid_correction_snapshot"] == {
        "count": 1, "sample_ids": [correction.pk],
    }
    _update_correction_lines(correction, original_lines)
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE fees_annualcorrection SET amount_cents = amount_cents + 1, "
            "delta_cents = delta_cents + 1 WHERE id = %s",
            (correction.pk,),
        )
    findings = finance_integrity.scan()
    assert findings["correction_total_mismatch"] == {
        "count": 1, "sample_ids": [correction.pk],
    }
    _update_correction_lines(correction, original_lines)
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE fees_annualcorrection SET receivable_id = NULL WHERE id = %s",
            (correction.pk,),
        )
    findings = finance_integrity.scan()
    assert findings["correction_receivable_mismatch"] == {
        "count": 1, "sample_ids": [correction.pk],
    }


def _create_assessment_row(actor, campaign, schedule, member, due_on):
    version = MembershipTypeVersion.objects.filter(
        membership_type__key=MEMBERSHIP_TYPE_KEY, approved_at__isnull=False,
    ).order_by("-pk").first()
    ivr_item = FeeItem.objects.get(key="IVR")
    receivable = ledger.issue_receivable(
        member=member, source="annual-fee", reference=f"{campaign.pk}:{member.pk}",
        amount_cents=SNAPSHOT_LINE_AMOUNT, description="Synthetisch",
        due_on=due_on, actor=actor,
    )
    line = {
        "item": ivr_item.pk, "label": ivr_item.name,
        "recipient": "Imkerverband Rheinland",
        "basis": "annual", "amount_cents": SNAPSHOT_LINE_AMOUNT, "required": True,
        "annual_cents": SNAPSHOT_LINE_AMOUNT, "per_colony_cents": None,
        "colony_count": None,
    }
    return AnnualAssessment.objects.create(
        member=member, campaign=campaign, schedule=schedule, type_version=version,
        receivable=receivable, lines=[line], amount_cents=SNAPSHOT_LINE_AMOUNT,
        due_on=due_on, actor=actor,
    )


def test_scan_queries_do_not_grow_with_annual_and_association_rows(annual_setup):
    actor, _client, schedule, campaign = annual_setup
    today = timezone.localdate()
    base_member = Member.objects.create(
        member_number="GROW-BASE", given_names="Basis", family_name="Mitglied",
    )
    _create_assessment_row(actor, campaign, schedule, base_member, today)
    evidence = AssociationEvidence.objects.create(
        campaign=campaign, kind="remittance", recipient="IVR",
        liability_recipient="IVR", reference="grow-base",
        occurred_on=today, amount_cents=GROWTH_EVIDENCE_AMOUNT,
        reason="Synthetisch", actor=actor, snapshot=VALID_EVIDENCE_SNAPSHOT,
    )
    AssociationEvidenceAdjustment.objects.create(
        evidence=evidence, submission_id=uuid4(),
        amount_delta_cents=SNAPSHOT_ADJUSTMENT_CENTS, occurred_on=today,
        reference="grow-base-adj", reason="Synthetisch", actor=actor,
    )
    assert finance_integrity.scan() == {}
    with CaptureQueriesContext(connection) as initial:
        assert finance_integrity.scan() == {}
    for index in range(QUERY_GROWTH_ROWS):
        member = Member.objects.create(
            member_number=f"GROW-{index}", given_names="Wachstum", family_name=str(index),
        )
        _create_assessment_row(actor, campaign, schedule, member, today)
        grown_evidence = AssociationEvidence.objects.create(
            campaign=campaign, kind="remittance", recipient="IVR",
            liability_recipient="IVR", reference=f"grow-{index}",
            occurred_on=today, amount_cents=GROWTH_EVIDENCE_AMOUNT,
            reason="Synthetisch", actor=actor, snapshot=VALID_EVIDENCE_SNAPSHOT,
        )
        AssociationEvidenceAdjustment.objects.create(
            evidence=grown_evidence, submission_id=uuid4(),
            amount_delta_cents=SNAPSHOT_ADJUSTMENT_CENTS, occurred_on=today,
            reference=f"grow-adj-{index}", reason="Synthetisch", actor=actor,
        )
    with CaptureQueriesContext(connection) as grown:
        assert finance_integrity.scan() == {}
    assert len(grown) == len(initial)
    assert len(grown) <= QUERY_BUDGET


def test_annual_and_association_sample_ids_are_bounded(annual_setup):
    actor, _client, schedule, campaign = annual_setup
    today = timezone.localdate()
    for index in range(GENERATED_VIOLATIONS):
        member = Member.objects.create(
            member_number=f"BAD-{index}", given_names="Fehler", family_name=str(index),
        )
        AnnualAssessment.objects.create(
            member=member, campaign=campaign, schedule=schedule,
            type_version=MembershipTypeVersion.objects.filter(
                membership_type__key=MEMBERSHIP_TYPE_KEY, approved_at__isnull=False,
            ).order_by("-pk").first(),
            lines=[{"amount_cents": SNAPSHOT_LINE_AMOUNT}], amount_cents=0,
            due_on=today, actor=actor,
        )
        AssociationEvidence.objects.create(
            campaign=campaign, kind="remittance", recipient="IVR",
            liability_recipient="IVR", reference=f"bad-{index}",
            occurred_on=today, amount_cents=EVIDENCE_AMOUNT_CENTS,
            reason="Synthetisch", actor=actor, snapshot=CORRUPT_SNAPSHOT_GROUPS,
        )
    findings = finance_integrity.scan()
    for code in ("invalid_assessment_snapshot", "association_evidence_invalid"):
        assert findings[code]["count"] == GENERATED_VIOLATIONS
        assert len(findings[code]["sample_ids"]) == GREW_SAMPLE_LIMIT

def test_recipient_lookup_matches_association_views_precedence():
    FeeRecipient.objects.create(key="COLLISION_A", name="Synthetischer Name")
    FeeRecipient.objects.create(key="Synthetischer Name", name="Synthetischer Zweitname")
    assert finance_integrity._recipient_lookup() == association_views._recipient_lookup()


def test_correction_without_previous_receivable_issues_new_receivable_and_scans_clean(annual_setup):
    actor, client, schedule, campaign = annual_setup
    member, own = member_for("integrity-correction-new-claim", campaign)
    ivr_item = FeeItem.objects.get(key="IVR")
    version = MembershipTypeVersion.objects.filter(
        membership_type__key=MEMBERSHIP_TYPE_KEY, approved_at__isnull=False,
    ).order_by("-pk").first()
    line = {
        "item": ivr_item.pk, "label": ivr_item.name,
        "recipient": "Imkerverband Rheinland", "basis": "per_colony",
        "annual_cents": None, "per_colony_cents": SNAPSHOT_LINE_AMOUNT,
        "colony_count": 0, "amount_cents": 0, "required": True,
    }
    assessment = AnnualAssessment.objects.create(
        member=member, campaign=campaign, schedule=schedule, type_version=version,
        lines=[line], amount_cents=0, due_on=timezone.localdate(), actor=actor,
    )
    revised = report(member, own, schedule, campaign, 1, reviewer=client)
    correction = corrections.apply(
        fee_request_for(actor, client), member, campaign,
        expected_revision=revised.pk, expected_previous=0,
        reason="Synthetische Nachmeldung ohne Vorforderung",
    )
    assert correction.receivable_id is not None
    assert correction.receivable_id != assessment.receivable_id
    assert correction.adjustment_id is None
    assert correction.receivable.amount_cents == SNAPSHOT_LINE_AMOUNT
    assert correction.receivable.source == "annual-correction"
    assert correction.delta_cents == SNAPSHOT_LINE_AMOUNT
    assert finance_integrity.scan() == {}

def test_annual_ledger_divergence_is_detected_in_both_directions(annual_setup):
    actor, _client, schedule, campaign = annual_setup
    member, _own = member_for("integrity-ledger-orphan", campaign)
    assessment = _create_assessment_row(actor, campaign, schedule, member, timezone.localdate())
    orphan = ReceivableAdjustment.objects.create(
        receivable=assessment.receivable, source="annual-correction", reference="orphan",
        delta_cents=50, reason="Nicht belegt", actor=actor,
    )
    findings = finance_integrity.scan()
    assert assessment.pk in findings["assessment_receivable_mismatch"]["sample_ids"]
    assert orphan.pk in findings["correction_adjustment_mismatch"]["sample_ids"]

    ReceivableAdjustment.objects.filter(pk=orphan.pk).delete()
    foreign = ledger.issue_receivable(
        member=member, source="annual-fee", reference="wrong-reference",
        amount_cents=SNAPSHOT_LINE_AMOUNT, description="Fremd", due_on=timezone.localdate(), actor=actor,
    )
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE fees_annualassessment SET receivable_id = %s WHERE id = %s",
            (foreign.pk, assessment.pk),
        )
    findings = finance_integrity.scan()
    assert assessment.pk in findings["assessment_receivable_mismatch"]["sample_ids"]
    assert assessment.receivable_id in findings["assessment_receivable_mismatch"]["sample_ids"]

    orphan_assessment = Receivable.objects.create(
        source="annual-fee", reference="orphan-receivable", member=member,
        amount_cents=SNAPSHOT_LINE_AMOUNT, currency="EUR", description="Verwaist",
        due_on=timezone.localdate(), actor=actor,
    )
    orphan_correction = Receivable.objects.create(
        source="annual-correction", reference="orphan-correction", member=member,
        amount_cents=SNAPSHOT_LINE_AMOUNT, currency="EUR", description="Verwaist",
        due_on=timezone.localdate(), actor=actor,
    )
    findings = finance_integrity.scan()
    assert orphan_assessment.pk in findings["assessment_receivable_mismatch"]["sample_ids"]
    assert orphan_correction.pk in findings["correction_receivable_mismatch"]["sample_ids"]


def test_correction_effective_receivable_and_revision_binding(annual_setup):
    actor, _client, schedule, campaign = annual_setup
    member, _own = member_for("integrity-correction-effective", campaign)
    correction = _make_correction_fixture(annual_setup, "integrity-correction-effective-2")[3]
    extra = ReceivableAdjustment.objects.create(
        receivable=correction.receivable, source="manual-extra", reference="extra",
        delta_cents=25, reason="Unerwartet", actor=actor,
    )
    findings = finance_integrity.scan()
    assert correction.pk in findings["correction_receivable_mismatch"]["sample_ids"]
    assert extra.pk in findings["correction_adjustment_mismatch"]["sample_ids"]

    foreign_campaign = ColonyReportingYear.objects.create(
        year=2028, reference_date=date(2028, 1, 1), opens_on=date(2027, 12, 1),
        closes_on=date(2028, 1, 15), recorded_by=actor,
    )
    foreign_report = ColonyCount.objects.create(member=member, reporting_year=foreign_campaign)
    foreign_revision = ColonyCountRevision.objects.create(
        report=foreign_report, number=1, count=5, reference_date=date(2028, 1, 1), author=actor,
    )
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE fees_annualcorrection SET colony_revision_id = %s WHERE id = %s",
            (foreign_revision.pk, correction.pk),
        )
    findings = finance_integrity.scan()
    assert correction.pk in findings["correction_chain_mismatch"]["sample_ids"]


def test_snapshot_line_formula_and_same_total_wrong_position_amount(annual_setup):
    _actor, client, schedule, campaign = annual_setup
    member, own = member_for("integrity-line-formula", campaign)
    report(member, own, schedule, campaign, 10)
    assert confirm(client, campaign, token_for(client, campaign)).status_code == HTTPStatus.OK
    assessment = AnnualAssessment.objects.get(member=member, campaign=campaign)
    altered = [dict(line) for line in assessment.lines]
    altered[0]["amount_cents"] += 1
    altered[1]["amount_cents"] -= 1
    _update_assessment_lines(assessment, altered)
    findings = finance_integrity.scan()
    assert findings["invalid_assessment_snapshot"] == {
        "count": 1, "sample_ids": [assessment.pk],
    }
    assert "assessment_total_mismatch" not in findings


def test_future_evidence_and_old_evidence_schema(annual_setup):
    actor, _client, _schedule, campaign = annual_setup
    old_snapshot = {
        "members": 1, "colonies": 0, "missing_counts": 0,
        "groups": [{
            "recipient": "Imkerverband Rheinland", "cents": EVIDENCE_AMOUNT_CENTS,
            "total": "5,00 €", "items": [{
                "label": "IVR-Mitgliedsbeitrag", "amount": EVIDENCE_AMOUNT_CENTS,
                "members": 1, "colonies": 0, "total": "5,00 €",
            }],
        }],
    }
    old = AssociationEvidence.objects.create(
        campaign=campaign, kind="remittance", recipient="Imkerverband Rheinland",
        liability_recipient="Imkerverband Rheinland", reference="old-schema",
        occurred_on=timezone.localdate(), amount_cents=EVIDENCE_AMOUNT_CENTS,
        reason="Synthetisch", actor=actor, snapshot=old_snapshot,
    )
    future = AssociationEvidence.objects.create(
        campaign=campaign, kind="remittance", recipient="Imkerverband Rheinland",
        liability_recipient="Imkerverband Rheinland", reference="future-evidence",
        occurred_on=timezone.localdate() + timedelta(days=1),
        amount_cents=EVIDENCE_AMOUNT_CENTS, reason="Synthetisch", actor=actor,
        snapshot=VALID_EVIDENCE_SNAPSHOT,
    )
    findings = finance_integrity.scan()
    assert findings["association_evidence_invalid"] == {
        "count": 1, "sample_ids": [future.pk],
    }
    assert old.pk not in findings["association_evidence_invalid"]["sample_ids"]
    assert "association_liability_invalid" not in findings


def test_db_billed_rows_ignore_damaged_cast_values(annual_setup):
    actor, _client, schedule, campaign = annual_setup
    member, _own = member_for("integrity-safe-sql", campaign)
    assessment = _create_assessment_row(actor, campaign, schedule, member, timezone.localdate())
    lines = [dict(assessment.lines[0]), {**assessment.lines[0], "item": 10**30, "amount_cents": 100}]
    _update_assessment_lines(assessment, lines)
    findings = finance_integrity.scan()
    assert assessment.pk in findings["invalid_assessment_snapshot"]["sample_ids"]
    rows = finance_integrity._db_billed_rows(
        set(), finance_integrity._recipient_lookup(),
    )
    assert rows[campaign.pk]["recipient:IVR"] == SNAPSHOT_LINE_AMOUNT


def test_cashbook_cross_year_reopen_and_pairing_mismatch():
    actor, client = account("integrity-cash-chronology", MANAGE)
    today = timezone.localdate()
    year = today.year
    previous = year - 1
    account_obj = CashAccount.objects.create(
        name="Chronologiekonto", kind="cash", opening_on=date(previous, 1, 1),
        opening_cents=1000, opening_reference="Synthetisch", is_active=True,
        revision=0, submission_id=uuid4(), created_by=actor,
    )
    close_previous = CashPeriodEvent.objects.create(
        account=account_obj, year=previous, kind="close", balance_cents=1000,
        reason="Synthetisch", submission_id=uuid4(), actor=actor,
    )
    CashPeriodEvent.objects.create(
        account=account_obj, year=year, kind="close", balance_cents=1000,
        reason="Synthetisch", submission_id=uuid4(), actor=actor,
    )
    bad_reopen = CashPeriodEvent.objects.create(
        account=account_obj, year=previous, kind="reopen", reason="Zu früh",
        reopens=close_previous, submission_id=uuid4(), actor=actor,
    )
    original = CashEntry.objects.create(
        account=account_obj, booking_date=today - timedelta(days=2), amount_cents=100,
        direction="in", category="income", voucher_number="KB-PAIR-ORIG",
        purpose="Original", submission_id=uuid4(), actor=actor,
    )
    reversal = CashEntry.objects.create(
        account=account_obj, booking_date=today, amount_cents=100, direction="out",
        category="reversal", voucher_number="KB-PAIR-REV", purpose="Storno",
        reversal_of=original, reason="Korrektur", submission_id=uuid4(), actor=actor,
    )
    replacement = CashEntry.objects.create(
        account=account_obj, booking_date=today - timedelta(days=1), amount_cents=100,
        direction="in", category="income", voucher_number="KB-PAIR-NEW",
        purpose="Ersatz", corrects=original, reason="Korrektur", submission_id=uuid4(), actor=actor,
    )
    findings = finance_integrity.scan()
    assert findings["cashbook_period_chain_invalid"] == {
        "count": 1, "sample_ids": [f"period:{bad_reopen.pk}"],
    }
    assert set(findings["cashbook_reversal_invalid"]["sample_ids"]) == {
        str(reversal.pk), str(replacement.pk),
    }


def test_refund_release_source_is_checked_in_both_directions():
    actor, _ = account("integrity-refund-source", MANAGE)
    _first, _second, _claim, _payment, allocation, refund = build_ledger(actor)
    wrong_source = AllocationRelease.objects.create(
        allocation=allocation, refund=refund, source="manual", reference="wrong",
        amount_cents=1, reason="Falsche Quelle", actor=actor,
    )
    findings = finance_integrity.scan()
    assert findings["invalid_refund_release_source"] == {
        "count": 1, "sample_ids": [wrong_source.pk],
    }


def _set_period_created_at(event, moment):
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE cashbook_cashperiodevent SET created_at = %s WHERE id = %s",
            (moment, event.pk),
        )


def test_cashbook_period_state_machine_accepts_reopen_before_later_close():
    actor, _client = account("integrity-period-valid-state", MANAGE)
    today = timezone.localdate()
    earlier, later = today.year - 1, today.year
    account_obj = CashAccount.objects.create(
        name="Perioden-Zustand gültig", kind="cash",
        opening_on=date(earlier, 1, 1), opening_cents=HISTORICAL_PERIOD_CENTS,
        opening_reference="Synthetisch", is_active=True, revision=0,
        submission_id=uuid4(), created_by=actor,
    )
    later_close = CashPeriodEvent.objects.create(
        account=account_obj, year=later, kind="close",
        balance_cents=HISTORICAL_PERIOD_CENTS, reason="Synthetisch",
        submission_id=uuid4(), actor=actor,
    )
    earlier_close = CashPeriodEvent.objects.create(
        account=account_obj, year=earlier, kind="close",
        balance_cents=HISTORICAL_PERIOD_CENTS, reason="Synthetisch",
        submission_id=uuid4(), actor=actor,
    )
    earlier_reopen = CashPeriodEvent.objects.create(
        account=account_obj, year=earlier, kind="reopen", reopens=earlier_close,
        reason="Synthetisch", submission_id=uuid4(), actor=actor,
    )
    base = timezone.now().replace(microsecond=0)
    _set_period_created_at(earlier_close, base - timedelta(hours=3))
    _set_period_created_at(earlier_reopen, base - timedelta(hours=2))
    _set_period_created_at(later_close, base - timedelta(hours=1))
    assert finance_integrity.scan() == {}


def test_cashbook_period_state_machine_rejects_early_reopen_after_later_close_even_if_later_reopens():
    actor, _client = account("integrity-period-invalid-state", MANAGE)
    today = timezone.localdate()
    earlier, later = today.year - 1, today.year
    account_obj = CashAccount.objects.create(
        name="Perioden-Zustand ungültig", kind="cash",
        opening_on=date(earlier, 1, 1), opening_cents=HISTORICAL_PERIOD_CENTS,
        opening_reference="Synthetisch", is_active=True, revision=0,
        submission_id=uuid4(), created_by=actor,
    )
    earlier_close = CashPeriodEvent.objects.create(
        account=account_obj, year=earlier, kind="close",
        balance_cents=HISTORICAL_PERIOD_CENTS, reason="Synthetisch",
        submission_id=uuid4(), actor=actor,
    )
    later_close = CashPeriodEvent.objects.create(
        account=account_obj, year=later, kind="close",
        balance_cents=HISTORICAL_PERIOD_CENTS, reason="Synthetisch",
        submission_id=uuid4(), actor=actor,
    )
    bad_reopen = CashPeriodEvent.objects.create(
        account=account_obj, year=earlier, kind="reopen", reopens=earlier_close,
        reason="Ungültig", submission_id=uuid4(), actor=actor,
    )
    later_reopen = CashPeriodEvent.objects.create(
        account=account_obj, year=later, kind="reopen", reopens=later_close,
        reason="Synthetisch", submission_id=uuid4(), actor=actor,
    )
    base = timezone.now().replace(microsecond=0)
    _set_period_created_at(earlier_close, base - timedelta(hours=4))
    _set_period_created_at(later_close, base - timedelta(hours=3))
    _set_period_created_at(bad_reopen, base - timedelta(hours=2))
    _set_period_created_at(later_reopen, base - timedelta(hours=1))
    findings = finance_integrity.scan()
    assert findings["cashbook_period_chain_invalid"] == {
        "count": 1, "sample_ids": [f"period:{bad_reopen.pk}"],
    }


def test_cashbook_period_state_machine_uses_id_tie_break_for_equal_timestamps():
    actor, _client = account("integrity-period-tiebreak", MANAGE)
    today = timezone.localdate()
    earlier, later = today.year - 1, today.year
    account_obj = CashAccount.objects.create(
        name="Perioden-Zeitgleichheit", kind="cash",
        opening_on=date(earlier, 1, 1), opening_cents=HISTORICAL_PERIOD_CENTS,
        opening_reference="Synthetisch", is_active=True, revision=0,
        submission_id=uuid4(), created_by=actor,
    )
    earlier_close = CashPeriodEvent.objects.create(
        account=account_obj, year=earlier, kind="close",
        balance_cents=HISTORICAL_PERIOD_CENTS, reason="Synthetisch",
        submission_id=uuid4(), actor=actor,
    )
    later_close = CashPeriodEvent.objects.create(
        account=account_obj, year=later, kind="close",
        balance_cents=HISTORICAL_PERIOD_CENTS, reason="Synthetisch",
        submission_id=uuid4(), actor=actor,
    )
    bad_reopen = CashPeriodEvent.objects.create(
        account=account_obj, year=earlier, kind="reopen", reopens=earlier_close,
        reason="Ungültig", submission_id=uuid4(), actor=actor,
    )
    moment = timezone.now().replace(microsecond=0)
    for event in (earlier_close, later_close, bad_reopen):
        _set_period_created_at(event, moment)
    findings = finance_integrity.scan()
    assert findings["cashbook_period_chain_invalid"] == {
        "count": 1, "sample_ids": [f"period:{bad_reopen.pk}"],
    }


def _insert_huge_json_evidence(actor, campaign):
    snapshot = {
        "members": 1, "colonies": 0, "missing_counts": 0,
        "groups": [_valid_evidence_group()],
    }
    raw = _raw_number_json(snapshot, "amount", EVIDENCE_AMOUNT_CENTS)
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO fees_associationevidence "
            "(campaign_id, kind, recipient, liability_recipient, reference, "
            "occurred_on, amount_cents, reason, submission_id, snapshot, "
            "actor_id, created_at) "
            "VALUES (%s, 'remittance', %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s) "
            "RETURNING id",
            (
                campaign.pk, "Imkerverband Rheinland", "Imkerverband Rheinland",
                "huge-json-evidence", timezone.localdate(), EVIDENCE_AMOUNT_CENTS,
                "Synthetisch", uuid4(), raw, actor.pk, timezone.now(),
            ),
        )
        return cursor.fetchone()[0]


@pytest.mark.django_db(transaction=True)
def test_huge_json_numbers_are_findings_without_scan_abort():
    actor = User.objects.create_user("integrity-huge-json@example.invalid")
    kind = MembershipType.objects.get_or_create(
        key="HUGE_JSON_TYPE", defaults={"name": "Huge JSON Prüftyp", "statutory_class": "ordinary"},
    )[0]
    type_version = MembershipTypeVersion.objects.create(
        membership_type=kind, local_fee_exempt=False,
    )
    schedule = FeeSchedule.objects.get_or_create(year=2027, version=1)[0]
    today = timezone.localdate()
    campaign = ColonyReportingYear.objects.create(
        year=2027, reference_date=date(2027, 1, 1), opens_on=date(2026, 12, 1),
        closes_on=date(2027, 1, 15), recorded_by=actor,
    )
    members = [
        Member.objects.create(
            member_number=f"HUGE-{index}", given_names="Huge", family_name=f"JSON {index}",
        )
        for index in range(2)
    ]
    receivables = [
        Receivable.objects.create(
            source="annual-fee", reference=f"{campaign.pk}:{member.pk}",
            member=member, amount_cents=SNAPSHOT_LINE_AMOUNT, currency="EUR",
            description="Synthetisch", due_on=today, actor=actor,
        )
        for member in members
    ]
    valid_line = _bad_snapshot_lines(1)[0]
    assessment = AnnualAssessment.objects.create(
        member=members[0], campaign=campaign, schedule=schedule, type_version=type_version,
        receivable=receivables[0], lines=[valid_line], amount_cents=SNAPSHOT_LINE_AMOUNT,
        due_on=today, actor=actor,
    )
    base_line = dict(valid_line)
    corrected_assessment = AnnualAssessment.objects.create(
        member=members[1], campaign=campaign, schedule=schedule, type_version=type_version,
        receivable=receivables[1], lines=[base_line], amount_cents=SNAPSHOT_LINE_AMOUNT,
        due_on=today, actor=actor,
    )
    report = ColonyCount.objects.create(member=members[1], reporting_year=campaign)
    revision = ColonyCountRevision.objects.create(
        report=report, number=1, count=1, reference_date=campaign.reference_date, author=actor,
    )
    correction = AnnualCorrection.objects.create(
        assessment=corrected_assessment, colony_revision=revision,
        receivable=receivables[1], lines=[base_line], previous_cents=SNAPSHOT_LINE_AMOUNT,
        amount_cents=SNAPSHOT_LINE_AMOUNT, delta_cents=0, reason="Synthetisch", actor=actor,
    )
    assessment_raw = _raw_number_json(
        [dict(valid_line, amount_cents=SNAPSHOT_LINE_AMOUNT)],
        "amount_cents", SNAPSHOT_LINE_AMOUNT,
    )
    correction_raw = _raw_number_json(
        [dict(base_line, amount_cents=SNAPSHOT_LINE_AMOUNT)],
        "amount_cents", SNAPSHOT_LINE_AMOUNT,
    )
    _update_assessment_lines_raw(assessment, assessment_raw)
    _update_correction_lines_raw(correction, correction_raw)
    evidence_id = _insert_huge_json_evidence(actor, campaign)
    findings = finance_integrity.scan()
    assert findings["invalid_assessment_snapshot"] == {
        "count": 1, "sample_ids": [assessment.pk],
    }
    assert findings["invalid_correction_snapshot"] == {
        "count": 1, "sample_ids": [correction.pk],
    }
    assert set(findings["association_projection_invalid"]["sample_ids"]) == {
        f"assessment:{assessment.pk}", f"assessment:{corrected_assessment.pk}",
    }
    assert findings["association_evidence_invalid"] == {
        "count": 1, "sample_ids": [evidence_id],
    }
    out = StringIO()
    with pytest.raises(CommandError):
        call_command("audit_finance_integrity", stdout=out)
    payload = json.loads(out.getvalue())
    assert payload["ok"] is False
    assert "invalid_assessment_snapshot" in payload["findings"]
    assert "invalid_correction_snapshot" in payload["findings"]
    assert "association_evidence_invalid" in payload["findings"]


def test_damaged_due_snapshot_without_evidence_does_not_trigger_paid_mismatch(annual_setup):
    actor, _client, schedule, campaign = annual_setup
    member, _own = member_for("integrity-due-only", campaign)
    assessment = _create_assessment_row(actor, campaign, schedule, member, timezone.localdate())
    line = dict(assessment.lines[0])
    del line["basis"]
    _update_assessment_lines(assessment, [line])
    findings = finance_integrity.scan()
    assert findings["invalid_assessment_snapshot"] == {
        "count": 1, "sample_ids": [assessment.pk],
    }
    assert findings["association_projection_invalid"] == {
        "count": 1, "sample_ids": [f"assessment:{assessment.pk}"],
    }
    assert "association_liability_invalid" not in findings


def test_association_ist_counter_check_detects_shared_adjustment_mutation(
    annual_setup, monkeypatch,
):
    actor, _client, _schedule, campaign = annual_setup
    evidence = AssociationEvidence.objects.create(
        campaign=campaign, kind="remittance", recipient="Imkerverband Rheinland",
        liability_recipient="Imkerverband Rheinland", reference="counter-check-base",
        occurred_on=timezone.localdate(), amount_cents=100, reason="Synthetisch",
        actor=actor, snapshot=VALID_EVIDENCE_SNAPSHOT,
    )
    AssociationEvidenceAdjustment.objects.create(
        evidence=evidence, submission_id=uuid4(), amount_delta_cents=25,
        occurred_on=timezone.localdate(), reference="counter-check-adj",
        reason="Synthetisch", actor=actor,
    )
    assert finance_integrity.scan() == {}
    lookup = finance_integrity._recipient_lookup()
    assert finance_integrity._db_remitted_rows(lookup, timezone.localdate()) == {
        campaign.pk: {"recipient:IVR": 125},
    }
    monkeypatch.setattr(finance_integrity, "_apply_adjustment_row", lambda *args: None)
    findings = finance_integrity.scan()
    assert findings["association_liability_invalid"] == {
        "count": 1, "sample_ids": [f"year:{campaign.pk}"],
    }


def test_association_ist_counter_check_detects_swapped_recipients_with_adjustments(
    annual_setup, monkeypatch,
):
    actor, _client, _schedule, campaign = annual_setup
    ivr = AssociationEvidence.objects.create(
        campaign=campaign, kind="remittance", recipient="Imkerverband Rheinland",
        liability_recipient="Imkerverband Rheinland", reference="counter-ivr",
        occurred_on=timezone.localdate(), amount_cents=100, reason="Synthetisch",
        actor=actor, snapshot=VALID_EVIDENCE_SNAPSHOT,
    )
    dib = AssociationEvidence.objects.create(
        campaign=campaign, kind="remittance", recipient="Deutscher Imkerbund",
        liability_recipient="Deutscher Imkerbund", reference="counter-dib",
        occurred_on=timezone.localdate(), amount_cents=200, reason="Synthetisch",
        actor=actor, snapshot=VALID_EVIDENCE_SNAPSHOT,
    )
    AssociationEvidenceAdjustment.objects.create(
        evidence=ivr, submission_id=uuid4(), amount_delta_cents=25,
        occurred_on=timezone.localdate(), reference="counter-ivr-adj",
        reason="Synthetisch", actor=actor,
    )
    AssociationEvidenceAdjustment.objects.create(
        evidence=dib, submission_id=uuid4(), amount_delta_cents=10,
        occurred_on=timezone.localdate(), reference="counter-dib-adj",
        reason="Synthetisch", actor=actor,
    )
    assert finance_integrity.scan() == {}
    real_scan = finance_integrity._scan_evidence_bases

    def swapped(lookup, remitted, evidence_invalid, today):
        valid = real_scan(lookup, remitted, evidence_invalid, today)
        group = remitted[campaign.pk]
        group["recipient:IVR"], group["recipient:DIB"] = (
            group.get("recipient:DIB", 0), group.get("recipient:IVR", 0),
        )
        return valid

    monkeypatch.setattr(finance_integrity, "_scan_evidence_bases", swapped)
    findings = finance_integrity.scan()
    assert findings["association_liability_invalid"] == {
        "count": 1, "sample_ids": [f"year:{campaign.pk}"],
    }


def test_valid_zero_remittance_survives_invalid_second_evidence_exclusion(annual_setup):
    actor, _client, _schedule, campaign = annual_setup
    today = timezone.localdate()
    valid = AssociationEvidence.objects.create(
        campaign=campaign, kind="remittance", recipient="Imkerverband Rheinland",
        liability_recipient="Imkerverband Rheinland", reference="zero-valid",
        occurred_on=today, amount_cents=100, reason="Synthetisch", actor=actor,
        snapshot=VALID_EVIDENCE_SNAPSHOT,
    )
    AssociationEvidenceAdjustment.objects.create(
        evidence=valid, submission_id=uuid4(), amount_delta_cents=-100,
        occurred_on=today, reference="zero-valid-adjustment",
        reason="Synthetisch", actor=actor,
    )
    invalid = AssociationEvidence.objects.create(
        campaign=campaign, kind="remittance", recipient="Imkerverband Rheinland",
        liability_recipient="Imkerverband Rheinland", reference="zero-invalid",
        occurred_on=today, amount_cents=100, reason="Synthetisch", actor=actor,
        snapshot=VALID_EVIDENCE_SNAPSHOT,
    )
    AssociationEvidenceAdjustment.objects.create(
        evidence=invalid, submission_id=uuid4(), amount_delta_cents=50,
        occurred_on=today + timedelta(days=1), reference="zero-invalid-adjustment",
        reason="Zukunftsnachtrag", actor=actor,
    )
    findings = finance_integrity.scan()
    assert findings["association_evidence_adjustment_invalid"] == {
        "count": 1, "sample_ids": [invalid.pk],
    }
    assert "association_liability_invalid" not in findings
    lookup = finance_integrity._recipient_lookup()
    assert finance_integrity._db_remitted_rows(lookup, today) == {
        campaign.pk: {"recipient:IVR": 0},
    }
