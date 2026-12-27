"""API and module-boundary regressions for the finance integrity facade."""
from payments import (
    finance_integrity,
    finance_integrity_annual,
    finance_integrity_association,
    finance_integrity_cashbook,
    finance_integrity_core,
    finance_integrity_ledger,
)

FACADE_SEAMS = (
    "_association_billed",
    "_scan_evidence_bases",
    "_apply_adjustment_row",
    "_scan_adjustment_rows",
    "_scan_adjustments",
    "_db_billed_rows",
    "_db_remitted_rows",
    "_association_liability_findings",
    "association_findings",
)


def test_finance_integrity_facade_reexports_public_api_and_seams():
    for name in (
        "scan",
        "ledger_violations",
        "cashbook_findings",
        "annual_findings",
        "association_findings",
        "SAMPLE_LIMIT",
        "MAX_CENTS",
        "BILLED_LINE_ROWS_SQL",
        "REMITTED_ROWS_SQL",
        "_recipient_lookup",
    ):
        assert hasattr(finance_integrity, name)
    assert finance_integrity.ledger_violations is finance_integrity_ledger.ledger_violations
    assert finance_integrity.cashbook_findings is finance_integrity_cashbook.cashbook_findings
    assert finance_integrity.annual_findings is finance_integrity_annual.annual_findings
    assert finance_integrity.SAMPLE_LIMIT == finance_integrity_core.SAMPLE_LIMIT == 25
    assert finance_integrity.MAX_CENTS == finance_integrity_core.MAX_CENTS
    assert finance_integrity.BILLED_LINE_ROWS_SQL is finance_integrity_association.BILLED_LINE_ROWS_SQL
    assert finance_integrity.REMITTED_ROWS_SQL is finance_integrity_association.REMITTED_ROWS_SQL
    assert finance_integrity._recipient_lookup is finance_integrity_association._recipient_lookup
    for name in FACADE_SEAMS:
        function = getattr(finance_integrity, name)
        assert function.__module__ == "payments.finance_integrity"
        assert function.__globals__ is vars(finance_integrity)


def test_finance_integrity_collector_keeps_bounded_samples():
    accumulator = finance_integrity._Accumulator()
    for value in range(finance_integrity.SAMPLE_LIMIT + 5):
        accumulator.add(value)
    findings = finance_integrity._Findings()
    accumulator.record(findings, "bounded")
    assert findings.items == {
        "bounded": {
            "count": finance_integrity.SAMPLE_LIMIT + 5,
            "sample_ids": list(range(finance_integrity.SAMPLE_LIMIT)),
        },
    }
