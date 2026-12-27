"""Aggregated non-personal Nachmeldepaket and package deltas (#96)."""
from collections import defaultdict

from django.core.exceptions import ValidationError

from . import presentation
from .association_projection import (
    MAX_ASSESSMENTS,
    MAX_ASSOCIATION_RECIPIENTS,
    MAX_LINES,
    _line_amount_cents,
    _line_group,
    _line_rebate,
    _line_required,
    _local_created_date,
    _local_fee_items,
    _recipient_lookup,
    _register_recipient,
    _resolve_recipient,
    snapshot_rows,
)
from .models import AnnualAssessment, AnnualCorrection


def _package_line_dimension(row, line, lookup):
    identity, display = _resolve_recipient(line.get("recipient", ""), lookup)
    group_key, group_name = _line_group(row, line)
    required_key, required_label = _line_required(line)
    rebate_known, rebate_cents = _line_rebate(line)
    basis = line.get("basis")
    count = line.get("colony_count")
    colony_known = not (
        basis in {"per_colony", "both"}
        and not (type(count) is int and count >= 0)
    )
    return (identity, group_key, required_key, line.get("label") or "Unbenannte Position"), {
        "identity": identity, "recipient": display,
        "group": group_name, "group_key": group_key,
        "required": required_key, "required_label": required_label,
        "item_label": line.get("label") or "Unbenannte Position",
        "rebate_known": rebate_known, "rebate_cents": rebate_cents if rebate_known else 0,
        "basis": basis, "colony_count": count, "colony_known": colony_known,
        "amount_cents": _line_amount_cents(line),
    }


class _PackageBuilder:
    def __init__(self, lookup, local_items, max_recipients=MAX_ASSOCIATION_RECIPIENTS):
        self.lookup = lookup
        self.local_items = local_items
        self.packages = {}
        self.names = {}
        self.seen = set()
        self.max_recipients = max_recipients

    def dimension(self, row, line):
        return _package_line_dimension(row, line, self.lookup)

    def register(self, values):
        _register_recipient(
            self.seen, self.names, values["identity"], values["recipient"],
            self.max_recipients,
        )


def _package_add(packages, key, values, delta, origin):
    amount_delta, colony_delta, rebate_delta, colony_known = delta
    entry = packages.setdefault(key, {
        **{name: value for name, value in values.items()
           if name not in {"amount_cents", "colony_count", "basis", "rebate_cents"}},
        "delta_cents": 0, "colony_delta": 0, "colony_known": True, "rebate_cents": 0,
        "new_positions": 0, "correction_positions": 0,
    })
    entry["delta_cents"] += amount_delta
    if not colony_known:
        entry["colony_known"] = False
    if entry["colony_known"]:
        entry["colony_delta"] += colony_delta
    if origin == "new":
        entry["new_positions"] += 1
    else:
        entry["correction_positions"] += 1
    if not values["rebate_known"]:
        entry["rebate_known"] = False
        entry["rebate_cents"] = 0
    else:
        entry["rebate_cents"] += rebate_delta


def _line_units(builder, row, lines, *, origin, sign=1):
    for line in lines:
        if line.get("item") in builder.local_items:
            continue
        key, values = builder.dimension(row, line)
        builder.register(values)
        amount = values["amount_cents"] * sign
        colony = 0
        colony_known = values["colony_known"]
        if line.get("basis") in {"per_colony", "both"} and colony_known:
            count = line.get("colony_count")
            colony = count * sign if type(count) is int and count >= 0 else 0
        rebate = values["rebate_cents"] * sign if values["rebate_known"] else 0
        _package_add(
            builder.packages, key, values, (amount, colony, rebate, colony_known), origin,
        )


def _line_maps(builder, row, lines):
    amounts = defaultdict(int)
    colonies = defaultdict(int)
    colony_known = defaultdict(lambda: True)
    rebates = defaultdict(int)
    rebate_known = defaultdict(lambda: True)
    meta = {}
    for line in lines:
        if line.get("item") in builder.local_items:
            continue
        key, values = builder.dimension(row, line)
        amounts[key] += values["amount_cents"]
        meta[key] = values
        if values["rebate_known"]:
            rebates[key] += values["rebate_cents"]
        else:
            rebate_known[key] = False
        if not values["colony_known"]:
            colony_known[key] = False
        elif line.get("basis") in {"per_colony", "both"}:
            count = line.get("colony_count")
            colonies[key] += count if type(count) is int and count >= 0 else 0
    return amounts, colonies, meta, rebates, rebate_known, colony_known


