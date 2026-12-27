"""Cash-book check group for the read-only finance integrity diagnostics."""
from django.utils import timezone

from cashbook.models import CashPeriodEvent

from .finance_integrity_core import MAX_CENTS, _Accumulator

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


