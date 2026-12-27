"""Read projections for association liabilities, accountability and drilldowns (#96).

Historical assessment snapshots remain the sole source for calculated association
obligations. Evidence and aggregates are derived without creating a second payment
ledger or performing external transfers.
"""
import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.db.models import OuterRef, Q, Subquery, Sum
from django.http import Http404
from django.utils import timezone

from . import presentation
from .models import (
    AnnualAssessment,
    AnnualCorrection,
    AssociationEvidence,
    AssociationEvidenceAdjustment,
    FeeItem,
    FeeRecipient,
)

MAX_ASSESSMENTS = 250
MAX_LINES = 100000
MAX_ASSOCIATION_RECIPIENTS = 100
MAX_RECIPIENT_VARIANTS = 400
MAX_CENTS = 10**12
MAX_REBATE_CENTS = 1_000_000_000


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
    max_recipients=MAX_ASSOCIATION_RECIPIENTS, snapshot_loader=snapshot_rows,
):
    """Group Soll/Ist by stable recipient identity, normalized fallback name."""
    rows = (
        snapshot_loader(year) if snapshot_as_of is None
        else snapshot_loader(year, as_of=snapshot_as_of)
    )
    projection = _billed_projection(
        rows, _recipient_lookup(), _local_fee_items(), max_recipients,
    )
    return _liability_rows_from_projection(
        year, projection, evidence_as_of=evidence_as_of, max_recipients=max_recipients,
    )


def summarize(year, *, snapshot_loader=snapshot_rows):
    rows = snapshot_loader(year)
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


def association_accountability(
    year, *, as_of=None, snapshot_loader=snapshot_rows,
    max_recipients=MAX_ASSOCIATION_RECIPIENTS,
):
    """Complete Soll/Ist, dimensional breakdown, deviation check and package."""
    rows = (
        snapshot_loader(year) if as_of is None
        else snapshot_loader(year, as_of=as_of)
    )
    lookup = _recipient_lookup()
    projection = _billed_projection(rows, lookup, _local_fee_items(), max_recipients)
    liabilities = _liability_rows_from_projection(
        year, projection, evidence_as_of=as_of, max_recipients=max_recipients,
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


def position_details(year, key, *, snapshot_loader=snapshot_rows):
    """Use exactly the same latest booked snapshot as the totals, not live reports."""
    entries = []
    position = None
    for row in snapshot_loader(year, details=True):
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