def _line_delta(builder, row, previous, lines):
    (
        old_map, old_colony, old_meta, old_rebates, old_rebate_known, old_colony_known,
    ) = _line_maps(builder, row, previous)
    (
        new_map, new_colony, new_meta, new_rebates, new_rebate_known, new_colony_known,
    ) = _line_maps(builder, row, lines)
    for key in sorted(set(old_map) | set(new_map)):
        delta = new_map[key] - old_map[key]
        colony_delta = new_colony[key] - old_colony[key]
        rebate_delta = new_rebates[key] - old_rebates[key]
        known_changed = old_rebate_known[key] != new_rebate_known[key]
        colony_changed = old_colony_known[key] != new_colony_known[key]
        if not delta and not colony_delta and not rebate_delta \
                and not known_changed and not colony_changed:
            continue
        values = dict(new_meta.get(key) or old_meta[key])
        known = old_rebate_known[key] and new_rebate_known[key]
        if not known:
            values["rebate_known"] = False
            values["rebate_cents"] = 0
        colony_known = old_colony_known[key] and new_colony_known[key]
        values["colony_known"] = colony_known
        builder.register(values)
        _package_add(
            builder.packages, key, values,
            (delta, colony_delta, rebate_delta, colony_known), "correction",
        )


def _package_current(builder, year, *, snapshot_loader=snapshot_rows):
    count = 0
    for row in snapshot_loader(year):
        count += len(row["effective_lines"])
        if count > MAX_LINES:
            raise ValidationError("Auswertungsgrenze für Tarifpositionen überschritten.")
        _line_units(builder, row, row["effective_lines"], origin="new")


def _package_since(builder, year, since):
    assessment_rows = list(
        AnnualAssessment.objects.filter(campaign=year).order_by("pk").values(
            "pk", "lines", "created_at", "type_version__membership_type__name",
        )[:MAX_ASSESSMENTS + 1],
    )
    if len(assessment_rows) > MAX_ASSESSMENTS:
        raise ValidationError("Auswertungsgrenze überschritten; keine unvollständige Summe.")
    size = sum(len(row["lines"]) for row in assessment_rows)
    if size > MAX_LINES:
        raise ValidationError("Auswertungsgrenze für Tarifpositionen überschritten.")
    assessment_ids = [row["pk"] for row in assessment_rows]
    by_assessment = defaultdict(list)
    corrections = (
        AnnualCorrection.objects.filter(assessment_id__in=assessment_ids)
        .order_by("assessment_id", "pk")
        .values("assessment_id", "lines", "created_at")
    )
    for correction in corrections.iterator(chunk_size=256):
        size += len(correction["lines"])
        if size > MAX_LINES:
            raise ValidationError("Auswertungsgrenze für Tarifpositionen überschritten.")
        by_assessment[correction["assessment_id"]].append(correction)
    for row in assessment_rows:
        type_row = {"type_version__membership_type__name":
                    row["type_version__membership_type__name"]}
        previous = row["lines"]
        if _local_created_date(row["created_at"]) >= since:
            _line_units(builder, type_row, row["lines"], origin="new")
        for correction in by_assessment.get(row["pk"], []):
            if _local_created_date(correction["created_at"]) >= since:
                _line_delta(builder, type_row, previous, correction["lines"])
            previous = correction["lines"]


def _package_result(builder):
    rows = []
    for _key, values in sorted(
        builder.packages.items(),
        key=lambda item: (
            item[1]["recipient"].casefold(), item[1]["group"].casefold(),
            item[1]["required"], item[1]["item_label"].casefold(), item[0],
        ),
    ):
        rows.append({
            **values,
            "rebate_label": presentation.money(values["rebate_cents"])
            if values["rebate_known"] else "unbekannt",
            "colony_label": str(values["colony_delta"])
            if values["colony_known"] else "unbekannt",
            "delta_label": presentation.money(values["delta_cents"]),
        })
    total = sum(row["delta_cents"] for row in rows)
    return {"rows": rows, "total_delta_cents": total, "total_delta_label": presentation.money(total)}


def package_rows(
    year, *, since=None, snapshot_loader=snapshot_rows,
    max_recipients=MAX_ASSOCIATION_RECIPIENTS,
):
    """Aggregated, non-personal Nachmeldepaket from booked assessments/corrections."""
    builder = _PackageBuilder(_recipient_lookup(), _local_fee_items(), max_recipients)
    if since is None:
        _package_current(builder, year, snapshot_loader=snapshot_loader)
    else:
        _package_since(builder, year, since)
    return _package_result(builder)
