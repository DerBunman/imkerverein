"""Domain-spanning read-only finance integrity diagnostics (#182).

This scanner combines the existing ledger checks with independent invariants for
the manual cash book, annual assessments/corrections and association evidence.
It never repairs data, never writes and never returns names, notes, references
or free text: only stable finding codes, exact counts and at most 25 synthetic
identifiers per code. Operators should run it on a read-only consistent
snapshot (see ``audit_finance_integrity``).
"""
import hashlib
import json
from datetime import date

from django.db import connection
from django.db.models import CharField, Exists, F, OuterRef, Q, Subquery, Sum, TextField, Value
from django.db.models.functions import Cast, Concat
from django.utils import timezone
from psycopg import sql as psycopg_sql

from cashbook.models import CashPeriodEvent
from fees.models import (
    AnnualAssessment,
    AnnualCorrection,
    AssociationEvidence,
    AssociationEvidenceAdjustment,
    FeeItem,
    FeeRecipient,
)

from . import balances, integrity, ledger
from .models import (
    AllocationRelease,
    Payment,
    PaymentMemberCorrection,
    Receivable,
    ReceivableAdjustment,
)

SAMPLE_LIMIT = integrity.SAMPLE_LIMIT
MAX_CENTS = ledger.MAX_CENTS
MAX_RATE_CENTS = 1_000_000_000
MAX_REBATE_CENTS = 1_000_000_000
VALID_SNAPSHOT_BASES = frozenset({"annual", "per_colony", "both"})
SNAPSHOT_LINE_KEYS = frozenset({
    "item", "label", "recipient", "basis", "amount_cents", "required",
    "annual_cents", "per_colony_cents", "colony_count",
})
SNAPSHOT_LINE_OPTIONAL_KEYS = frozenset({
    "rate", "membership_type_id", "membership_type_name", "district_rebate_cents",
})
EVIDENCE_SNAPSHOT_KEYS = frozenset({"members", "colonies", "missing_counts", "groups"})
EVIDENCE_GROUP_KEYS = frozenset({"recipient", "cents", "total", "items"})
EVIDENCE_ITEM_KEYS = frozenset({"label", "amount", "members", "colonies", "total"})
EVIDENCE_ITEM_OPTIONAL_KEYS = frozenset({"key"})
MAX_JSON_NUMBER_CHARS = 64


class _UnsafeJSONNumber(ValueError):
    """Reject oversized JSON numeric tokens before Python integer conversion."""


def _safe_json_int(token):
    if len(token) > MAX_JSON_NUMBER_CHARS:
        raise _UnsafeJSONNumber
    return int(token)


def _safe_json_float(token):
    if len(token) > MAX_JSON_NUMBER_CHARS:
        raise _UnsafeJSONNumber
    return float(token)


def _decode_json_text(value):
    """Decode JSONB fetched as text without crashing on huge numeric literals."""
    if not isinstance(value, str):
        return None
    try:
        return json.loads(
            value, parse_int=_safe_json_int, parse_float=_safe_json_float,
        )
    except (_UnsafeJSONNumber, ValueError, TypeError, RecursionError, OverflowError):
        return None


def _safe_id(value):
    if isinstance(value, (str, int)) and not isinstance(value, bool):
        return value
    return str(value)


class _Accumulator:
    def __init__(self):
        self.count = 0
        self.samples = []

    def add(self, value):
        self.count += 1
        if len(self.samples) < SAMPLE_LIMIT:
            self.samples.append(value)

    def record(self, findings, code):
        findings.record(code, self.count, self.samples)


class _Findings:
    """Collect exact counts and bounded, deterministic sample identifiers."""

    def __init__(self):
        self.items = {}

    def record(self, code, count, samples):
        if count:
            self.items[code] = {
                "count": count,
                "sample_ids": [_safe_id(value) for value in samples[:SAMPLE_LIMIT]],
            }

    def add_queryset(self, code, queryset):
        ordered = queryset.order_by("pk")
        count = ordered.count()
        if not count:
            return
        samples = list(ordered.values_list("pk", flat=True)[:SAMPLE_LIMIT])
        self.record(code, count, samples)

    def add_sql(self, code, sql, params=()):
        # The SQL fragments are module constants only. psycopg's composable SQL
        # keeps them out of string-format SQL construction.
        violation_sql = psycopg_sql.SQL("({}) AS violations").format(psycopg_sql.SQL(sql))
        with connection.cursor() as cursor:
            cursor.execute(
                psycopg_sql.SQL("SELECT COUNT(*) FROM {}").format(violation_sql),
                params or None,
            )
            count = cursor.fetchone()[0]
            samples = []
            if count:
                cursor.execute(
                    psycopg_sql.SQL(
                        "SELECT violation_id FROM {} ORDER BY violation_id LIMIT %s",
                    ).format(violation_sql),
                    (*params, SAMPLE_LIMIT),
                )
                samples = [row[0] for row in cursor.fetchall()]
        self.record(code, count, samples)


# ---------------------------------------------------------------------------
# Ledger


def _invalid_refund_release_source():
    reserved = Q(source__startswith="refund:")
    expected_source = Concat(Value("refund:"), Cast("refund_id", CharField()))
    return AllocationRelease.objects.filter(
        reserved & (
            Q(refund__isnull=True)
            | ~Q(source=expected_source)
            | ~Q(reference=Cast("allocation_id", CharField()))
        )
        | Q(refund__isnull=False) & ~Q(source=expected_source),
    )


def ledger_violations():
    """Reuse the ten established ledger classes plus additional conservation checks."""
    result = dict(integrity.violations())
    payments = balances.payment_rows(Payment.objects.all())
    result["payment_balance_out_of_range"] = payments.filter(
        Q(credit_cents__gt=F("amount_cents")) | Q(credit_cents__gt=MAX_CENTS),
    )
    result["nonmember_payment_credit"] = payments.filter(member__isnull=True).exclude(
        credit_cents=0,
    )
    result["invalid_refund_release_source"] = _invalid_refund_release_source()
    result["invalid_member_correction"] = PaymentMemberCorrection.objects.filter(
        ~Q(payment__method__in=["bank", "cash"]) | Q(payment__donation_cents__gt=0),
    )
    return result


# ---------------------------------------------------------------------------
# Cash book

