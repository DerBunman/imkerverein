"""Shared constants, value validation and bounded findings collection for finance integrity."""
import json

from django.db import connection
from psycopg import sql as psycopg_sql

from . import integrity, ledger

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
# Shared snapshot/evidence value validation


def _nonblank_text(value):
    return isinstance(value, str) and bool(value.strip())


def _valid_nonneg_int(value, maximum=MAX_CENTS):
    return type(value) is int and 0 <= value <= maximum


def _valid_positive_int(value):
    return type(value) is int and 0 < value <= MAX_CENTS


def _valid_optional_rate(value):
    return value is None or _valid_nonneg_int(value, MAX_RATE_CENTS)


