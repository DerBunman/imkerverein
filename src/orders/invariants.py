"""Read-only diagnostics for the existing-row invariants of orders.0009.

The scanner checks only the database trigger rules introduced or strengthened
in ``orders.0008``/``orders.0009``. It never repairs data and never returns
personal data, free text or business identifiers; only stable finding codes,
exact counts and bounded primary-key samples are returned.
"""
from django.db import connection
from psycopg import sql as psycopg_sql

SAMPLE_LIMIT = 25

AMENDMENT_TOTAL_DELTA_MISMATCH = """
SELECT a.id::text AS violation_id
  FROM orders_orderamendment a
 WHERE a.delta_cents <> COALESCE((
       SELECT SUM(c.amount_delta_cents)
         FROM orders_orderitemcorrection c
        WHERE c.amendment_id = a.id
 ), 0)
"""

AMENDMENT_MISSING_ADJUSTMENT = """
SELECT a.id::text AS violation_id
  FROM orders_orderamendment a
 WHERE a.delta_cents <> 0
   AND a.adjustment_id IS NULL
"""

AMENDMENT_ADJUSTMENT_RECEIVABLE_MISMATCH = """
SELECT a.id::text AS violation_id
  FROM orders_orderamendment a
  JOIN orders_order o ON o.id = a.order_id
  LEFT JOIN payments_receivableadjustment r ON r.id = a.adjustment_id
 WHERE a.adjustment_id IS NOT NULL
   AND (
       r.id IS NULL
       OR r.receivable_id IS NULL
       OR o.payment_receivable_id IS NULL
       OR r.receivable_id <> o.payment_receivable_id
   )
"""

AMENDMENT_ADJUSTMENT_DELTA_MISMATCH = """
SELECT a.id::text AS violation_id
  FROM orders_orderamendment a
  JOIN orders_order o ON o.id = a.order_id
  JOIN payments_receivableadjustment r ON r.id = a.adjustment_id
 WHERE r.delta_cents <> a.delta_cents
"""

SHORTFALL_ORDER_RECEIVABLE_MISMATCH = """
SELECT c.id::text AS violation_id
  FROM orders_ordershortfallcredit c
  LEFT JOIN orders_order o ON o.id = c.order_id
 WHERE o.id IS NULL
    OR o.payment_receivable_id IS NULL
    OR o.payment_receivable_id <> c.payment_receivable_id
"""

SHORTFALL_ADJUSTMENT_RECEIVABLE_MISMATCH = """
SELECT c.id::text AS violation_id
  FROM orders_ordershortfallcredit c
  LEFT JOIN payments_receivableadjustment r ON r.id = c.adjustment_id
 WHERE r.id IS NULL
    OR r.receivable_id IS NULL
    OR r.receivable_id <> c.payment_receivable_id
"""

SHORTFALL_ADJUSTMENT_DELTA_MISMATCH = """
SELECT c.id::text AS violation_id
  FROM orders_ordershortfallcredit c
  JOIN payments_receivableadjustment r ON r.id = c.adjustment_id
 WHERE r.delta_cents <> -c.total_cents
"""

CHECKS = (
    ("amendment_total_delta_mismatch", AMENDMENT_TOTAL_DELTA_MISMATCH),
    ("amendment_missing_adjustment", AMENDMENT_MISSING_ADJUSTMENT),
    ("amendment_adjustment_receivable_mismatch", AMENDMENT_ADJUSTMENT_RECEIVABLE_MISMATCH),
    ("amendment_adjustment_delta_mismatch", AMENDMENT_ADJUSTMENT_DELTA_MISMATCH),
    ("shortfall_order_receivable_mismatch", SHORTFALL_ORDER_RECEIVABLE_MISMATCH),
    ("shortfall_adjustment_receivable_mismatch", SHORTFALL_ADJUSTMENT_RECEIVABLE_MISMATCH),
    ("shortfall_adjustment_delta_mismatch", SHORTFALL_ADJUSTMENT_DELTA_MISMATCH),
)


class _Findings:
    """Collect exact counts and bounded, deterministic sample identifiers."""

    def __init__(self):
        self.items = {}

    def record(self, code, count, samples):
        if count:
            self.items[code] = {
                "count": count,
                "sample_ids": [str(value) for value in samples[:SAMPLE_LIMIT]],
            }

    def add_sql(self, code, sql_text):
        # The SQL fragments are module constants only. psycopg's composable SQL
        # keeps them out of string-format SQL construction.
        violation_sql = psycopg_sql.SQL("({}) AS violations").format(psycopg_sql.SQL(sql_text))
        with connection.cursor() as cursor:
            cursor.execute(
                psycopg_sql.SQL("SELECT COUNT(*) FROM {}").format(violation_sql),
            )
            count = cursor.fetchone()[0]
            samples = []
            if count:
                cursor.execute(
                    psycopg_sql.SQL(
                        "SELECT violation_id FROM {} ORDER BY violation_id LIMIT %s",
                    ).format(violation_sql),
                    (SAMPLE_LIMIT,),
                )
                samples = [row[0] for row in cursor.fetchall()]
        self.record(code, count, samples)


def scan():
    """Return exact finding counts and bounded IDs; never write or repair."""
    findings = _Findings()
    for code, sql_text in CHECKS:
        findings.add_sql(code, sql_text)
    return findings.items