CASHBOOK_TRANSFER_INVALID = """
SELECT t.id::text AS violation_id
FROM cashbook_cashtransfer t
WHERE
    (SELECT count(*) FROM cashbook_cashentry e WHERE e.transfer_id = t.id) <> 2
    OR NOT EXISTS (
        SELECT 1 FROM cashbook_cashentry e
        WHERE e.transfer_id = t.id
          AND e.account_id = t.from_account_id
          AND e.direction = 'out'
          AND e.category = 'transfer'
          AND e.amount_cents = t.amount_cents
          AND e.booking_date = t.booking_date
    )
    OR NOT EXISTS (
        SELECT 1 FROM cashbook_cashentry e
        WHERE e.transfer_id = t.id
          AND e.account_id = t.to_account_id
          AND e.direction = 'in'
          AND e.category = 'transfer'
          AND e.amount_cents = t.amount_cents
          AND e.booking_date = t.booking_date
    )
    OR (
        t.reversal_of_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM cashbook_cashtransfer original
            WHERE original.id = t.reversal_of_id
              AND original.from_account_id = t.to_account_id
              AND original.to_account_id = t.from_account_id
              AND original.amount_cents = t.amount_cents
              AND original.reversal_of_id IS NULL
              AND t.booking_date >= original.booking_date
        )
    )
"""

CASHBOOK_TRANSFER_NEUTRALITY = """
SELECT 'all'::text AS violation_id
WHERE (
    SELECT COALESCE(SUM(CASE WHEN direction = 'in' THEN amount_cents ELSE -amount_cents END), 0)
    FROM cashbook_cashentry
    WHERE category = 'transfer'
) <> 0
"""

CASHBOOK_ENTRY_DATE_INVALID = """
SELECT e.id::text AS violation_id
FROM cashbook_cashentry e
JOIN cashbook_cashaccount a ON a.id = e.account_id
WHERE e.booking_date < a.opening_on OR e.booking_date > %s
"""

CASHBOOK_CHRONOLOGY_INVALID = """
WITH daily AS (
    SELECT e.account_id,
           e.booking_date,
           a.opening_cents,
           SUM(CASE WHEN e.direction = 'in' THEN e.amount_cents ELSE 0 END) AS incoming,
           SUM(CASE WHEN e.direction = 'out' THEN e.amount_cents ELSE 0 END) AS outgoing
    FROM cashbook_cashentry e
    JOIN cashbook_cashaccount a ON a.id = e.account_id
    GROUP BY e.account_id, e.booking_date, a.opening_cents
),
running AS (
    SELECT account_id,
           booking_date,
           opening_cents,
           opening_cents
             + COALESCE(SUM(incoming - outgoing) OVER (
                   PARTITION BY account_id ORDER BY booking_date
                   ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING
               ), 0) AS before_cents,
           incoming,
           outgoing
    FROM daily
)
SELECT (account_id::text || ':' || booking_date::text) AS violation_id
FROM running
WHERE opening_cents < 0
   OR opening_cents > %s
   OR before_cents + incoming > %s
   OR before_cents + incoming - outgoing < 0
   OR before_cents + incoming - outgoing > %s
"""

CASHBOOK_PERIOD_CLOSE_INVALID = """
SELECT ('period:' || ev.id::text) AS violation_id
FROM cashbook_cashperiodevent ev
JOIN cashbook_cashaccount a ON a.id = ev.account_id
WHERE ev.kind = 'close'
  AND ev.balance_cents IS DISTINCT FROM (
      a.opening_cents + COALESCE((
          SELECT SUM(CASE WHEN e.direction = 'in' THEN e.amount_cents ELSE -e.amount_cents END)
          FROM cashbook_cashentry e
          WHERE e.account_id = ev.account_id
            AND e.booking_date <= make_date(ev.year, 12, 31)
            AND e.created_at <= ev.created_at
      ), 0)
  )
"""

CASHBOOK_CLOSED_PERIOD_LATE_ENTRY = """
SELECT e.id::text AS violation_id
FROM cashbook_cashentry e
WHERE EXISTS (
    SELECT 1 FROM cashbook_cashperiodevent closed
    WHERE closed.account_id = e.account_id
      AND closed.kind = 'close'
      AND closed.year >= EXTRACT(YEAR FROM e.booking_date)::int
      AND closed.created_at < e.created_at
      AND NOT EXISTS (
          SELECT 1 FROM cashbook_cashperiodevent reopened
          WHERE reopened.account_id = closed.account_id
            AND reopened.year = closed.year
            AND reopened.kind = 'reopen'
            AND reopened.reopens_id = closed.id
            AND reopened.created_at <= e.created_at
      )
)
"""

CASHBOOK_RECONCILIATION_INVALID = """
SELECT r.id::text AS violation_id
FROM cashbook_cashreconciliation r
JOIN cashbook_cashaccount a ON a.id = r.account_id
WHERE r.difference_cents <> r.actual_balance_cents - r.book_balance_cents
   OR r.as_of_date < a.opening_on
   OR r.as_of_date > %s
   OR r.book_balance_cents <> (
       a.opening_cents + COALESCE((
           SELECT SUM(CASE WHEN e.direction = 'in' THEN e.amount_cents ELSE -e.amount_cents END)
           FROM cashbook_cashentry e
           WHERE e.account_id = r.account_id
             AND e.booking_date <= r.as_of_date
             AND e.created_at <= r.created_at
       ), 0)
   )
"""

CASHBOOK_LEDGER_LINK_INVALID = """
SELECT l.id::text AS violation_id
FROM cashbook_cashledgerlink l
JOIN cashbook_cashentry e ON e.id = l.entry_id
LEFT JOIN payments_payment p ON p.id = l.payment_id
LEFT JOIN payments_refund r ON r.id = l.refund_id
LEFT JOIN payments_payment rp ON rp.id = r.payment_id
WHERE
    (l.payment_id IS NOT NULL AND l.refund_id IS NOT NULL)
    OR (l.payment_id IS NULL AND l.refund_id IS NULL)
    OR (
        l.payment_id IS NOT NULL AND (
            p.id IS NULL
            OR e.category <> 'ledger_payment'
            OR e.direction <> 'in'
            OR e.payment_id IS DISTINCT FROM p.id
            OR e.refund_id IS NOT NULL
            OR e.amount_cents <> p.amount_cents
            OR p.method NOT IN ('bank', 'cash')
        )
    )
    OR (
        l.refund_id IS NOT NULL AND (
            r.id IS NULL OR rp.id IS NULL
            OR e.category <> 'ledger_refund'
            OR e.direction <> 'out'
            OR e.refund_id IS DISTINCT FROM r.id
            OR e.payment_id IS NOT NULL
            OR e.amount_cents <> r.amount_cents
            OR rp.method NOT IN ('bank', 'cash')
        )
    )
    OR (
        l.released_by_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM cashbook_cashentry rev
            WHERE rev.id = l.released_by_id
              AND rev.reversal_of_id = e.id
              AND rev.account_id = e.account_id
              AND rev.amount_cents = e.amount_cents
              AND rev.direction <> e.direction
              AND rev.category = 'reversal'
        )
    )
    OR (
        l.released_by_id IS NULL AND EXISTS (
            SELECT 1 FROM cashbook_cashentry rev
            WHERE rev.reversal_of_id = e.id
        )
    )
    OR (
        l.released_by_id IS NULL AND l.payment_id IS NOT NULL AND EXISTS (
            SELECT 1 FROM cashbook_cashledgerlink other
            WHERE other.payment_id = l.payment_id
              AND other.released_by_id IS NULL
              AND other.id <> l.id
        )
    )
    OR (
        l.released_by_id IS NULL AND l.refund_id IS NOT NULL AND EXISTS (
            SELECT 1 FROM cashbook_cashledgerlink other
            WHERE other.refund_id = l.refund_id
              AND other.released_by_id IS NULL
              AND other.id <> l.id
        )
    )
    OR EXISTS (
        SELECT 1
        FROM cashbook_cashledgerlink previous
        JOIN cashbook_cashentry reversal ON reversal.id = previous.released_by_id
        WHERE previous.id <> l.id
          AND previous.released_by_id IS NOT NULL
          AND (
              previous.created_at < l.created_at
              OR (previous.created_at = l.created_at AND previous.id < l.id)
          )
          AND (
              (l.payment_id IS NOT NULL AND previous.payment_id = l.payment_id)
              OR (l.refund_id IS NOT NULL AND previous.refund_id = l.refund_id)
          )
          AND e.booking_date < reversal.booking_date
    )
"""

