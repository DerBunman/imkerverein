"""Annual contribution projection and explicit manual external evidence (#96).

Historical assessment snapshots (base assessment plus latest correction) remain
the sole source for calculated association obligations. Remittances, external
invoices and append-only adjustments are documented manual evidence; they never
create a second payment ledger, transfer money or send anything externally.
"""
import csv
import hashlib
import io
import json
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django import forms
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, OuterRef, Q, Subquery, Sum
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods, require_safe

from accounts import role_admin
from cashbook import access as cashbook_access
from members import import_csv, member_admin
from members.models import ColonyReportingYear
from payments import access

from . import presentation
from .models import (
    AnnualAssessment,
    AnnualCorrection,
    AssociationAudit,
    AssociationEvidence,
    AssociationEvidenceAdjustment,
    AssociationExportRun,
    FeeItem,
    FeeRecipient,
)

MAX_ASSESSMENTS = 250
MAX_LINES = 100000
MAX_ASSOCIATION_RECIPIENTS = 100
MAX_RECIPIENT_VARIANTS = 400
MAX_EXPORT_ROWS = 2000
MAX_EXPORT_BYTES = 2 * 1024 * 1024
MAX_CENTS = 10**12
MAX_REBATE_CENTS = 1_000_000_000
MAX_REASON_LENGTH = 300
MAX_RECIPIENT_LENGTH = 180


