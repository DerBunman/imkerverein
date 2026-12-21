"""Opt-in synthetic finance integrity benchmark; not part of ordinary pytest/CI."""
import json
import os
import resource
import statistics
import time
import tracemalloc
from datetime import date, timedelta
from io import StringIO
from uuid import uuid4

import pytest
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from accounts.models import User
from cashbook.models import CashAccount, CashEntry, CashPeriodEvent, CashReconciliation
from fees.models import (
    AnnualAssessment,
    AnnualCorrection,
    AssociationEvidence,
    AssociationEvidenceAdjustment,
    FeeItem,
    FeeSchedule,
)
from members.models import (
    ColonyCount,
    ColonyCountRevision,
    ColonyReportingYear,
    Member,
    Membership,
    MembershipStatusPeriod,
    MembershipType,
    MembershipTypeVersion,
)
from payments import finance_integrity
from payments.models import (
    Allocation,
    AllocationRelease,
    Payment,
    Receivable,
    ReceivableAdjustment,
    Refund,
)

pytestmark = [
    pytest.mark.skipif(
        os.environ.get("IMKERVEREIN_BENCHMARK") != "1",
        reason="Opt-in finance integrity benchmark",
    ),
]

BENCHMARK_MEMBERS = 1200
BENCHMARK_YEARS = (2024, 2025, 2026)
BENCHMARK_CORRECTION_EVERY = 10
BENCHMARK_REFUND_EVERY = 20
BENCHMARK_EVIDENCE_PER_YEAR = 120
BENCHMARK_ADJUSTMENTS_PER_EVIDENCE = 4
BENCHMARK_REPORT_EVIDENCE_PER_YEAR = 4
BENCHMARK_CASH_ACCOUNTS = 4
BENCHMARK_ENTRIES_PER_ACCOUNT = 300
BENCHMARK_SAMPLES = 3
BASE_COLONY_COUNT = 10
CORRECTED_COLONY_COUNT = 15
BASE_TOTAL_CENTS = 6288
CORRECTED_TOTAL_CENTS = 7168
CORRECTION_DELTA_CENTS = 880
PAYMENT_CENTS = BASE_TOTAL_CENTS
REFUND_CENTS = 500
CASH_OPENING_CENTS = 1_000_000
CASH_ENTRY_CENTS = 500


def _line(item, label, recipient, spec):
    basis, annual, per_colony, count, amount = spec
    return {
        "item": item.pk,
        "label": label,
        "recipient": recipient,
        "basis": basis,
        "amount_cents": amount,
        "annual_cents": annual,
        "per_colony_cents": per_colony,
        "colony_count": count,
        "required": True,
    }


def _assessment_lines(items, count):
    return [
        _line(items["LOCAL_CLUB"], "Ortsvereinsbeitrag", "Imkerverein Brohltal",
              ("annual", 1200, None, count, 1200)),
        _line(items["IVR"], "IVR-Mitgliedsbeitrag", "Imkerverband Rheinland",
              ("annual", 2750, None, count, 2750)),
        _line(items["DIB"], "DIB-Mitgliedsbeitrag", "Deutscher Imkerbund",
              ("annual", 358, None, count, 358)),
        _line(items["LEGAL_PROTECTION"], "Rechtsschutzversicherung", "Versicherung via IVR",
              ("annual", 220, None, count, 220)),
        _line(items["IGV"], "Imkerglobalversicherung", "Versicherung via IVR",
              ("per_colony", None, 150, count, 150 * count)),
        _line(items["DIB_ADVERTISING"], "DIB-Werbebeitrag", "Deutscher Imkerbund",
              ("per_colony", None, 26, count, 26 * count)),
    ]