CASHBOOK_LEDGER_ENTRY_UNLINKED = """
SELECT e.id::text AS violation_id
FROM cashbook_cashentry e
WHERE (
    e.category IN ('ledger_payment', 'ledger_refund')
    OR e.payment_id IS NOT NULL
    OR e.refund_id IS NOT NULL
)
AND (
    SELECT count(*) FROM cashbook_cashledgerlink l WHERE l.entry_id = e.id
) <> 1
"""

CASHBOOK_REVERSAL_INVALID = """
SELECT e.id::text AS violation_id
FROM cashbook_cashentry e
JOIN cashbook_cashentry original ON original.id = e.reversal_of_id
WHERE e.category = 'reversal' AND (
    original.account_id <> e.account_id
    OR original.amount_cents <> e.amount_cents
    OR original.direction = e.direction
    OR e.booking_date < original.booking_date
    OR original.category IN ('transfer', 'reversal')
    OR EXISTS (
        SELECT 1 FROM cashbook_cashentry replacement
        WHERE replacement.corrects_id = original.id
          AND (
              replacement.account_id <> e.account_id
              OR replacement.booking_date <> e.booking_date
              OR replacement.category NOT IN ('income', 'expense')
              OR replacement.reason <> e.reason
          )
    )
)
UNION
SELECT e.id::text AS violation_id
FROM cashbook_cashentry e
JOIN cashbook_cashentry original ON original.id = e.corrects_id
WHERE e.corrects_id IS NOT NULL AND e.category <> 'reversal' AND (
    original.account_id <> e.account_id
    OR original.category NOT IN ('income', 'expense')
    OR e.booking_date < original.booking_date
    OR NOT EXISTS (
        SELECT 1 FROM cashbook_cashentry rev
        WHERE rev.reversal_of_id = original.id
          AND rev.category = 'reversal'
          AND rev.account_id = original.account_id
          AND rev.amount_cents = original.amount_cents
          AND rev.direction <> original.direction
          AND rev.booking_date = e.booking_date
          AND rev.reason = e.reason
    )
)
"""

CASHBOOK_INVALID_STATE = """
SELECT ('entry:' || id::text) AS violation_id
FROM cashbook_cashentry
WHERE direction NOT IN ('in', 'out')
   OR category NOT IN ('income', 'expense', 'transfer', 'ledger_payment', 'ledger_refund', 'reversal')
   OR amount_cents < 1 OR amount_cents > %s
UNION
SELECT ('account:' || id::text)
FROM cashbook_cashaccount
WHERE kind NOT IN ('bank', 'cash')
   OR opening_cents < 0 OR opening_cents > %s
   OR opening_on > %s
UNION
SELECT ('transfer:' || id::text)
FROM cashbook_cashtransfer
WHERE amount_cents < 1 OR amount_cents > %s
UNION
SELECT ('period:' || id::text)
FROM cashbook_cashperiodevent
WHERE kind NOT IN ('close', 'reopen')
   OR year < 1900 OR year > 9999
   OR (kind = 'close' AND (balance_cents IS NULL OR balance_cents < 0 OR balance_cents > %s))
   OR (kind = 'reopen' AND balance_cents IS NOT NULL)
"""


def _cashbook_period_chain_findings(findings, today_year):
    """Validate close/reopen state immediately before each chronological event."""
    violations = _Accumulator()
    states = {}
    account_id = None
    rows = CashPeriodEvent.objects.order_by(
        "account_id", "created_at", "pk",
    ).values_list(
        "pk", "account_id", "year", "kind", "reopens_id", "account__opening_on",
    ).iterator(chunk_size=500)
    for pk, current_account, year, kind, reopens_id, opening_on in rows:
        if current_account != account_id:
            account_id = current_account
            states = {}
        event_id = f"period:{pk}"
        if kind not in {"close", "reopen"}:
            violations.add(event_id)
            continue
        if year < opening_on.year or year > today_year:
            violations.add(event_id)
        current = states.get(year)
        if kind == "close":
            if current is not None and current[0] == "close":
                violations.add(event_id)
            states[year] = ("close", pk)
            continue
        later_closed = any(
            state_kind == "close" and other_year > year
            for other_year, (state_kind, _event_pk) in states.items()
        )
        if (
            current is None
            or current[0] != "close"
            or reopens_id != current[1]
            or later_closed
        ):
            violations.add(event_id)
        states[year] = ("reopen", pk)
    violations.record(findings, "cashbook_period_chain_invalid")


def cashbook_findings(findings):
    today = timezone.localdate()
    findings.add_sql("cashbook_transfer_invalid", CASHBOOK_TRANSFER_INVALID)
    findings.add_sql("cashbook_transfer_unbalanced", CASHBOOK_TRANSFER_NEUTRALITY)
    findings.add_sql("cashbook_entry_date_invalid", CASHBOOK_ENTRY_DATE_INVALID, (today,))
    findings.add_sql(
        "cashbook_chronology_invalid", CASHBOOK_CHRONOLOGY_INVALID,
        (MAX_CENTS, MAX_CENTS, MAX_CENTS),
    )
    _cashbook_period_chain_findings(findings, today.year)
    findings.add_sql("cashbook_period_close_invalid", CASHBOOK_PERIOD_CLOSE_INVALID)
    findings.add_sql(
        "cashbook_closed_period_late_entry", CASHBOOK_CLOSED_PERIOD_LATE_ENTRY,
    )
    findings.add_sql(
        "cashbook_reconciliation_invalid", CASHBOOK_RECONCILIATION_INVALID, (today,),
    )
    findings.add_sql("cashbook_ledger_link_invalid", CASHBOOK_LEDGER_LINK_INVALID)
    findings.add_sql("cashbook_ledger_entry_unlinked", CASHBOOK_LEDGER_ENTRY_UNLINKED)
    findings.add_sql("cashbook_reversal_invalid", CASHBOOK_REVERSAL_INVALID)
    findings.add_sql(
        "cashbook_invalid_state", CASHBOOK_INVALID_STATE,
        (MAX_CENTS, MAX_CENTS, today, MAX_CENTS, MAX_CENTS),
    )