def position_key(recipient, item, label):
    """Stable identity of a snapshot group, including historical labels."""
    raw = json.dumps([recipient, item, label], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def snapshot_rows(year, *, details=False, as_of=None):
    latest = AnnualCorrection.objects.filter(assessment_id=OuterRef("pk")).order_by("-pk")
    query = AnnualAssessment.objects.filter(campaign=year)
    if as_of is not None:
        latest = latest.filter(created_at__date__lte=as_of)
        query = query.filter(created_at__date__lte=as_of)
    query = query.annotate(
        current_lines=Subquery(latest.values("lines")[:1]),
        current_count=Subquery(latest.values("colony_revision__count")[:1]),
    )
    fields = ["lines", "current_lines", "colony_revision__count", "current_count",
              "created_at", "type_version__membership_type__name",
              "type_version__membership_type__statutory_class"]
    if details:
        query = query.annotate(
            correction_id=Subquery(latest.values("pk")[:1]),
            correction_at=Subquery(latest.values("created_at")[:1]),
        ).order_by("member__family_name", "member__given_names", "member__organization_name", "pk")
        fields += ["pk", "member__member_number", "member__person_kind", "member__given_names",
                   "member__family_name", "member__organization_name",
                   "correction_id", "correction_at"]
    else:
        query = query.order_by("pk")
    rows = list(query.values(*fields)[:MAX_ASSESSMENTS + 1])
    if len(rows) > MAX_ASSESSMENTS:
        raise ValidationError("Auswertungsgrenze überschritten; keine unvollständige Summe.")
    size = 0
    for row in rows:
        corrected = row["current_lines"] is not None
        row["effective_lines"] = row["current_lines"] if corrected else row["lines"]
        row["effective_count"] = row["current_count"] if corrected else row["colony_revision__count"]
        size += len(row["effective_lines"])
        if size > MAX_LINES:
            raise ValidationError("Auswertungsgrenze für Tarifpositionen überschritten.")
    return rows


def normalize_recipient(value):
    return " ".join(str(value or "").replace("\u00a0", " ").split()).casefold()


def _recipient_lookup():
    rows = list(FeeRecipient.objects.values_list("key", "name"))
    lookup = {
        normalize_recipient(name): (f"recipient:{key}", name) for key, name in rows
    }
    for key, name in rows:
        lookup.setdefault(normalize_recipient(key), (f"recipient:{key}", name))
    return lookup


def _resolve_recipient(value, lookup):
    raw = " ".join(str(value or "").replace("\u00a0", " ").split())
    normalized = normalize_recipient(raw)
    if normalized in lookup:
        return lookup[normalized]
    return f"name:{normalized}", raw


def _local_fee_items():
    return set(FeeItem.objects.filter(key="LOCAL_CLUB").values_list("pk", flat=True))


def _register_recipient(seen, names, identity, display, max_recipients):
    if identity in seen:
        return
    if len(seen) >= max_recipients:
        raise ValidationError(
            f"Mehr als {max_recipients} Verbandsempfänger; keine unvollständige Summe.",
        )
    seen.add(identity)
    names.setdefault(identity, display)


def _line_required(line):
    value = line.get("required")
    if value is True:
        return "required", "Pflichtbeitrag"
    if value is False:
        return "optional", "Zusatzbeitrag"
    return "unknown", "Unbekannt"


def _line_rebate(line):
    if "district_rebate_cents" not in line:
        return False, 0
    value = line["district_rebate_cents"]
    if type(value) is not int or value < 0 or value > MAX_REBATE_CENTS:
        return False, 0
    return True, value


def _line_amount_cents(line):
    value = line.get("amount_cents")
    if type(value) is not int or value < 0 or value > MAX_CENTS:
        raise ValidationError(
            "Tarifposition ohne bekannten Betrag; keine unvollständige Summe.",
        )
    return value


def _local_created_date(value):
    if timezone.is_naive(value):
        value = timezone.make_aware(value, timezone.get_current_timezone())
    return timezone.localtime(value).date()


def _line_group(row, line):
    """Stable historical membership-type dimension captured in the snapshot."""
    fallback = row.get("type_version__membership_type__name") or "Unbekannt"
    name = line.get("membership_type_name")
    type_id = line.get("membership_type_id")
    if name or type_id is not None:
        display = name or fallback
        key = (
            f"type:{type_id}:{normalize_recipient(display)}"
            if type_id is not None else f"name:{normalize_recipient(display)}"
        )
        return key, display
    return f"legacy:{fallback}", fallback


def _billed_projection(rows, lookup, local_items, max_recipients):
    """Billed obligation, rebate information and dimensional breakdown from one snapshot."""
    billed = defaultdict(int)
    names = {}
    seen = set()
    rebates = defaultdict(lambda: {"known": True, "cents": 0})
    breakdown = {}
    for row in rows:
        for line in row.get("effective_lines", []):
            if line.get("item") in local_items:
                continue
            group_key, group_name = _line_group(row, line)
            identity, display = _resolve_recipient(line.get("recipient", ""), lookup)
            _register_recipient(seen, names, identity, display, max_recipients)
            amount = _line_amount_cents(line)
            billed[identity] += amount
            rebate_known, rebate_cents = _line_rebate(line)
            if not rebate_known:
                rebates[identity]["known"] = False
            else:
                rebates[identity]["cents"] += rebate_cents
            required_key, required_label = _line_required(line)
            item_label = line.get("label") or "Unbenannte Position"
            key = (identity, group_key, required_key, item_label)
            entry = breakdown.setdefault(key, {
                "identity": identity, "recipient": display, "group": group_name,
                "group_key": group_key,
                "required": required_key, "required_label": required_label,
                "item_label": item_label, "gross_cents": 0, "members": 0,
                "colonies": 0, "colonies_unknown": 0, "rebate_cents": 0,
                "rebate_known": True,
            })
            entry["gross_cents"] += amount
            entry["members"] += 1
            if line.get("basis") in {"per_colony", "both"}:
                count = line.get("colony_count")
                if type(count) is int and count >= 0:
                    entry["colonies"] += count
                else:
                    entry["colonies_unknown"] += 1
            if not rebate_known:
                entry["rebate_known"] = False
            else:
                entry["rebate_cents"] += rebate_cents
    return {
        "billed": billed, "names": names, "seen": seen, "rebates": rebates,
        "breakdown": breakdown,
    }


@dataclass
class _RecipientState:
    lookup: dict
    names: dict
    seen: set
    max_recipients: int


def _evidence_groups(year, kind, evidence_as_of, state):
    """Net documented evidence grouped by liability recipient, with actual payment paths."""
    names, seen, max_recipients = state.names, state.seen, state.max_recipients
    evidence = AssociationEvidence.objects.filter(campaign=year, kind=kind)
    if evidence_as_of is not None:
        evidence = evidence.filter(
            Q(occurred_on__lte=evidence_as_of)
            | Q(occurred_on__isnull=True, created_at__date__lte=evidence_as_of),
        )
    evidence_rows = list(
        evidence.values("liability_recipient", "recipient").annotate(total=Sum("amount_cents"))
        .order_by("liability_recipient", "recipient")[:MAX_RECIPIENT_VARIANTS + 1]
    )
    adjustments = AssociationEvidenceAdjustment.objects.filter(
        evidence__campaign=year, evidence__kind=kind,
    )
    if evidence_as_of is not None:
        adjustments = adjustments.filter(
            occurred_on__lte=evidence_as_of,
        ).filter(
            Q(evidence__occurred_on__lte=evidence_as_of)
            | Q(evidence__occurred_on__isnull=True,
                evidence__created_at__date__lte=evidence_as_of),
        )
    adjustment_rows = list(
        adjustments.values(
            "evidence__liability_recipient", "evidence__recipient",
        ).annotate(total=Sum("amount_delta_cents"))
        .order_by("evidence__liability_recipient", "evidence__recipient")[:MAX_RECIPIENT_VARIANTS + 1]
    )
    if len(evidence_rows) > MAX_RECIPIENT_VARIANTS or len(adjustment_rows) > MAX_RECIPIENT_VARIANTS:
        raise ValidationError(
            f"Mehr als {MAX_RECIPIENT_VARIANTS} Empfängerschreibweisen; keine unvollständige Summe.",
        )
    result = {}
    actual_paths = defaultdict(lambda: defaultdict(int))

    def add(liability_value, actual_value, total):
        liability_name = str(liability_value or "").strip() or str(actual_value or "")
        identity, display = _resolve_recipient(liability_name, state.lookup)
        _register_recipient(seen, names, identity, display, max_recipients)
        result[identity] = result.get(identity, 0) + (total or 0)
        path_identity, path_display = _resolve_recipient(actual_value, state.lookup)
        actual_paths[identity][path_display or display] += total or 0

    for row in evidence_rows:
        add(row["liability_recipient"], row["recipient"], row["total"])
    for row in adjustment_rows:
        add(
            row["evidence__liability_recipient"], row["evidence__recipient"], row["total"],
        )
    return result, {identity: dict(paths) for identity, paths in actual_paths.items()}


def _payment_status(billed, paid):
    if paid > billed:
        return "overpaid", "Überzahlung"
    if billed == 0 and paid == 0:
        return "settled", "Ausgeglichen"
    if paid == 0:
        return "open", "Offen"
    if paid < billed:
        return "partial", "Teilweise abgeführt"
    return "settled", "Ausgeglichen"


def _liability_rows_from_projection(year, projection, *, evidence_as_of, max_recipients):
    lookup = _recipient_lookup()
    state = _RecipientState(
        lookup=lookup, names=dict(projection["names"]), seen=set(projection["seen"]),
        max_recipients=max_recipients,
    )
    remitted, remitted_paths = _evidence_groups(
        year, AssociationEvidence.Kind.REMITTANCE, evidence_as_of, state,
    )
    invoices, invoice_paths = _evidence_groups(
        year, AssociationEvidence.Kind.INVOICE, evidence_as_of, state,
    )
    names, seen = state.names, state.seen
    identities = sorted(seen, key=lambda key: (names.get(key, "").casefold(), key))
    result = []
    for identity in identities:
        due = projection["billed"].get(identity, 0)
        paid = remitted.get(identity, 0)
        rebate = projection["rebates"].get(identity, {"known": True, "cents": 0})
        invoice_documented = identity in invoices
        invoice = invoices.get(identity, 0) if invoice_documented else None
        status, status_label = _payment_status(due, paid)
        path_items = [
            {"recipient": name, "cents": cents, "label": presentation.money(cents)}
            for name, cents in sorted(remitted_paths.get(identity, {}).items())
        ]
        invoice_items = [
            {"recipient": name, "cents": cents, "label": presentation.money(cents)}
            for name, cents in sorted(invoice_paths.get(identity, {}).items())
        ]
        result.append({
            "identity": identity,
            "recipient": names.get(identity, identity),
            "billed_cents": due,
            "remitted_cents": paid,
            "open_cents": max(due - paid, 0),
            "overpaid_cents": max(paid - due, 0),
            "rebate_cents": rebate["cents"] if rebate["known"] else None,
            "rebate_known": rebate["known"],
            "invoice_cents": invoice,
            "invoice_documented": invoice_documented,
            "invoice_difference_cents": (invoice - due) if invoice_documented else None,
            "payment_paths": path_items,
            "payment_paths_label": "; ".join(
                f"{item['recipient']}: {item['label']}" for item in path_items
            ) or "—",
            "invoice_paths": invoice_items,
            "invoice_paths_label": "; ".join(
                f"{item['recipient']}: {item['label']}" for item in invoice_items
            ) or "—",
            "status": status,
            "status_label": status_label,
        })
    return result


def association_liability_rows(
    year, *, snapshot_as_of=None, evidence_as_of=None,
    max_recipients=MAX_ASSOCIATION_RECIPIENTS,
):
    """Group Soll/Ist by stable recipient identity, normalized fallback name."""
    rows = snapshot_rows(year) if snapshot_as_of is None else snapshot_rows(year, as_of=snapshot_as_of)
    projection = _billed_projection(
        rows, _recipient_lookup(), _local_fee_items(), max_recipients,
    )
    return _liability_rows_from_projection(
        year, projection, evidence_as_of=evidence_as_of, max_recipients=max_recipients,
    )


def summarize(year):
    rows = snapshot_rows(year)
    groups = defaultdict(lambda: defaultdict(lambda: {"amount": 0, "members": 0, "colonies": 0}))
    colonies = missing = 0
    for row in rows:
        count = row["effective_count"]
        if count is None:
            missing += 1
        else:
            colonies += count
        for line in row["effective_lines"]:
            item = groups[line["recipient"]][(line["item"], line["label"])]
            item["amount"] += _line_amount_cents(line)
            item["members"] += 1
            if line["basis"] in {"per_colony", "both"}:
                item["colonies"] += line["colony_count"] or 0
    return {
        "members": len(rows), "colonies": colonies, "missing_counts": missing,
        "groups": [{"recipient": recipient, "cents": sum(v["amount"] for v in items.values()),
                    "total": presentation.money(sum(v["amount"] for v in items.values())),
                    "items": [{"label": label, "key": position_key(recipient, item_id, label),
                               **values, "total": presentation.money(values["amount"])}
                              for (item_id, label), values in sorted(items.items())]}
                   for recipient, items in sorted(groups.items())],
    }


def association_accountability(year, *, as_of=None):
    """Complete Soll/Ist, dimensional breakdown, deviation check and package."""
    rows = snapshot_rows(year) if as_of is None else snapshot_rows(year, as_of=as_of)
    lookup = _recipient_lookup()
    projection = _billed_projection(rows, lookup, _local_fee_items(), MAX_ASSOCIATION_RECIPIENTS)
    liabilities = _liability_rows_from_projection(
        year, projection, evidence_as_of=as_of, max_recipients=MAX_ASSOCIATION_RECIPIENTS,
    )
    by_identity = {row["identity"]: row for row in liabilities}
    breakdown = []
    for _key, values in sorted(
        projection["breakdown"].items(),
        key=lambda item: (
            item[1]["recipient"].casefold(), item[1]["group"].casefold(),
            item[1]["required"], item[1]["item_label"].casefold(), item[0],
        ),
    ):
        recipient_row = by_identity.get(values["identity"], {})
        breakdown.append({
            **values,
            "gross_label": presentation.money(values["gross_cents"]),
            "rebate_label": (presentation.money(values["rebate_cents"])
                             if values["rebate_known"] else "unbekannt"),
            "recipient_status": recipient_row.get("status", "unbekannt"),
            "recipient_status_label": recipient_row.get("status_label", "Unbekannt"),
            "remitted_label": presentation.money(recipient_row.get("remitted_cents")),
            "open_label": presentation.money(recipient_row.get("open_cents")),
        })
    for row in liabilities:
        row["billed_label"] = presentation.money(row["billed_cents"])
        row["remitted_label"] = presentation.money(row["remitted_cents"])
        row["open_label"] = presentation.money(row["open_cents"])
        row["overpaid_label"] = presentation.money(row["overpaid_cents"])
        row["rebate_label"] = (
            presentation.money(row["rebate_cents"]) if row["rebate_known"] else "unbekannt"
        )
        row["invoice_label"] = (
            presentation.money(row["invoice_cents"]) if row["invoice_documented"] else "nicht dokumentiert"
        )
        row["invoice_difference_label"] = (
            presentation.money(row["invoice_difference_cents"])
            if row["invoice_documented"] else "—"
        )
        row["deviation"] = bool(
            row["overpaid_cents"]
            or (row["invoice_documented"] and row["invoice_difference_cents"])
            or row["open_cents"]
        )
    rebate_known = all(row["rebate_known"] for row in liabilities)
    rebate_total = sum(row["rebate_cents"] or 0 for row in liabilities) if rebate_known else None
    totals = {
        "gross_cents": sum(row["billed_cents"] for row in liabilities),
        "remitted_cents": sum(row["remitted_cents"] for row in liabilities),
        "open_cents": sum(row["open_cents"] for row in liabilities),
        "overpaid_cents": sum(row["overpaid_cents"] for row in liabilities),
        "rebate_cents": rebate_total,
        "rebate_known": rebate_known,
    }
    for key in ("gross_cents", "remitted_cents", "open_cents", "overpaid_cents"):
        totals[key.replace("_cents", "_label")] = presentation.money(totals[key])
    totals["rebate_label"] = presentation.money(rebate_total) if rebate_known else "unbekannt"
    for row in breakdown:
        row["recipient_status_label"] = by_identity.get(
            row["identity"], {},
        ).get("status_label", "Unbekannt")
    deviations = [row for row in liabilities if row["deviation"]
                  or row["invoice_documented"] and row["invoice_difference_cents"]]
    return {
        "rows": liabilities, "breakdown": breakdown, "deviations": deviations,
        "totals": totals,
    }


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
    def __init__(self, lookup, local_items):
        self.lookup = lookup
        self.local_items = local_items
        self.packages = {}
        self.names = {}
        self.seen = set()

    def dimension(self, row, line):
        return _package_line_dimension(row, line, self.lookup)

    def register(self, values):
        _register_recipient(
            self.seen, self.names, values["identity"], values["recipient"],
            MAX_ASSOCIATION_RECIPIENTS,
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


def _package_current(builder, year):
    count = 0
    for row in snapshot_rows(year):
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


def package_rows(year, *, since=None):
    """Aggregated, non-personal Nachmeldepaket from booked assessments/corrections."""
    builder = _PackageBuilder(_recipient_lookup(), _local_fee_items())
    if since is None:
        _package_current(builder, year)
    else:
        _package_since(builder, year, since)
    return _package_result(builder)


def position_details(year, key):
    """Use exactly the same latest booked snapshot as the totals, not live reports."""
    entries = []
    position = None
    for row in snapshot_rows(year, details=True):
        for line in row["effective_lines"]:
            if position_key(line["recipient"], line["item"], line["label"]) != key:
                continue
            position = (line["recipient"], line["label"])
            name = row["member__organization_name"] if row["member__person_kind"] == "legal" else (
                f'{row["member__given_names"]} {row["member__family_name"]}'.strip()
            )
            entries.append({
                "name": name, "number": row["member__member_number"], "assessment_id": row["pk"],
                "count": row["effective_count"], "line": presentation.assessment_line(line),
                "corrected": row["correction_id"] is not None,
                "booked_at": row["correction_at"] or row["created_at"],
            })
    if position is None:
        raise Http404
    return {
        "recipient": position[0], "label": position[1], "entries": entries,
        "total": presentation.money(sum(entry["line"]["amount_cents"] for entry in entries)),
        "colonies": sum((entry["line"]["colony_count"] or 0) for entry in entries
                        if entry["line"]["basis"] in {"per_colony", "both"}),
    }


@never_cache
@require_safe
def position(request, year, key):
    access.require(request)
    if len(key) != 64 or any(char not in "0123456789abcdef" for char in key):
        raise Http404
    campaign = get_object_or_404(ColonyReportingYear, pk=year)
    try:
        detail = position_details(campaign, key)
    except ValidationError as error:
        return HttpResponse(" ".join(error.messages), status=400, content_type="text/plain")
    page = Paginator(detail["entries"], 25).get_page(request.GET.get("page"))
    context = {"year": campaign, "detail": detail, "page": page, "position_key": key}
    if request.headers.get("X-Association-Drilldown") == "1":
        response = render(request, "fees/association_position_content.html", context)
        response["X-Association-Drilldown"] = "1"
        return response
    return render(request, "fees/association_position.html", context)


class EvidenceForm(forms.Form):
    kind = forms.ChoiceField(label="Vorgang", choices=AssociationEvidence.Kind.choices)
    liability_recipient = forms.CharField(
        label="Verbindlichkeitsempfänger (wirtschaftlicher Empfänger)",
        max_length=180, required=False,
        help_text="Empfänger aus der Abrechnung, dem die Zahlung zugeordnet wird. Leer = wie tatsächlicher Empfänger.",
    )
    recipient = forms.CharField(
        label="Tatsächlicher Zahlungsempfänger / Zahlungsweg", max_length=180,
    )
    reference = forms.CharField(label="Externe Belegreferenz / Nachweis", max_length=160)
    occurred_on = forms.DateField(label="Tatsächliches Datum",
                                  widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    amount = forms.DecimalField(label="Betrag in EUR", required=False,
                                min_value=Decimal("0.01"), max_digits=12, decimal_places=2)
    reason = forms.CharField(label="Grund / Verwendungszweck", max_length=300)
    confirm = forms.BooleanField(label="Externen Vorgang tatsächlich durchgeführt und geprüft")

    def clean(self):
        data = super().clean()
        if not data.get("liability_recipient"):
            for alias in ("economic_recipient", "obligation_recipient", "debtor_recipient"):
                alias_value = str(self.data.get(alias) or "").strip()
                if alias_value:
                    data["liability_recipient"] = alias_value
                    break
        if data.get("occurred_on") and data["occurred_on"] > timezone.localdate():
            self.add_error("occurred_on", "Das Datum darf nicht in der Zukunft liegen.")
        if data.get("kind") == AssociationEvidence.Kind.REPORT and data.get("amount") is not None:
            self.add_error("amount", "Eine Meldung ist keine Zahlung.")
        if data.get("kind") in {AssociationEvidence.Kind.REMITTANCE, AssociationEvidence.Kind.INVOICE} \
                and data.get("amount") is None:
            self.add_error("amount", "Bitte tatsächlichen Zahlbetrag angeben.")
        return data


class AdjustmentForm(forms.Form):
    submission_id = forms.UUIDField(widget=forms.HiddenInput)
    expected_net_cents = forms.IntegerField(
        widget=forms.HiddenInput, required=True, min_value=0,
    )
    expected_adjustment_count = forms.IntegerField(
        widget=forms.HiddenInput, required=True, min_value=0,
    )
    amount_delta = forms.DecimalField(
        label="Betragsdifferenz in EUR (Nachtrag positiv, Gegenbetrag negativ)",
        min_value=Decimal("-10000000000"), max_value=Decimal("10000000000"),
        max_digits=14, decimal_places=2,
    )
    occurred_on = forms.DateField(
        label="Tatsächliches Korrekturdatum",
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
    )
    reference = forms.CharField(label="Externe Belegreferenz der Korrektur", max_length=160)
    reason = forms.CharField(label="Grund der Korrektur", max_length=300)
    confirm = forms.BooleanField(label="Gegen-/Nachtrag tatsächlich belegt und geprüft")

    def clean(self):
        data = super().clean()
        if data.get("occurred_on") and data["occurred_on"] > timezone.localdate():
            self.add_error("occurred_on", "Das Datum darf nicht in der Zukunft liegen.")
        if data.get("amount_delta") == 0:
            self.add_error("amount_delta", "Die Differenz darf nicht 0,00 EUR sein.")
        return data


@transaction.atomic
def record_evidence(request, year, data):
    role_admin.lock_control()
    actor = member_admin.actor_for(request, lock=True)
    access.require(request, manage=True)
    if actor is None:
        raise PermissionDenied
    year = ColonyReportingYear.objects.select_for_update().get(pk=year.pk)
    key = {name: data[name] for name in ("kind", "recipient", "reference")}
    liability_recipient = str(data.get("liability_recipient") or "").strip()
    if len(liability_recipient) > MAX_RECIPIENT_LENGTH:
        raise ValidationError("Verbindlichkeitsempfänger darf maximal 180 Zeichen lang sein.")
    amount = int((data["amount"] * 100).to_integral_exact()) if data["amount"] is not None else None
    reason = str(data.get("reason") or "").strip()
    if len(reason) > MAX_REASON_LENGTH:
        raise ValidationError("Grund darf maximal 300 Zeichen lang sein.")
    existing = AssociationEvidence.objects.filter(campaign=year, **key).first()
    if existing:
        if existing.amount_cents != amount or existing.occurred_on != data["occurred_on"]:
            raise ValidationError("Belegreferenz bereits mit abweichenden Angaben erfasst.")
        if existing.liability_recipient != liability_recipient:
            raise ValidationError(
                "Belegreferenz bereits mit abweichendem Verbindlichkeitsempfänger erfasst.",
            )
        if reason and existing.reason and existing.reason != reason:
            raise ValidationError("Belegreferenz bereits mit abweichendem Grund erfasst.")
        return existing
    if not reason:
        raise ValidationError("Bitte einen Grund für den neuen Verbandsnachweis angeben.")
    evidence = AssociationEvidence.objects.create(
        campaign=year, **key, liability_recipient=liability_recipient,
        occurred_on=data["occurred_on"], amount_cents=amount,
        reason=reason, submission_id=uuid.uuid4(), snapshot=summarize(year), actor=actor,
    )
    AssociationAudit.objects.create(
        campaign=year, evidence=evidence, actor=actor, action="evidence_create", reason=reason,
        details={
            "kind": evidence.kind, "recipient": evidence.recipient,
            "liability_recipient": evidence.liability_recipient,
            "reference": evidence.reference, "occurred_on": evidence.occurred_on.isoformat(),
            "amount_cents": evidence.amount_cents,
        },
    )
    return evidence


def _parse_cents(value):
    if value is None:
        return 0
    return int((value * 100).to_integral_exact())


def _adjustment_values(data, evidence):
    if data["occurred_on"] < evidence.occurred_on:
        raise ValidationError("Das Korrekturdatum darf nicht vor dem ursprünglichen Nachweis liegen.")
    delta = _parse_cents(data["amount_delta"])
    if not -MAX_CENTS <= delta <= MAX_CENTS or delta == 0:
        raise ValidationError("Ungültige Betragsdifferenz.")
    reference = str(data["reference"]).strip()
    reason = str(data["reason"]).strip()
    if not reference or not reason:
        raise ValidationError("Belegreferenz und Grund der Korrektur sind erforderlich.")
    return delta, reference, reason


def _replayed_adjustment(evidence, actor, data, values):
    delta, reference, reason = values
    submission_id = data["submission_id"]
    existing = AssociationEvidenceAdjustment.objects.filter(submission_id=submission_id).first()
    if existing is None:
        return None
    expected = {
        "evidence_id": evidence.pk, "amount_delta_cents": delta,
        "occurred_on": data["occurred_on"], "reference": reference,
        "reason": reason, "actor_id": actor.pk,
    }
    if any(getattr(existing, key) != value for key, value in expected.items()):
        raise ValidationError("Vorgangsreferenz wurde bereits mit anderen Angaben verwendet.")
    return existing


def _validate_adjustment_sequence(evidence, adjustments, candidate):
    delta, occurred_on = candidate
    events = [
        (evidence.occurred_on, 0, 0, evidence.amount_cents),
        *[
            (adjustment.occurred_on, 1, adjustment.pk, adjustment.amount_delta_cents)
            for adjustment in adjustments
        ],
        (occurred_on, 2, 0, delta),
    ]
    events.sort(key=lambda item: (item[0], item[1], item[2]))
    balance = 0
    for _date, _order, _pk, amount in events:
        balance += amount
        if balance < 0:
            raise ValidationError(
                "Rückdatierte Korrektur würde einen Zwischen- oder Endsaldo negativ machen.",
            )
        if balance > MAX_CENTS:
            raise ValidationError("Korrigierter Nachweis überschreitet den zulässigen Höchstbetrag.")
    return balance


@transaction.atomic
def record_evidence_adjustment(request, campaign, evidence, data):
    role_admin.lock_control()
    actor = member_admin.actor_for(request, lock=True)
    access.require(request, manage=True)
    if actor is None:
        raise PermissionDenied
    campaign = ColonyReportingYear.objects.select_for_update().get(pk=campaign.pk)
    evidence = AssociationEvidence.objects.select_for_update().filter(
        pk=evidence.pk, campaign=campaign,
    ).first()
    if evidence is None:
        raise Http404
    if evidence.kind == AssociationEvidence.Kind.REPORT:
        raise ValidationError("Eine Meldung ist kein Geldbetrag und kann nicht betragsmäßig korrigiert werden.")
    if "expected_net_cents" not in data or "expected_adjustment_count" not in data:
        raise ValidationError(
            "Bestätigter Ausgangsstand fehlt. Bitte Seite neu laden und erneut bestätigen.",
        )
    expected_net = data["expected_net_cents"]
    expected_count = data["expected_adjustment_count"]
    if (
        type(expected_net) is not int or type(expected_count) is not int
        or expected_net < 0 or expected_count < 0
    ):
        raise ValidationError(
            "Bestätigter Ausgangsstand ist ungültig. Bitte Seite neu laden.",
        )
    values = _adjustment_values(data, evidence)
    delta, reference, reason = values
    replayed = _replayed_adjustment(evidence, actor, data, values)
    if replayed is not None:
        return replayed
    existing_adjustments = list(
        evidence.adjustments.all().order_by("occurred_on", "pk"),
    )
    current_total = evidence.amount_cents + sum(
        adjustment.amount_delta_cents for adjustment in existing_adjustments
    )
    if expected_net != current_total or expected_count != len(existing_adjustments):
        raise ValidationError(
            "Der Ausgangsstand des Nachweises hat sich geändert. Bitte Seite neu laden.",
        )
    duplicate = evidence.adjustments.filter(reference=reference).first()
    if duplicate is not None:
        if (
            duplicate.amount_delta_cents == delta
            and duplicate.occurred_on == data["occurred_on"]
            and duplicate.reason == reason
        ):
            return duplicate
        raise ValidationError(
            "Belegreferenz der Korrektur bereits mit abweichenden Angaben erfasst.",
        )
    new_total = _validate_adjustment_sequence(
        evidence, existing_adjustments, (delta, data["occurred_on"]),
    )
    adjustment = AssociationEvidenceAdjustment.objects.create(
        evidence=evidence, submission_id=data["submission_id"], amount_delta_cents=delta,
        occurred_on=data["occurred_on"], reference=reference, reason=reason, actor=actor,
    )
    AssociationAudit.objects.create(
        campaign=campaign, evidence=evidence, adjustment=adjustment, actor=actor,
        action="evidence_adjust", reason=reason,
        details={
            "evidence_id": evidence.pk, "reference": reference,
            "occurred_on": adjustment.occurred_on.isoformat(),
            "amount_delta_cents": delta,
            "before_cents": current_total, "after_cents": new_total,
        },
    )
    return adjustment


@never_cache
@csrf_protect
@require_http_methods(["GET", "HEAD", "POST"])
def index(request):
    granted = access.require(request, manage=request.method == "POST")
    years = list(ColonyReportingYear.objects.order_by("-year")[:100])
    chosen = request.GET.get("jahr")
    year = next((item for item in years if str(item.pk) == chosen), None) if chosen else (years[0] if years else None)
    if chosen and year is None:
        return render(request, "fees/association.html", {"years": years, "error": "Ungültiges Meldejahr."}, status=400)
    try:
        summary = summarize(year) if year else None
    except ValidationError as error:
        return render(request, "fees/association.html", {"years": years, "year": year,
                      "error": " ".join(error.messages)}, status=400)
    form = EvidenceForm(request.POST if request.method == "POST" else None)
    if request.method == "POST":
        if year is None:
            return HttpResponse("Meldejahr fehlt.", status=400)
        if form.is_valid():
            try:
                record_evidence(request, year, form.cleaned_data)
            except ValidationError as error:
                form.add_error(None, error)
            else:
                return redirect(request.path + f"?jahr={year.pk}")
    adjustments = AssociationEvidenceAdjustment.objects.filter(evidence__campaign=year)
    evidence = (AssociationEvidence.objects.filter(campaign=year).select_related("actor")
                .prefetch_related("adjustments").order_by("-pk")) if year else AssociationEvidence.objects.none()
    page = Paginator(evidence, 25).get_page(request.GET.get("page"))
    adjustment_totals = {
        row["evidence_id"]: row["total"] or 0
        for row in adjustments.values("evidence_id").annotate(total=Sum("amount_delta_cents"))
    }
    for entry in page:
        entry.adjustment_total = adjustment_totals.get(entry.pk, 0)
        entry.net_cents = (entry.amount_cents + entry.adjustment_total
                           if entry.amount_cents is not None else None)
        entry.amount_label = presentation.money(entry.amount_cents) if entry.amount_cents is not None else "—"
        entry.net_label = presentation.money(entry.net_cents) if entry.net_cents is not None else "—"
        entry.adjustments_list = list(entry.adjustments.all())
    return render(request, "fees/association.html", {
        "years": years, "year": year, "summary": summary, "evidence": page,
        "form": form, "can_manage": access.MANAGE in granted,
        "can_export": cashbook_access.can_export(request),
        "year_query": f"jahr={year.pk}" if year else "",
    }, status=400 if request.method == "POST" else 200)


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def evidence_adjust(request, year, evidence_id):
    granted = access.require(request, manage=request.method == "POST")
    if request.method == "POST" and access.MANAGE not in granted:
        raise PermissionDenied
    campaign = get_object_or_404(ColonyReportingYear, pk=year)
    evidence = get_object_or_404(
        AssociationEvidence.objects.select_related("actor", "campaign"),
        pk=evidence_id, campaign=campaign,
    )
    adjustment_aggregate = evidence.adjustments.aggregate(
        total=Sum("amount_delta_cents"), count=Count("pk"),
    )
    adjustment_total = adjustment_aggregate["total"] or 0
    adjustment_count = adjustment_aggregate["count"] or 0
    initial = {
        "submission_id": str(uuid.uuid4()),
        "expected_adjustment_count": adjustment_count,
        "expected_net_cents": (
            evidence.amount_cents + adjustment_total
            if evidence.amount_cents is not None else None
        ),
    }
    form = AdjustmentForm(request.POST if request.method == "POST" else None, initial=initial)
    if request.method == "POST" and form.is_valid():
        try:
            record_evidence_adjustment(request, campaign, evidence, form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            return redirect(reverse("payments:association") + f"?jahr={campaign.pk}")
    evidence.amount_label = (presentation.money(evidence.amount_cents)
                             if evidence.amount_cents is not None else "—")
    evidence.net_label = (
        presentation.money(evidence.amount_cents + adjustment_total)
        if evidence.amount_cents is not None else "—"
    )
    adjustment_page = Paginator(
        evidence.adjustments.select_related("actor").order_by("-occurred_on", "-pk"), 25,
    ).get_page(request.GET.get("page"))
    for item in adjustment_page:
        item.amount_label = presentation.money(item.amount_delta_cents)
    return render(request, "fees/association_evidence_adjust.html", {
        "campaign": campaign, "evidence": evidence, "form": form,
        "adjustments": adjustment_page, "adjustment_count": adjustment_count,
        "can_manage": access.MANAGE in granted,
    }, status=400 if request.method == "POST" else 200)


def _parse_since(raw, campaign):
    if raw in ("", None):
        return campaign.reference_date, ""
    try:
        value = date.fromisoformat(str(raw))
    except ValueError:
        return campaign.reference_date, "Bitte ein gültiges Datum angeben."
    if value > timezone.localdate():
        return campaign.reference_date, "Das Datum darf nicht in der Zukunft liegen."
    return value, ""


def _accountability_context(request, campaign, since, *, error="", form=None):
    try:
        data = association_accountability(campaign.pk)
        package = package_rows(campaign.pk, since=since)
    except ValidationError as exc:
        return {
            "campaign": campaign, "error": error or " ".join(exc.messages),
            "data": None, "package": None, "since": since,
            "can_manage": access.MANAGE in access.global_permissions(request),
            "can_export": cashbook_access.can_export(request),
            "exports": [],
        }
    exports = list(
        AssociationExportRun.objects.filter(campaign=campaign).select_related("actor")
        .order_by("-created_at", "-pk")[:25]
    )
    return {
        "campaign": campaign, "error": error, "data": data, "package": package,
        "since": since, "can_manage": access.MANAGE in access.global_permissions(request),
        "can_export": cashbook_access.can_export(request), "exports": exports,
    }


@never_cache
@require_safe
def accountability(request, year):
    access.require(request)
    campaign = get_object_or_404(ColonyReportingYear, pk=year)
    since, error = _parse_since(request.GET.get("seit"), campaign)
    return render(
        request, "fees/association_accountability.html",
        _accountability_context(request, campaign, since, error=error),
        status=400 if error else 200,
    )


def safe_cell(value):
    return import_csv.spreadsheet_safe_cell(str(value))


def _csv_cell(value):
    if isinstance(value, int):
        return str(value)
    return import_csv.spreadsheet_safe_cell("" if value is None else str(value))


def _breakdown_csv(campaign, data):
    header = [
        "Jahr", "Werteebene", "Empfaenger", "Tatsaechliche_Zahlungswege", "Beitragsgruppe",
        "Art", "Position", "Mitgliedspositionen", "Voelker", "Voelker_unbekannt",
        "Brutto_Cent", "Rueckverguetung_Cent", "Rueckverguetung_bekannt", "Abgefuehrt_Cent",
        "Offen_Cent", "Ueberzahlt_Cent", "Zahlungsstatus", "Verbandsrechnung_Cent",
        "Rechnungsabweichung_Cent",
    ]
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, delimiter=";", quoting=csv.QUOTE_ALL)
    writer.writerow(header)
    for row in data["breakdown"]:
        writer.writerow([_csv_cell(value) for value in [
            campaign.pk, "Position", row["recipient"], "", row["group"], row["required_label"],
            row["item_label"], row["members"], row["colonies"], row["colonies_unknown"],
            row["gross_cents"],
            row["rebate_cents"] if row["rebate_known"] else "unbekannt",
            "ja" if row["rebate_known"] else "nein",
            "", "", "", "", "", "",
        ]])
    for row in data["rows"]:
        writer.writerow([_csv_cell(value) for value in [
            campaign.pk, "Empfaenger", row["recipient"], row["payment_paths_label"], "",
            "Empfaengerabgleich", "Summe Empfaenger", "", "", "", row["billed_cents"],
            row["rebate_cents"] if row["rebate_known"] else "unbekannt",
            "ja" if row["rebate_known"] else "nein",
            row["remitted_cents"], row["open_cents"], row["overpaid_cents"],
            row["status_label"],
            row["invoice_cents"] if row["invoice_documented"] else "nicht dokumentiert",
            row["invoice_difference_cents"] if row["invoice_documented"] else "",
        ]])
    return buffer.getvalue().encode("utf-8-sig")


def _package_csv(campaign, package, since):
    header = [
        "Jahr", "Nachmeldung_seit", "Empfaenger", "Beitragsgruppe", "Art", "Position",
        "Neue_Positionen", "Korrekturpositionen", "Voelker_Delta", "Betrag_Delta_Cent",
        "Rueckverguetung_Cent", "Rueckverguetung_bekannt",
    ]
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, delimiter=";", quoting=csv.QUOTE_ALL)
    writer.writerow(header)
    for row in package["rows"]:
        writer.writerow([_csv_cell(value) for value in [
            campaign.pk, since.isoformat(), row["recipient"], row["group"],
            row["required_label"], row["item_label"], row["new_positions"],
            row["correction_positions"],
            row["colony_delta"] if row["colony_known"] else "unbekannt",
            row["delta_cents"],
            row["rebate_cents"] if row["rebate_known"] else "unbekannt",
            "ja" if row["rebate_known"] else "nein",
        ]])
    return buffer.getvalue().encode("utf-8-sig")


@never_cache
@csrf_protect
@require_http_methods(["POST"])
@transaction.atomic
def accountability_export(request, year):
    actor = cashbook_access.require_export_actor(request)
    campaign = get_object_or_404(ColonyReportingYear, pk=year)
    kind = request.POST.get("kind", "")
    if kind not in {AssociationExportRun.Kind.BREAKDOWN, AssociationExportRun.Kind.PACKAGE}:
        return HttpResponse("Ungültige Exportart.", status=400, content_type="text/plain")
    since, error = _parse_since(request.POST.get("seit"), campaign)
    if error:
        return HttpResponse(error, status=400, content_type="text/plain")
    try:
        if kind == AssociationExportRun.Kind.BREAKDOWN:
            data = association_accountability(campaign.pk)
            sections = [
                {"name": "Soll/Ist-Auswertung", "rows": len(data["breakdown"])},
                {"name": "Empfaengerabgleich", "rows": len(data["rows"])},
            ]
            row_count = len(data["breakdown"]) + len(data["rows"])
            as_of_date = timezone.localdate()
        else:
            package = package_rows(campaign.pk, since=since)
            sections = [{"name": "Nachmeldepaket", "rows": len(package["rows"])}]
            row_count = len(package["rows"])
            as_of_date = since
        if row_count > MAX_EXPORT_ROWS:
            return HttpResponse("Exportgrenze überschritten; bitte eingrenzen.", status=400,
                                content_type="text/plain")
        content = (
            _breakdown_csv(campaign, data) if kind == AssociationExportRun.Kind.BREAKDOWN
            else _package_csv(campaign, package, since)
        )
    except ValidationError as exc:
        return HttpResponse(" ".join(exc.messages), status=400, content_type="text/plain")
    if len(content) > MAX_EXPORT_BYTES:
        return HttpResponse("Exportdatei überschreitet die zulässige Größe.", status=400,
                            content_type="text/plain")
    AssociationExportRun.objects.create(
        campaign=campaign, kind=kind, file_format="csv", as_of_date=as_of_date,
        row_count=row_count, sections=sections,
        filtered=kind == AssociationExportRun.Kind.PACKAGE, actor=actor,
    )
    response = HttpResponse(content, content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = (
        f'attachment; filename="verband-{kind}-{campaign.pk}.csv"'
    )
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "no-store"
    return response


@never_cache
@csrf_protect
@require_http_methods(["POST"])
def export(request, year):
    """Audited summary CSV export; POST with CSRF and payments.export."""
    access.require(request)
    actor = cashbook_access.require_export_actor(request)
    campaign = get_object_or_404(ColonyReportingYear, pk=year)
    try:
        summary = summarize(campaign)
    except ValidationError as error:
        return HttpResponse(" ".join(error.messages), status=400, content_type="text/plain")
    rows = [
        [year, safe_cell(group["recipient"]), safe_cell(item["label"]),
         item["members"], item["colonies"], item["total"].removesuffix(" €")]
        for group in summary["groups"] for item in group["items"]
    ]
    if len(rows) > MAX_EXPORT_ROWS:
        return HttpResponse("Exportgrenze überschritten; bitte eingrenzen.", status=400,
                            content_type="text/plain")
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, delimiter=";")
    writer.writerow([
        "Jahr", "Wirtschaftlicher Empfänger", "Position", "Mitgliedspositionen",
        "Völker je Position", "Betrag EUR",
    ])
    writer.writerows(rows)
    content = ("\ufeff" + buffer.getvalue()).encode("utf-8")
    if len(content) > MAX_EXPORT_BYTES:
        return HttpResponse("Exportdatei überschreitet die zulässige Größe.", status=400,
                            content_type="text/plain")
    AssociationExportRun.objects.create(
        campaign=campaign, kind=AssociationExportRun.Kind.SUMMARY, file_format="csv",
        as_of_date=timezone.localdate(), row_count=len(rows),
        sections=[{"name": "Beitragsauswertung", "rows": len(rows)}],
        filtered=False, actor=actor,
    )
    response = HttpResponse(content, content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="Beitragsauswertung-{year}.csv"'
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "no-store"
    return response