def _snapshot(member_count):
    colonies = member_count * BASE_COLONY_COUNT
    groups = []
    specs = (
        ("Imkerverband Rheinland", (
            ("IVR", "IVR-Mitgliedsbeitrag", 2750 * member_count),
            ("IGV", "Imkerglobalversicherung", 1500 * member_count),
        )),
        ("Deutscher Imkerbund", (
            ("DIB", "DIB-Mitgliedsbeitrag", 358 * member_count),
            ("DIB_ADVERTISING", "DIB-Werbebeitrag", 260 * member_count),
        )),
        ("Versicherung via IVR", (
            ("LEGAL_PROTECTION", "Rechtsschutzversicherung", 220 * member_count),
        )),
        ("Imkerverein Brohltal", (
            ("LOCAL_CLUB", "Ortsvereinsbeitrag", 1200 * member_count),
        )),
    )
    for recipient, item_specs in specs:
        items = [
            {
                "label": label, "key": f"bench-{key}",
                "amount": amount, "members": member_count,
                "colonies": colonies, "total": "Synthetisch",
            }
            for key, label, amount in item_specs
        ]
        groups.append({
            "recipient": recipient, "cents": sum(item["amount"] for item in items),
            "total": "Synthetisch", "items": items,
        })
    return {
        "members": member_count, "colonies": colonies, "missing_counts": 0,
        "groups": groups,
    }


def _seed_members(actor, count):
    ordinary = MembershipType.objects.get(key="ORDINARY")
    members = Member.objects.bulk_create([
        Member(
            member_number=f"BENCH-{index:05d}", given_names="Demo",
            family_name=f"Bench {index:05d}", person_kind="adult",
            contact_email=f"bench-{index}@example.invalid",
        )
        for index in range(count)
    ])
    start = date(BENCHMARK_YEARS[0], 1, 1)
    Membership.objects.bulk_create([
        Membership(member=member, membership_type=ordinary, valid_from=start, recorded_by=actor)
        for member in members
    ])
    MembershipStatusPeriod.objects.bulk_create([
        MembershipStatusPeriod(member=member, status="active", valid_from=start, recorded_by=actor)
        for member in members
    ])
    return members


def _seed_campaigns(actor):
    return [
        ColonyReportingYear.objects.create(
            year=year, reference_date=date(year, 1, 1), opens_on=date(year, 1, 1),
            closes_on=date(year, 12, 31), recorded_by=actor,
        )
        for year in BENCHMARK_YEARS
    ]