# ---------------------------------------------------------------------------
# Annual assessments/corrections and association evidence


def _nonblank_text(value):
    return isinstance(value, str) and bool(value.strip())


def _valid_nonneg_int(value, maximum=MAX_CENTS):
    return type(value) is int and 0 <= value <= maximum


def _valid_positive_int(value):
    return type(value) is int and 0 < value <= MAX_CENTS


def _valid_optional_rate(value):
    return value is None or _valid_nonneg_int(value, MAX_RATE_CENTS)


def _optional_line_fields_valid(line):
    return not (
        ("rate" in line and not _valid_positive_int(line["rate"]))
        or (
            "membership_type_id" in line
            and line["membership_type_id"] is not None
            and not _valid_positive_int(line["membership_type_id"])
        )
        or (
            "membership_type_name" in line
            and line["membership_type_name"] is not None
            and not _nonblank_text(line["membership_type_name"])
        )
        or (
            "district_rebate_cents" in line
            and line["district_rebate_cents"] is not None
            and not _valid_nonneg_int(line["district_rebate_cents"], MAX_REBATE_CENTS)
        )
    )


def _per_colony_total(per_colony, count):
    if per_colony == 0:
        return 0
    if not _valid_nonneg_int(count):
        return None
    return per_colony * count


def _annual_line_amount(line):
    if line["annual_cents"] is None or line["per_colony_cents"] is not None:
        return None
    return line["annual_cents"]


def _per_colony_line_amount(line):
    per_colony = line["per_colony_cents"]
    if line["annual_cents"] is not None or per_colony is None:
        return None
    return _per_colony_total(per_colony, line["colony_count"])


def _both_line_amount(line):
    annual = line["annual_cents"]
    per_colony = line["per_colony_cents"]
    if annual is None or per_colony is None:
        return None
    variable = _per_colony_total(per_colony, line["colony_count"])
    return None if variable is None else annual + variable


def _expected_line_amount(line):
    handler = {
        "annual": _annual_line_amount,
        "per_colony": _per_colony_line_amount,
        "both": _both_line_amount,
    }.get(line["basis"])
    if handler is None:
        return None
    expected = handler(line)
    return expected if type(expected) is int and 0 <= expected <= MAX_CENTS else None

def _snapshot_line_valid(line):
    if not isinstance(line, dict):
        return False
    keys = set(line)
    if not keys.issuperset(SNAPSHOT_LINE_KEYS):
        return False
    if keys - SNAPSHOT_LINE_KEYS - SNAPSHOT_LINE_OPTIONAL_KEYS:
        return False
    colony_count = line["colony_count"]
    if not (
        _valid_positive_int(line["item"])
        and _nonblank_text(line["label"])
        and _nonblank_text(line["recipient"])
        and isinstance(line["basis"], str)
        and line["basis"] in VALID_SNAPSHOT_BASES
        and _valid_nonneg_int(line["amount_cents"])
        and type(line["required"]) is bool
        and _valid_optional_rate(line["annual_cents"])
        and _valid_optional_rate(line["per_colony_cents"])
        and (colony_count is None or _valid_nonneg_int(colony_count))
    ):
        return False
    if not _optional_line_fields_valid(line):
        return False
    return _expected_line_amount(line) == line["amount_cents"]


def _line_total(lines):
    """Return exact cent sum or ``None`` for a damaged/unknown snapshot."""
    if not isinstance(lines, list):
        return None
    total = 0
    for line in lines:
        if not _snapshot_line_valid(line):
            return None
        total += line["amount_cents"]
        if total > MAX_CENTS:
            return None
    return total


def _check_line_snapshot(pk, lines, amount_cents, invalid, mismatch):
    if not _valid_nonneg_int(amount_cents):
        invalid.add(pk)
        return
    total = _line_total(lines)
    if total is None:
        invalid.add(pk)
    elif total != amount_cents:
        mismatch.add(pk)


def _revision_binding_valid(revision_id, revision_member, revision_year, member_id, campaign_id):
    return revision_id is None or (
        revision_member == member_id and revision_year == campaign_id
    )


def _annual_adjustment_totals():
    totals = {}
    rows = ReceivableAdjustment.objects.filter(
        receivable__source__in=("annual-fee", "annual-correction"),
    ).order_by().values("receivable_id").annotate(total=Sum("delta_cents")).values_list(
        "receivable_id", "total",
    ).iterator(chunk_size=500)
    for receivable_id, total in rows:
        totals[receivable_id] = total or 0
    return totals


def _check_assessment_row(row, accumulators):
    invalid, totals, receivables, adjustment_totals = accumulators
    (pk, member_id, campaign_id, colony_revision_id, revision_member, revision_year,
     amount_cents, lines_text, receivable_id, receivable_amount, receivable_member_id,
     receivable_source, receivable_reference, has_correction) = row
    if not _revision_binding_valid(
        colony_revision_id, revision_member, revision_year, member_id, campaign_id,
    ):
        invalid.add(pk)
    _check_line_snapshot(pk, _decode_json_text(lines_text), amount_cents, invalid, totals)
    expected_reference = f"{campaign_id}:{member_id}"
    if amount_cents == 0:
        if receivable_id is not None:
            receivables.add(pk)
        return
    base_mismatch = (
        receivable_id is None
        or receivable_amount != amount_cents
        or receivable_member_id != member_id
        or receivable_source != "annual-fee"
        or receivable_reference != expected_reference
    )
    if base_mismatch:
        receivables.add(pk)
    elif not has_correction and receivable_id is not None:
        actual = receivable_amount + adjustment_totals.get(receivable_id, 0)
        if actual != amount_cents:
            receivables.add(pk)


def _orphan_receivable_ids(source, referenced_ids):
    return Receivable.objects.filter(source=source).exclude(
        pk__in=referenced_ids,
    ).order_by("pk").values_list("pk", flat=True).iterator(chunk_size=500)


def _assessment_findings(findings, adjustment_totals):
    invalid = _Accumulator()
    totals = _Accumulator()
    receivables = _Accumulator()
    latest = AnnualCorrection.objects.filter(assessment_id=OuterRef("pk")).order_by("-pk")
    rows = AnnualAssessment.objects.order_by("pk").annotate(
        has_correction=Exists(latest),
        lines_text=Cast("lines", TextField()),
    ).values_list(
        "pk", "member_id", "campaign_id", "colony_revision_id",
        "colony_revision__report__member_id",
        "colony_revision__report__reporting_year_id",
        "amount_cents", "lines_text", "receivable_id",
        "receivable__amount_cents", "receivable__member_id",
        "receivable__source", "receivable__reference", "has_correction",
    ).iterator(chunk_size=500)
    context = (invalid, totals, receivables, adjustment_totals)
    for row in rows:
        _check_assessment_row(row, context)
    for pk in _orphan_receivable_ids(
        "annual-fee", AnnualAssessment.objects.filter(receivable__isnull=False).values("receivable_id"),
    ):
        receivables.add(pk)
    invalid.record(findings, "invalid_assessment_snapshot")
    totals.record(findings, "assessment_total_mismatch")
    receivables.record(findings, "assessment_receivable_mismatch")


