"""Domain-spanning read-only finance integrity diagnostics (#182).

This module is the public facade and orchestration entry point. The check groups
live in focused ``finance_integrity_*`` submodules; their public and internal
names stay re-exported here for existing callers and test seams. The scanner
never repairs data, never writes and never returns names, notes, references or
free text: only stable finding codes, exact counts and at most 25 synthetic
identifiers per code. Operators should run it on a read-only consistent snapshot
(see ``audit_finance_integrity``).
"""
from django.db import connection
from django.db.models import OuterRef, Subquery, TextField
from django.db.models.functions import Cast
from django.utils import timezone

from fees.models import (
    AnnualAssessment,
    AnnualCorrection,
    AssociationEvidence,
    AssociationEvidenceAdjustment,
    FeeItem,
)

from .finance_integrity_annual import _adjustment_matches as _adjustment_matches
from .finance_integrity_annual import _annual_adjustment_totals as _annual_adjustment_totals
from .finance_integrity_annual import _annual_line_amount as _annual_line_amount
from .finance_integrity_annual import _assessment_findings as _assessment_findings
from .finance_integrity_annual import _both_line_amount as _both_line_amount
from .finance_integrity_annual import _check_assessment_row as _check_assessment_row
from .finance_integrity_annual import _check_correction_chain as _check_correction_chain
from .finance_integrity_annual import _check_correction_links as _check_correction_links
from .finance_integrity_annual import _check_effective_correction as _check_effective_correction
from .finance_integrity_annual import _check_line_snapshot as _check_line_snapshot
from .finance_integrity_annual import _correction_findings as _correction_findings
from .finance_integrity_annual import _expected_line_amount as _expected_line_amount
from .finance_integrity_annual import _line_total as _line_total
from .finance_integrity_annual import (
    _new_correction_receivable_valid as _new_correction_receivable_valid,
)
from .finance_integrity_annual import _optional_line_fields_valid as _optional_line_fields_valid
from .finance_integrity_annual import _orphan_adjustment_ids as _orphan_adjustment_ids
from .finance_integrity_annual import _orphan_receivable_ids as _orphan_receivable_ids
from .finance_integrity_annual import _per_colony_line_amount as _per_colony_line_amount
from .finance_integrity_annual import _per_colony_total as _per_colony_total
from .finance_integrity_annual import _revision_binding_valid as _revision_binding_valid
from .finance_integrity_annual import _snapshot_line_valid as _snapshot_line_valid
from .finance_integrity_annual import annual_findings as annual_findings
from .finance_integrity_association import BILLED_LINE_ROWS_SQL as BILLED_LINE_ROWS_SQL
from .finance_integrity_association import REMITTED_ROWS_SQL as REMITTED_ROWS_SQL
from .finance_integrity_association import _add_billed_lines as _add_billed_lines
from .finance_integrity_association import _check_liability_year as _check_liability_year
from .finance_integrity_association import _evidence_group_valid as _evidence_group_valid
from .finance_integrity_association import _evidence_item_valid as _evidence_item_valid
from .finance_integrity_association import _evidence_row_valid as _evidence_row_valid
from .finance_integrity_association import _evidence_snapshot_valid as _evidence_snapshot_valid
from .finance_integrity_association import _flush_adjustment_group as _flush_adjustment_group
from .finance_integrity_association import _liability_breakdown as _liability_breakdown
from .finance_integrity_association import _new_adjustment_state as _new_adjustment_state
from .finance_integrity_association import _normalize_recipient as _normalize_recipient
from .finance_integrity_association import _paid_map as _paid_map
from .finance_integrity_association import _recipient_lookup as _recipient_lookup
from .finance_integrity_association import _remittance_presence as _remittance_presence
from .finance_integrity_association import _remitted_identity as _remitted_identity
from .finance_integrity_association import _remove_remitted_base as _remove_remitted_base
from .finance_integrity_association import _resolve_recipient as _resolve_recipient
from .finance_integrity_association import _synthetic_year_id as _synthetic_year_id
from .finance_integrity_cashbook import CASHBOOK_CHRONOLOGY_INVALID as CASHBOOK_CHRONOLOGY_INVALID
from .finance_integrity_cashbook import (
    CASHBOOK_CLOSED_PERIOD_LATE_ENTRY as CASHBOOK_CLOSED_PERIOD_LATE_ENTRY,
)
from .finance_integrity_cashbook import CASHBOOK_ENTRY_DATE_INVALID as CASHBOOK_ENTRY_DATE_INVALID
from .finance_integrity_cashbook import CASHBOOK_INVALID_STATE as CASHBOOK_INVALID_STATE
from .finance_integrity_cashbook import (
    CASHBOOK_LEDGER_ENTRY_UNLINKED as CASHBOOK_LEDGER_ENTRY_UNLINKED,
)
from .finance_integrity_cashbook import CASHBOOK_LEDGER_LINK_INVALID as CASHBOOK_LEDGER_LINK_INVALID
from .finance_integrity_cashbook import (
    CASHBOOK_PERIOD_CLOSE_INVALID as CASHBOOK_PERIOD_CLOSE_INVALID,
)
from .finance_integrity_cashbook import (
    CASHBOOK_RECONCILIATION_INVALID as CASHBOOK_RECONCILIATION_INVALID,
)
from .finance_integrity_cashbook import CASHBOOK_REVERSAL_INVALID as CASHBOOK_REVERSAL_INVALID
from .finance_integrity_cashbook import CASHBOOK_TRANSFER_INVALID as CASHBOOK_TRANSFER_INVALID
from .finance_integrity_cashbook import CASHBOOK_TRANSFER_NEUTRALITY as CASHBOOK_TRANSFER_NEUTRALITY
from .finance_integrity_cashbook import (
    _cashbook_period_chain_findings as _cashbook_period_chain_findings,
)
from .finance_integrity_cashbook import cashbook_findings as cashbook_findings
from .finance_integrity_core import EVIDENCE_GROUP_KEYS as EVIDENCE_GROUP_KEYS
from .finance_integrity_core import EVIDENCE_ITEM_KEYS as EVIDENCE_ITEM_KEYS
from .finance_integrity_core import EVIDENCE_ITEM_OPTIONAL_KEYS as EVIDENCE_ITEM_OPTIONAL_KEYS
from .finance_integrity_core import EVIDENCE_SNAPSHOT_KEYS as EVIDENCE_SNAPSHOT_KEYS
from .finance_integrity_core import MAX_CENTS as MAX_CENTS
from .finance_integrity_core import MAX_JSON_NUMBER_CHARS as MAX_JSON_NUMBER_CHARS
from .finance_integrity_core import MAX_RATE_CENTS as MAX_RATE_CENTS
from .finance_integrity_core import MAX_REBATE_CENTS as MAX_REBATE_CENTS
from .finance_integrity_core import SAMPLE_LIMIT as SAMPLE_LIMIT
from .finance_integrity_core import SNAPSHOT_LINE_KEYS as SNAPSHOT_LINE_KEYS
from .finance_integrity_core import SNAPSHOT_LINE_OPTIONAL_KEYS as SNAPSHOT_LINE_OPTIONAL_KEYS
from .finance_integrity_core import VALID_SNAPSHOT_BASES as VALID_SNAPSHOT_BASES
from .finance_integrity_core import _Accumulator as _Accumulator
from .finance_integrity_core import _decode_json_text as _decode_json_text
from .finance_integrity_core import _Findings as _Findings
from .finance_integrity_core import _nonblank_text as _nonblank_text
from .finance_integrity_core import _safe_id as _safe_id
from .finance_integrity_core import _safe_json_float as _safe_json_float
from .finance_integrity_core import _safe_json_int as _safe_json_int
from .finance_integrity_core import _UnsafeJSONNumber as _UnsafeJSONNumber
from .finance_integrity_core import _valid_nonneg_int as _valid_nonneg_int
from .finance_integrity_core import _valid_optional_rate as _valid_optional_rate
from .finance_integrity_core import _valid_positive_int as _valid_positive_int
from .finance_integrity_ledger import (
    _invalid_refund_release_source as _invalid_refund_release_source,
)
from .finance_integrity_ledger import ledger_violations as ledger_violations

# ---------------------------------------------------------------------------
# Association orchestration
# This stays on the facade so existing callers and monkeypatch seams resolve
# through the stable public module namespace.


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


def _db_billed_rows(local_items, lookup):
    totals = {}
    with connection.cursor() as cursor:
        cursor.execute(BILLED_LINE_ROWS_SQL, (list(local_items),))
        for campaign_id, recipient, total in cursor.fetchall():
            identity, _display = _resolve_recipient(recipient, lookup)
            group = totals.setdefault(int(campaign_id), {})
            group[identity] = group.get(identity, 0) + int(total or 0)
    return totals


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