def _seed_annual(actor, members, campaigns):
    items = {
        key: FeeItem.objects.get(key=key)
        for key in (
            "LOCAL_CLUB", "IVR", "DIB", "LEGAL_PROTECTION", "IGV", "DIB_ADVERTISING",
        )
    }
    ordinary = MembershipType.objects.get(key="ORDINARY")
    schedule = FeeSchedule.objects.get(year=2027, version=1)
    type_version = MembershipTypeVersion.objects.filter(
        membership_type=ordinary,
    ).order_by("pk").first()
    if type_version is None:
        type_version = MembershipTypeVersion.objects.create(
            membership_type=ordinary, local_fee_exempt=False,
        )
    base_lines = _assessment_lines(items, BASE_COLONY_COUNT)
    corrected_lines = _assessment_lines(items, CORRECTED_COLONY_COUNT)
    receivables = [
        Receivable(
            source="annual-fee", reference=f"{campaign.pk}:{member.pk}",
            member=member, amount_cents=BASE_TOTAL_CENTS,
            description="Benchmark-Jahresbeitrag",
            due_on=date(campaign.pk, 2, 1), actor=actor,
        )
        for member in members for campaign in campaigns
    ]
    Receivable.objects.bulk_create(receivables)
    receivable_map = {
        (row.member_id, row.reference): row for row in receivables
    }
    assessments = [
        AnnualAssessment(
            member=member, campaign=campaign, schedule=schedule,
            type_version=type_version, colony_revision=None, selection=None,
            receivable=receivable_map[(member.pk, f"{campaign.pk}:{member.pk}")],
            lines=base_lines, amount_cents=BASE_TOTAL_CENTS,
            due_on=date(campaign.pk, 2, 1), actor=actor,
        )
        for member in members for campaign in campaigns
    ]
    AnnualAssessment.objects.bulk_create(assessments)
    assessment_map = {
        (row.member_id, row.campaign_id): row for row in assessments
    }
    correction_pairs = [
        (member, campaign, assessment_map[(member.pk, campaign.pk)])
        for member_index, member in enumerate(members)
        if member_index % BENCHMARK_CORRECTION_EVERY == 0
        for campaign in campaigns
    ]
    reports = ColonyCount.objects.bulk_create([
        ColonyCount(member=member, reporting_year=campaign)
        for member, campaign, _assessment in correction_pairs
    ])
    revisions = ColonyCountRevision.objects.bulk_create([
        ColonyCountRevision(
            report=report, number=1, count=CORRECTED_COLONY_COUNT,
            reference_date=date(campaign.pk, 1, 1), author=actor,
            reason="Benchmark-Korrektur",
        )
        for report, (_member, campaign, _assessment) in zip(
            reports, correction_pairs, strict=True,
        )
    ])
    for report, revision in zip(reports, revisions, strict=True):
        ColonyCount.objects.filter(pk=report.pk).update(current_revision=revision)
    adjustments = [
        ReceivableAdjustment(
            source="annual-correction",
            reference=f"{assessment.pk}:{revision.pk}",
            receivable=assessment.receivable, delta_cents=CORRECTION_DELTA_CENTS,
            reason="Benchmark-Korrektur", actor=actor,
        )
        for (_member, _campaign, assessment), revision in zip(
            correction_pairs, revisions, strict=True,
        )
    ]
    ReceivableAdjustment.objects.bulk_create(adjustments)
    corrections = [
        AnnualCorrection(
            assessment=assessment, colony_revision=revision, selection=None,
            receivable=assessment.receivable, adjustment=adjustment,
            lines=corrected_lines, previous_cents=BASE_TOTAL_CENTS,
            amount_cents=CORRECTED_TOTAL_CENTS, delta_cents=CORRECTION_DELTA_CENTS,
            reason="Benchmark-Korrektur", actor=actor,
        )
        for (_member, _campaign, assessment), revision, adjustment in zip(
            correction_pairs, revisions, adjustments, strict=True,
        )
    ]
    AnnualCorrection.objects.bulk_create(corrections)
    return assessments, corrections


def _seed_ledger(actor, members, campaigns):
    first_year = BENCHMARK_YEARS[0]
    payments = Payment.objects.bulk_create([
        Payment(
            source="benchmark", reference=f"payment-{member.pk}",
            member=member, amount_cents=PAYMENT_CENTS, donation_cents=0,
            received_on=date(first_year, 2, 1), method="bank",
            reason="Benchmark-Zahlung", actor=actor,
        )
        for member in members
    ])
    receivables = {
        row.member_id: row for row in Receivable.objects.filter(
            source="annual-fee", reference__startswith=f"{first_year}:",
        )
    }
    allocations = Allocation.objects.bulk_create([
        Allocation(
            source="benchmark", reference=f"allocation-{payment.pk}",
            payment=payment, receivable=receivables[payment.member_id],
            amount_cents=PAYMENT_CENTS, reason="Benchmark-Zuordnung", actor=actor,
        )
        for payment in payments
    ])
    refund_pairs = [
        (payment, allocation)
        for index, (payment, allocation) in enumerate(zip(payments, allocations, strict=True))
        if index % BENCHMARK_REFUND_EVERY == 0
    ]
    refunds = Refund.objects.bulk_create([
        Refund(
            source="benchmark", reference=f"refund-{payment.pk}", payment=payment,
            amount_cents=REFUND_CENTS, donation_cents=0, kind="reversal",
            occurred_on=date(first_year, 6, 1), reason="Benchmark-Rückbuchung", actor=actor,
        )
        for payment, _allocation in refund_pairs
    ])
    AllocationRelease.objects.bulk_create([
        AllocationRelease(
            allocation=allocation, refund=refund, source=f"refund:{refund.pk}",
            reference=str(allocation.pk), amount_cents=REFUND_CENTS,
            reason="Benchmark-Freigabe", actor=actor,
        )
        for (payment, allocation), refund in zip(refund_pairs, refunds, strict=True)
    ])