def _check_correction_chain(values, previous_amount, chains):
    pk, previous_cents, amount_cents, delta_cents = values
    if (
        type(previous_cents) is not int
        or type(amount_cents) is not int
        or type(delta_cents) is not int
        or previous_cents != previous_amount
        or delta_cents != amount_cents - previous_cents
    ):
        chains.add(pk)


def _new_correction_receivable_valid(values, expected_reference):
    (delta_cents, receivable_id, adjustment_id, receivable_amount,
     receivable_source, receivable_reference) = values
    return (
        delta_cents > 0
        and receivable_id is not None
        and adjustment_id is None
        and receivable_amount == delta_cents
        and receivable_source == "annual-correction"
        and receivable_reference == expected_reference
    )


def _adjustment_matches(values, expected_reference, reason, actor_id):
    (delta_cents, receivable_id, adjustment_receivable_id, adjustment_delta,
     adjustment_source, adjustment_reference, adjustment_reason,
     adjustment_actor_id) = values
    return (
        adjustment_receivable_id == receivable_id
        and adjustment_delta == delta_cents
        and adjustment_source == "annual-correction"
        and adjustment_reference == expected_reference
        and adjustment_reason == reason
        and adjustment_actor_id == actor_id
    )


def _check_correction_links(row, previous_receivable, receivables, adjustments):
    (pk, assessment_id, _base_amount, _base_receivable, member_id, _campaign_id,
     _revision_id, _revision_member, _revision_year, _lines,
     _previous_cents, _amount_cents, delta_cents, receivable_id,
     receivable_amount, receivable_member_id, receivable_source,
     receivable_reference, adjustment_id, adjustment_receivable_id,
     adjustment_delta, adjustment_source, adjustment_reference,
     adjustment_reason, adjustment_actor_id, reason, actor_id) = row
    expected_reference = f"{assessment_id}:{row[6]}"
    if delta_cents == 0:
        if adjustment_id is not None or receivable_id != previous_receivable:
            receivables.add(pk)
            return False
        return True
    if previous_receivable is None:
        values = (
            delta_cents, receivable_id, adjustment_id, receivable_amount,
            receivable_source, receivable_reference,
        )
        if (
            (member_id is not None and receivable_member_id != member_id)
            or not _new_correction_receivable_valid(values, expected_reference)
        ):
            receivables.add(pk)
            return False
        return True
    if receivable_id != previous_receivable or adjustment_id is None:
        receivables.add(pk)
        return False
    values = (
        delta_cents, previous_receivable, adjustment_receivable_id, adjustment_delta,
        adjustment_source, adjustment_reference, adjustment_reason, adjustment_actor_id,
    )
    if not _adjustment_matches(values, expected_reference, reason, actor_id):
        adjustments.add(pk)
    return True


def _check_effective_correction(row, adjustment_totals, receivables):
    (pk, _assessment_id, _base_amount, _base_receivable, member_id, _campaign_id,
     _revision_id, _revision_member, _revision_year, _lines, _previous_cents,
     amount_cents, _delta_cents, receivable_id, receivable_amount,
     receivable_member_id, _receivable_source, _receivable_reference,
     *_rest) = row
    if receivable_id is None:
        if amount_cents != 0:
            receivables.add(pk)
        return
    actual = (receivable_amount or 0) + adjustment_totals.get(receivable_id, 0)
    if receivable_member_id != member_id or actual != amount_cents:
        receivables.add(pk)


def _orphan_adjustment_ids():
    linked = AnnualCorrection.objects.filter(adjustment__isnull=False).values("adjustment_id")
    return ReceivableAdjustment.objects.filter(
        Q(source="annual-correction")
        | Q(receivable__source__in=("annual-fee", "annual-correction")),
    ).exclude(pk__in=linked).order_by("pk").values_list("pk", flat=True).iterator(chunk_size=500)


def _correction_findings(findings, adjustment_totals):
    invalid = _Accumulator()
    totals = _Accumulator()
    chains = _Accumulator()
    receivables = _Accumulator()
    adjustments = _Accumulator()
    current_assessment = None
    previous_amount = previous_receivable = None
    last_row = None
    last_receivable_valid = True
    rows = AnnualCorrection.objects.order_by("assessment_id", "pk").annotate(
        lines_text=Cast("lines", TextField()),
    ).values_list(
        "pk", "assessment_id", "assessment__amount_cents", "assessment__receivable_id",
        "assessment__member_id", "assessment__campaign_id",
        "colony_revision_id", "colony_revision__report__member_id",
        "colony_revision__report__reporting_year_id", "lines_text", "previous_cents",
        "amount_cents", "delta_cents", "receivable_id", "receivable__amount_cents",
        "receivable__member_id", "receivable__source", "receivable__reference",
        "adjustment_id", "adjustment__receivable_id", "adjustment__delta_cents",
        "adjustment__source", "adjustment__reference", "adjustment__reason",
        "adjustment__actor_id", "reason", "actor_id",
    ).iterator(chunk_size=500)
    for row in rows:
        if row[1] != current_assessment:
            if last_row is not None and last_receivable_valid:
                _check_effective_correction(last_row, adjustment_totals, receivables)
            current_assessment = row[1]
            previous_amount = row[2]
            previous_receivable = row[3]
        pk = row[0]
        if not _revision_binding_valid(
            row[6], row[7], row[8], row[4], row[5],
        ):
            chains.add(pk)
        _check_line_snapshot(pk, _decode_json_text(row[9]), row[11], invalid, totals)
        _check_correction_chain((pk, row[10], row[11], row[12]), previous_amount, chains)
        last_receivable_valid = _check_correction_links(
            row, previous_receivable, receivables, adjustments,
        )
        previous_amount = row[11]
        previous_receivable = row[13]
        last_row = row
    if last_row is not None and last_receivable_valid:
        _check_effective_correction(last_row, adjustment_totals, receivables)
    for pk in _orphan_receivable_ids(
        "annual-correction", AnnualCorrection.objects.filter(receivable__isnull=False).values("receivable_id"),
    ):
        receivables.add(pk)
    for pk in _orphan_adjustment_ids():
        adjustments.add(pk)
    invalid.record(findings, "invalid_correction_snapshot")
    totals.record(findings, "correction_total_mismatch")
    chains.record(findings, "correction_chain_mismatch")
    receivables.record(findings, "correction_receivable_mismatch")
    adjustments.record(findings, "correction_adjustment_mismatch")


