"""Association evidence and liability helpers for finance integrity diagnostics."""
from datetime import date

from fees.models import AssociationEvidence, FeeRecipient

from .finance_integrity_annual import _line_total
from .finance_integrity_core import (
    EVIDENCE_GROUP_KEYS,
    EVIDENCE_ITEM_KEYS,
    EVIDENCE_ITEM_OPTIONAL_KEYS,
    EVIDENCE_SNAPSHOT_KEYS,
    _nonblank_text,
    _valid_nonneg_int,
    _valid_positive_int,
)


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


def _synthetic_year_id(year):
    return f"year:{year}"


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


