"""Annual assessment/correction check group for finance integrity diagnostics."""
from django.db.models import Exists, OuterRef, Q, Sum, TextField
from django.db.models.functions import Cast

from fees.models import AnnualAssessment, AnnualCorrection

from .finance_integrity_core import (
    MAX_CENTS,
    MAX_REBATE_CENTS,
    SNAPSHOT_LINE_KEYS,
    SNAPSHOT_LINE_OPTIONAL_KEYS,
    VALID_SNAPSHOT_BASES,
    _Accumulator,
    _decode_json_text,
    _nonblank_text,
    _valid_nonneg_int,
    _valid_optional_rate,
    _valid_positive_int,
)
from .models import Receivable, ReceivableAdjustment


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