def annual_findings(findings):
    adjustment_totals = _annual_adjustment_totals()
    _assessment_findings(findings, adjustment_totals)
    _correction_findings(findings, adjustment_totals)


def _normalize_recipient(value):
    return " ".join(str(value or "").replace("\u00a0", " ").split()).casefold()


def _resolve_recipient(value, lookup):
    raw = " ".join(str(value or "").replace("\u00a0", " ").split())
    normalized = _normalize_recipient(raw)
    if normalized in lookup:
        return lookup[normalized]
    return f"name:{normalized}", raw


def _recipient_lookup():
    """Mirror fees.association_views precedence: names first, then key fallback."""
    rows = list(FeeRecipient.objects.values_list("key", "name"))
    lookup = {
        _normalize_recipient(name): (f"recipient:{key}", name)
        for key, name in rows
    }
    for key, name in rows:
        lookup.setdefault(_normalize_recipient(key), (f"recipient:{key}", name))
    return lookup


def _add_billed_lines(assessment_id, campaign_id, effective, context):
    local_items, lookup, billed, invalid_projection, invalid_campaigns = context
    if _line_total(effective) is None:
        invalid_projection.add(f"assessment:{assessment_id}")
        invalid_campaigns.add(campaign_id)
        return
    for line in effective:
        if line["item"] in local_items:
            continue
        identity, _display = _resolve_recipient(line["recipient"], lookup)
        group = billed.setdefault(campaign_id, {})
        group[identity] = group.get(identity, 0) + line["amount_cents"]


def _association_billed(lookup, local_items, invalid_projection):
    billed = {}
    invalid_campaigns = set()
    latest = AnnualCorrection.objects.filter(assessment_id=OuterRef("pk")).order_by("-pk")
    latest_text = latest.annotate(
        lines_text=Cast("lines", TextField()),
    ).values("lines_text")[:1]
    rows = AnnualAssessment.objects.order_by("pk").annotate(
        lines_text=Cast("lines", TextField()),
        current_lines_text=Subquery(latest_text, output_field=TextField()),
    ).values_list(
        "pk", "campaign_id", "lines_text", "current_lines_text",
    ).iterator(chunk_size=500)
    context = (local_items, lookup, billed, invalid_projection, invalid_campaigns)
    for assessment_id, campaign_id, lines_text, current_text in rows:
        effective_text = current_text if current_text is not None else lines_text
        effective = _decode_json_text(effective_text)
        _add_billed_lines(assessment_id, campaign_id, effective, context)
    return billed, invalid_campaigns


def _evidence_item_valid(item):
    if not isinstance(item, dict):
        return False
    keys = set(item)
    if not keys.issuperset(EVIDENCE_ITEM_KEYS):
        return False
    if keys - EVIDENCE_ITEM_KEYS - EVIDENCE_ITEM_OPTIONAL_KEYS:
        return False
    return (
        _nonblank_text(item["label"])
        and ("key" not in item or _nonblank_text(item["key"]))
        and _valid_nonneg_int(item["amount"])
        and _valid_nonneg_int(item["members"])
        and _valid_nonneg_int(item["colonies"])
        and _nonblank_text(item["total"])
    )


def _evidence_group_valid(group):
    if not isinstance(group, dict) or set(group) != EVIDENCE_GROUP_KEYS:
        return False
    if not _nonblank_text(group["recipient"]) or not _nonblank_text(group["total"]):
        return False
    if not _valid_nonneg_int(group["cents"]):
        return False
    items = group["items"]
    if not isinstance(items, list) or any(not _evidence_item_valid(item) for item in items):
        return False
    return sum(item["amount"] for item in items) == group["cents"]


def _evidence_snapshot_valid(snapshot):
    if not isinstance(snapshot, dict) or set(snapshot) != EVIDENCE_SNAPSHOT_KEYS:
        return False
    if any(
        not _valid_nonneg_int(snapshot[key])
        for key in ("members", "colonies", "missing_counts")
    ):
        return False
    if snapshot["missing_counts"] > snapshot["members"]:
        return False
    groups = snapshot["groups"]
    if not isinstance(groups, list):
        return False
    if not snapshot["members"] and groups:
        return False
    return not any(not _evidence_group_valid(group) for group in groups)


def _evidence_row_valid(record, today):
    kind, recipient, liability_recipient, occurred_on, amount, snapshot = record
    if not isinstance(kind, str) or not _nonblank_text(recipient):
        return False
    if liability_recipient is not None and not isinstance(liability_recipient, str):
        return False
    if type(occurred_on) is not date or occurred_on > today:
        return False
    if not _evidence_snapshot_valid(snapshot):
        return False
    if kind == AssociationEvidence.Kind.REPORT:
        return amount is None
    return (
        kind in {AssociationEvidence.Kind.REMITTANCE, AssociationEvidence.Kind.INVOICE}
        and _valid_positive_int(amount)
    )


def _remitted_identity(recipient, liability_recipient, lookup):
    identity, _display = _resolve_recipient(
        (liability_recipient or "").strip() or recipient, lookup,
    )
    return identity


def _scan_evidence_bases(lookup, remitted, evidence_invalid, today):
    """Load each evidence snapshot once and keep only lightweight metadata."""
    valid = {}
    rows = AssociationEvidence.objects.order_by("pk").annotate(
        snapshot_text=Cast("snapshot", TextField()),
    ).values_list(
        "pk", "campaign_id", "kind", "recipient", "liability_recipient",
        "occurred_on", "amount_cents", "snapshot_text",
    ).iterator(chunk_size=500)
    for pk, campaign_id, kind, recipient, liability_recipient, occurred_on, amount, snapshot_text in rows:
        snapshot = _decode_json_text(snapshot_text)
        if not _evidence_row_valid(
            (kind, recipient, liability_recipient, occurred_on, amount, snapshot), today,
        ):
            evidence_invalid.add(pk)
            continue
        valid[pk] = (campaign_id, kind, recipient, liability_recipient, occurred_on, amount)
        if kind == AssociationEvidence.Kind.REMITTANCE:
            identity = _remitted_identity(recipient, liability_recipient, lookup)
            group = remitted.setdefault(campaign_id, {})
            group[identity] = group.get(identity, 0) + amount
    return valid


def _remove_remitted_base(remitted, campaign_id, identity, base_amount, presence):
    group = remitted.get(campaign_id)
    if group is None or identity not in group:
        return
    remaining = group[identity] - base_amount
    identity_counts = presence.setdefault(campaign_id, {})
    remaining_valid = max(identity_counts.get(identity, 0) - 1, 0)
    identity_counts[identity] = remaining_valid
    if remaining_valid > 0 or remaining:
        group[identity] = remaining
    else:
        del group[identity]