def _seed_cashbook(actor):
    accounts = CashAccount.objects.bulk_create([
        CashAccount(
            name=f"Benchmark-Kasse {index}", kind="bank" if index % 2 == 0 else "cash",
            description="Synthetisch", opening_on=date(BENCHMARK_YEARS[0], 1, 1),
            opening_cents=CASH_OPENING_CENTS, opening_reference="Synthetisch",
            submission_id=uuid4(), created_by=actor,
        )
        for index in range(BENCHMARK_CASH_ACCOUNTS)
    ])
    entries = []
    opening = date(BENCHMARK_YEARS[0], 1, 2)
    for account_index, account in enumerate(accounts):
        for index in range(BENCHMARK_ENTRIES_PER_ACCOUNT):
            direction = "in" if index % 2 == 0 else "out"
            entries.append(CashEntry(
                account=account, booking_date=opening + timedelta(days=index * 3),
                amount_cents=CASH_ENTRY_CENTS, direction=direction,
                category="income" if direction == "in" else "expense",
                voucher_number=f"BENCH-{account_index}-{index:05d}",
                purpose="Synthetische Benchmark-Buchung", submission_id=uuid4(), actor=actor,
            ))
    CashEntry.objects.bulk_create(entries)
    by_account = {}
    for entry in entries:
        by_account.setdefault(entry.account_id, []).append(entry)
    period_events = []
    reconciliations = []
    for account in accounts:
        account_entries = by_account[account.pk]
        for year in BENCHMARK_YEARS:
            end = date(year, 12, 31)
            balance = CASH_OPENING_CENTS + sum(
                entry.amount_cents if entry.direction == "in" else -entry.amount_cents
                for entry in account_entries if entry.booking_date <= end
            )
            period_events.append(CashPeriodEvent(
                account=account, year=year, kind="close", balance_cents=balance,
                reason="Benchmark-Abschluss", submission_id=uuid4(), actor=actor,
            ))
        for year, month in ((2024, 6), (2024, 12), (2025, 6), (2025, 12), (2026, 6)):
            as_of = date(year, month, 28)
            balance = CASH_OPENING_CENTS + sum(
                entry.amount_cents if entry.direction == "in" else -entry.amount_cents
                for entry in account_entries if entry.booking_date <= as_of
            )
            reconciliations.append(CashReconciliation(
                account=account, as_of_date=as_of, book_balance_cents=balance,
                actual_balance_cents=balance, difference_cents=0,
                note="Synthetischer Benchmark-Abgleich", submission_id=uuid4(), actor=actor,
            ))
    CashPeriodEvent.objects.bulk_create(period_events)
    CashReconciliation.objects.bulk_create(reconciliations)