def _remittance_presence(valid_evidence, lookup):
    counts = {}
    for campaign_id, kind, recipient, liability_recipient, _day, _amount in valid_evidence.values():
        if kind != AssociationEvidence.Kind.REMITTANCE:
            continue
        identity = _remitted_identity(recipient, liability_recipient, lookup)
        group = counts.setdefault(campaign_id, {})
        group[identity] = group.get(identity, 0) + 1
    return counts


def _new_adjustment_state(evidence):
    _pk, _campaign_id, _kind, _recipient, _liability_recipient, _day, base_amount = evidence
    return {
        "invalid": False,
        "balance": base_amount if type(base_amount) is int else None,
        "delta_total": 0,
    }


def _apply_adjustment_row(state, evidence, delta, adjustment_day, today):
    kind = evidence[2]
    if kind == AssociationEvidence.Kind.REPORT:
        return
    evidence_day = evidence[5]
    if (
        state["balance"] is None
        or adjustment_day < evidence_day
        or adjustment_day > today
    ):
        state["invalid"] = True
        return
    if type(delta) is not int or delta == 0 or not -MAX_CENTS <= delta <= MAX_CENTS:
        state["invalid"] = True
        return
    state["delta_total"] += delta
    state["balance"] += delta
    if not 0 <= state["balance"] <= MAX_CENTS:
        state["invalid"] = True


def _flush_adjustment_group(evidence, state, context):
    lookup, remitted, adjustment_invalid, _today, presence = context
    if evidence is None:
        return
    (evidence_id, campaign_id, kind, recipient, liability_recipient,
     _evidence_day, base_amount) = evidence
    if kind == AssociationEvidence.Kind.REPORT:
        adjustment_invalid.add(evidence_id)
        return
    if kind not in {AssociationEvidence.Kind.REMITTANCE, AssociationEvidence.Kind.INVOICE}:
        return
    if state["invalid"]:
        adjustment_invalid.add(evidence_id)
        if kind == AssociationEvidence.Kind.REMITTANCE:
            identity = _remitted_identity(recipient, liability_recipient, lookup)
            _remove_remitted_base(
                remitted, campaign_id, identity, base_amount, presence,
            )
        return
    if kind == AssociationEvidence.Kind.REMITTANCE:
        identity = _remitted_identity(recipient, liability_recipient, lookup)
        group = remitted.setdefault(campaign_id, {})
        group[identity] = group.get(identity, 0) + state["delta_total"]


def _scan_adjustment_rows(rows, valid_evidence, context):
    lookup, remitted, adjustment_invalid, today, _presence = context
    current_evidence_id = None
    current_evidence = None
    state = None
    for _adjustment_pk, evidence_id, delta, adjustment_day in rows:
        if evidence_id != current_evidence_id:
            _flush_adjustment_group(current_evidence, state, context)
            current_evidence_id = evidence_id
            metadata = valid_evidence.get(evidence_id)
            if metadata is None:
                current_evidence = None
                state = None
            else:
                (campaign_id, kind, recipient, liability_recipient,
                 evidence_day, base_amount) = metadata
                current_evidence = (
                    evidence_id, campaign_id, kind, recipient, liability_recipient,
                    evidence_day, base_amount,
                )
                state = _new_adjustment_state(current_evidence)
        if current_evidence is not None:
            _apply_adjustment_row(state, current_evidence, delta, adjustment_day, today)
    _flush_adjustment_group(current_evidence, state, context)


def _scan_adjustments(lookup, remitted, adjustment_invalid, today, valid_evidence):
    # Adjustment rows must not repeat the full evidence snapshot JSON per row.
    rows = AssociationEvidenceAdjustment.objects.order_by(
        "evidence_id", "occurred_on", "pk",
    ).values_list(
        "pk", "evidence_id", "amount_delta_cents", "occurred_on",
    ).iterator(chunk_size=500)
    context = (
        lookup, remitted, adjustment_invalid, today,
        _remittance_presence(valid_evidence, lookup),
    )
    _scan_adjustment_rows(rows, valid_evidence, context)


def _synthetic_year_id(year):
    return f"year:{year}"


def _synthetic_liability_id(year, identity):
    digest = hashlib.sha256(
        f"finance-integrity:{year}:{identity}".encode(),
    ).hexdigest()[:16]
    return f"year:{year}:ID-{digest}"


BILLED_LINE_ROWS_SQL = """
WITH latest AS (
    SELECT DISTINCT ON (assessment_id) assessment_id, lines
    FROM fees_annualcorrection
    ORDER BY assessment_id, id DESC
),
effective AS (
    SELECT a.campaign_id, COALESCE(l.lines, a.lines) AS lines
    FROM fees_annualassessment a
    LEFT JOIN latest l ON l.assessment_id = a.id
),
extracted AS MATERIALIZED (
    SELECT e.campaign_id,
           line->>'item' AS item_text,
           line->>'recipient' AS recipient_text,
           line->>'amount_cents' AS amount_text
    FROM effective e
    CROSS JOIN LATERAL jsonb_array_elements(
        CASE WHEN jsonb_typeof(e.lines) = 'array' THEN e.lines ELSE '[]'::jsonb END
    ) AS line
    WHERE jsonb_typeof(line) = 'object'
      AND jsonb_typeof(line->'item') = 'number'
      AND jsonb_typeof(line->'amount_cents') = 'number'
      AND jsonb_typeof(line->'recipient') = 'string'
      AND (line->>'item') ~ '^[0-9]{1,18}$'
      AND (line->>'amount_cents') ~ '^[0-9]{1,13}$'
),
safe_lines AS MATERIALIZED (
    SELECT campaign_id,
           item_text::bigint AS item_id,
           recipient_text,
           amount_text::numeric AS amount_numeric
    FROM extracted
    WHERE item_text::bigint > 0
      AND amount_text::numeric <= 1000000000000
)
SELECT campaign_id, recipient_text, COALESCE(SUM(amount_numeric), 0)
FROM safe_lines
WHERE NOT (item_id = ANY(%s::bigint[]))
GROUP BY campaign_id, recipient_text
"""


def _db_billed_rows(local_items, lookup):
    totals = {}
    with connection.cursor() as cursor:
        cursor.execute(BILLED_LINE_ROWS_SQL, (list(local_items),))
        for campaign_id, recipient, total in cursor.fetchall():
            identity, _display = _resolve_recipient(recipient, lookup)
            group = totals.setdefault(int(campaign_id), {})
            group[identity] = group.get(identity, 0) + int(total or 0)
    return totals