def _seed_association(actor, campaigns, members_count):
    snapshot = _snapshot(members_count)
    evidence_rows = []
    for campaign in campaigns:
        evidence_rows.extend(
            AssociationEvidence(
                campaign=campaign, kind="remittance" if index % 4 else "invoice",
                recipient="Imkerverband Rheinland" if index % 2 == 0 else "Deutscher Imkerbund",
                liability_recipient=(
                    "Imkerverband Rheinland" if index % 2 == 0 else "Deutscher Imkerbund"
                ),
                reference=f"bench-evidence-{campaign.pk}-{index}",
                occurred_on=date(campaign.pk, 1, 15), amount_cents=1000 + index,
                reason="Benchmark-Nachweis", submission_id=uuid4(),
                snapshot=snapshot, actor=actor,
            )
            for index in range(BENCHMARK_EVIDENCE_PER_YEAR)
        )
        evidence_rows.extend(
            AssociationEvidence(
                campaign=campaign, kind="report", recipient="Imkerverband Rheinland",
                liability_recipient="Imkerverband Rheinland",
                reference=f"bench-report-{campaign.pk}-{index}",
                occurred_on=date(campaign.pk, 1, 10), amount_cents=None,
                reason="Benchmark-Meldung", submission_id=uuid4(),
                snapshot=snapshot, actor=actor,
            )
            for index in range(BENCHMARK_REPORT_EVIDENCE_PER_YEAR)
        )
    AssociationEvidence.objects.bulk_create(evidence_rows)
    adjustments = [
        AssociationEvidenceAdjustment(
            evidence=evidence, submission_id=uuid4(),
            amount_delta_cents=10 if index % 2 == 0 else -5,
            occurred_on=date(evidence.campaign_id, 2, 1 + index),
            reference=f"bench-adjust-{evidence.pk}-{index}",
            reason="Benchmark-Korrektur", actor=actor,
        )
        for evidence in evidence_rows if evidence.kind != "report"
        for index in range(BENCHMARK_ADJUSTMENTS_PER_EVIDENCE)
    ]
    AssociationEvidenceAdjustment.objects.bulk_create(adjustments)


def _seed_dataset(actor):
    members = _seed_members(actor, BENCHMARK_MEMBERS)
    campaigns = _seed_campaigns(actor)
    _seed_annual(actor, members, campaigns)
    _seed_ledger(actor, members, campaigns)
    _seed_cashbook(actor)
    _seed_association(actor, campaigns, len(members))
    return members, campaigns


@pytest.mark.django_db(transaction=True)
def test_finance_integrity_benchmark_scan_and_command():
    actor = User.objects.create_user("benchmark-finance@example.invalid")
    members, campaigns = _seed_dataset(actor)
    counts = {
        "members": len(members), "campaigns": len(campaigns),
        "assessments": AnnualAssessment.objects.count(),
        "corrections": AnnualCorrection.objects.count(),
        "receivables": Receivable.objects.count(),
        "payments": Payment.objects.count(),
        "allocations": Allocation.objects.count(),
        "cash_entries": CashEntry.objects.count(),
        "evidence": AssociationEvidence.objects.count(),
        "evidence_adjustments": AssociationEvidenceAdjustment.objects.count(),
    }
    assert finance_integrity.scan() == {}
    scan_ms = []
    scan_queries = 0
    rss_before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    for _ in range(BENCHMARK_SAMPLES):
        with CaptureQueriesContext(connection) as queries:
            started = time.perf_counter()
            findings = finance_integrity.scan()
            scan_ms.append((time.perf_counter() - started) * 1000)
        assert findings == {}
        scan_queries = max(scan_queries, len(queries))
    out = StringIO()
    with CaptureQueriesContext(connection) as command_queries:
        started = time.perf_counter()
        call_command("audit_finance_integrity", stdout=out)
        command_ms = (time.perf_counter() - started) * 1000
    payload = json.loads(out.getvalue())
    assert payload == {"ok": True, "findings": {}}
    rss_peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    tracemalloc.start()
    assert finance_integrity.scan() == {}
    traced_current, traced_peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    print(json.dumps({
        **counts,
        "scan_queries": scan_queries,
        "command_queries": len(command_queries),
        "scan_ms_median": round(statistics.median(scan_ms), 2),
        "scan_ms_samples": [round(value, 2) for value in scan_ms],
        "command_ms": round(command_ms, 2),
        "rss_before_scan_kib": rss_before,
        "rss_peak_kib": rss_peak,
        "tracemalloc_current_kib": round(traced_current / 1024, 2),
        "tracemalloc_peak_kib": round(traced_peak / 1024, 2),
        "test_time": timezone.now().isoformat(),
    }, sort_keys=True))