REMITTED_ROWS_SQL = """
WITH valid_evidence AS MATERIALIZED (
    SELECT id, campaign_id, recipient, liability_recipient, occurred_on, amount_cents
    FROM fees_associationevidence
    WHERE kind = 'remittance'
      AND id = ANY(%s::bigint[])
),
adjustment_rows AS MATERIALIZED (
    SELECT a.evidence_id,
           a.occurred_on,
           a.amount_delta_cents,
           SUM(a.amount_delta_cents) OVER (
               PARTITION BY a.evidence_id
               ORDER BY a.occurred_on, a.id
               ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
           ) AS running_delta
    FROM fees_associationevidenceadjustment a
    JOIN valid_evidence e ON e.id = a.evidence_id
),
grouped AS MATERIALIZED (
    SELECT ar.evidence_id,
           SUM(ar.amount_delta_cents) AS delta_total,
           BOOL_OR(
               ar.occurred_on < e.occurred_on
               OR ar.occurred_on > %s
               OR ar.amount_delta_cents = 0
               OR ABS(ar.amount_delta_cents) > %s
               OR e.amount_cents + ar.running_delta < 0
               OR e.amount_cents + ar.running_delta > %s
           ) AS invalid
    FROM adjustment_rows ar
    JOIN valid_evidence e ON e.id = ar.evidence_id
    GROUP BY ar.evidence_id, e.occurred_on, e.amount_cents
)
SELECT e.campaign_id,
       e.liability_recipient,
       e.recipient,
       SUM(e.amount_cents + COALESCE(g.delta_total, 0)) AS total
FROM valid_evidence e
LEFT JOIN grouped g ON g.evidence_id = e.id
WHERE NOT COALESCE(g.invalid, FALSE)
GROUP BY e.campaign_id, e.liability_recipient, e.recipient
"""


def _db_remitted_rows(lookup, today):
    """Independent SQL counter-check of valid remittances and adjustments."""
    valid_ids = []
    evidence_rows = AssociationEvidence.objects.filter(
        kind=AssociationEvidence.Kind.REMITTANCE,
    ).order_by("pk").annotate(
        snapshot_text=Cast("snapshot", TextField()),
    ).values_list(
        "pk", "campaign_id", "kind", "recipient", "liability_recipient",
        "occurred_on", "amount_cents", "snapshot_text",
    ).iterator(chunk_size=500)
    for pk, _campaign_id, kind, recipient, liability_recipient, occurred_on, amount, snapshot_text in evidence_rows:
        snapshot = _decode_json_text(snapshot_text)
        if not _evidence_row_valid(
            (kind, recipient, liability_recipient, occurred_on, amount, snapshot), today,
        ):
            continue
        valid_ids.append(pk)
    if not valid_ids:
        return {}
    totals = {}
    with connection.cursor() as cursor:
        cursor.execute(
            REMITTED_ROWS_SQL,
            (list(valid_ids), today, MAX_CENTS, MAX_CENTS),
        )
        for campaign_id, liability_recipient, recipient, total in cursor.fetchall():
            identity = _remitted_identity(recipient, liability_recipient, lookup)
            group = totals.setdefault(int(campaign_id), {})
            group[identity] = group.get(identity, 0) + int(total or 0)
    return totals


def _liability_breakdown(due_rows, paid_rows):
    rows = {}
    total_due = total_paid = total_open = total_overpaid = 0
    valid = True
    for identity in sorted(set(due_rows) | set(paid_rows), key=str):
        due = due_rows.get(identity, 0)
        paid = paid_rows.get(identity, 0)
        if type(due) is not int or type(paid) is not int or due < 0 or paid < 0:
            valid = False
            continue
        open_cents = due - paid if due > paid else 0
        overpaid_cents = paid - due if paid > due else 0
        rows[identity] = (due, paid, open_cents, overpaid_cents)
        total_due += due
        total_paid += paid
        total_open += open_cents
        total_overpaid += overpaid_cents
    return {
        "rows": rows,
        "valid": valid,
        "due": total_due,
        "paid": total_paid,
        "open": total_open,
        "overpaid": total_overpaid,
    }


def _paid_map(breakdown, paid_rows):
    return {
        identity: breakdown["rows"][identity][1]
        for identity in paid_rows
        if identity in breakdown["rows"]
    }


def _check_liability_year(year, sources, skip_billed, invalid):
    due_rows, paid_rows, db_due_rows, db_paid_rows = sources
    python = _liability_breakdown(due_rows, paid_rows)
    database = _liability_breakdown(db_due_rows, db_paid_rows)
    if not python["valid"] or not database["valid"]:
        invalid.add(_synthetic_year_id(year))
        return
    if skip_billed:
        if _paid_map(python, paid_rows) != _paid_map(database, db_paid_rows):
            invalid.add(_synthetic_year_id(year))
        return
    if python["rows"] != database["rows"]:
        invalid.add(_synthetic_year_id(year))
        return
    if (
        python["open"] < 0 or python["overpaid"] < 0
        or python["open"] > python["due"] or python["overpaid"] > python["paid"]
    ):
        invalid.add(_synthetic_year_id(year))


def _association_liability_findings(context):
    billed, remitted, invalid_campaigns, local_items, lookup, today = context
    invalid = _Accumulator()
    db_billed = _db_billed_rows(local_items, lookup)
    db_remitted = _db_remitted_rows(lookup, today)
    years = sorted(
        set(billed) | set(remitted) | set(db_billed) | set(db_remitted), key=str,
    )
    for year in years:
        sources = (
            billed.get(year, {}), remitted.get(year, {}),
            db_billed.get(year, {}), db_remitted.get(year, {}),
        )
        if any(not isinstance(rows, dict) for rows in sources):
            invalid.add(_synthetic_year_id(year))
            continue
        _check_liability_year(year, sources, year in invalid_campaigns, invalid)
    return invalid


def association_findings(findings):
    """Validate evidence chronology and cross-check Soll/Ist without cross-netting."""
    lookup = _recipient_lookup()
    local_items = set(
        FeeItem.objects.filter(key="LOCAL_CLUB").values_list("pk", flat=True),
    )
    today = timezone.localdate()
    invalid_projection = _Accumulator()
    billed, invalid_campaigns = _association_billed(lookup, local_items, invalid_projection)
    evidence_invalid = _Accumulator()
    adjustment_invalid = _Accumulator()
    remitted = {}
    valid_evidence = _scan_evidence_bases(lookup, remitted, evidence_invalid, today)
    _scan_adjustments(
        lookup, remitted, adjustment_invalid, today, valid_evidence,
    )
    liability_invalid = _association_liability_findings((
        billed, remitted, invalid_campaigns, local_items, lookup, today,
    ))
    evidence_invalid.record(findings, "association_evidence_invalid")
    adjustment_invalid.record(findings, "association_evidence_adjustment_invalid")
    liability_invalid.record(findings, "association_liability_invalid")
    invalid_projection.record(findings, "association_projection_invalid")


# ---------------------------------------------------------------------------
# Combined scan


def scan():
    """Return exact finding counts and bounded IDs; never write or repair."""
    findings = _Findings()
    for code, queryset in ledger_violations().items():
        findings.add_queryset(code, queryset)
    cashbook_findings(findings)
    annual_findings(findings)
    association_findings(findings)
    return findings.items
