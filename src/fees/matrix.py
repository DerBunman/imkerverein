"""Bounded type matrix projections and transactional tariff updates."""
from hashlib import sha256
from json import dumps

from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q

from members.models import MembershipType

from . import catalog, validation
from .models import FeeAudit, FeeItem, FeeRate

MAX_CELLS = 100
MAX_RATES = 1000
BASES = ("annual", "per_colony")
RATE_FIELDS = (*catalog.RATE_FIELDS, "label", "recipient", "recipient_name", "purpose",
               "basis", "scope", "required", "option_group")


def matrix_rates(schedule):
    return schedule.rates.filter(scope="type", membership_type__isnull=False)


def rate_index(schedule):
    rates = list(matrix_rates(schedule).order_by("pk")[:MAX_RATES + 1])
    if len(rates) > MAX_RATES:
        raise ValidationError("Zu viele Tarifpositionen für die Beitragsmatrix.")
    return {(rate.item_id, rate.membership_type_id): rate for rate in rates}


def matrix_items(schedule, rates):
    existing = {item_id for item_id, _ in rates}
    scope = Q(pk__in=existing)
    if schedule.approved_at is None:
        scope |= Q(is_active=True)
    return list(FeeItem.objects.filter(scope).select_related("recipient").order_by(
        "recipient__name", "name", "pk",
    )[:MAX_RATES + 1])


def matrix_types(schedule, rates):
    active_ids = set(validation.required_scopes(schedule)["type"]) if schedule.approved_at is None else set()
    stored_ids = {type_id for _, type_id in rates}
    kinds = list(MembershipType.objects.filter(pk__in=active_ids | stored_ids).order_by("name", "pk"))
    order = {"ORDINARY": 0, "PASSIVE": 1, "HONORARY": 2, "HONORARY_NO_BEES": 3}
    kinds.sort(key=lambda kind: (order.get(kind.key, 4), kind.name.casefold(), kind.pk))
    return kinds, active_ids


def row_terms(schedule, item, kinds, rates):
    if schedule.approved_at is None:
        return item
    return next(rates[(item.pk, kind.pk)] for kind in kinds if (item.pk, kind.pk) in rates)


def row_cells(item, kinds, active_ids, rates):
    return [{
        "kind": kind, "rate": rates.get((item.pk, kind.pk)),
        "prefix": f"cell_{item.pk}_{kind.pk}", "available": item.is_active and kind.pk in active_ids,
    } for kind in kinds]


def shape_token(page, kinds, active_ids):
    values = [
        [(kind.pk, kind.key, kind.name, kind.pk in active_ids) for kind in kinds],
        [(item.pk, item.generation, item.recipient_id, item.recipient.generation,
          item.basis, item.required, item.is_active, item.recipient.is_active) for item in page],
    ]
    return sha256(dumps(values, ensure_ascii=False).encode()).hexdigest()


def project(schedule, page_number=1):
    rates = rate_index(schedule)
    kinds, active_ids = matrix_types(schedule, rates)
    items = matrix_items(schedule, rates)
    items.sort(key=lambda item: (not item.required, item.key != "LOCAL_CLUB", item.recipient.name.casefold(),
                                 item.name.casefold(), item.pk))
    if len(items) > MAX_RATES or len(kinds) > MAX_CELLS:
        raise ValidationError("Zu viele Beitragsarten oder Mitgliedschaftstypen für eine sichere Darstellung.")
    if schedule.approved_at is None and len(items) * len(kinds) > MAX_RATES:
        raise ValidationError("Die Matrix überschreitet 1000 Tarifpositionen. Bitte Katalogumfang prüfen.")
    page = Paginator(items, min(25, max(1, MAX_CELLS // max(1, len(kinds))))).get_page(page_number)
    rows = []
    for item in page:
        terms = row_terms(schedule, item, kinds, rates)
        rows.append({
            "item": item, "label": terms.name if schedule.approved_at is None else terms.label,
            "recipient": item.recipient.name if schedule.approved_at is None else terms.recipient_name,
            "basis": terms.basis, "required": terms.required, "purpose": terms.purpose,
            "cells": row_cells(item, kinds, active_ids, rates),
        })
    return {
        "rows": rows, "types": kinds, "page": page,
        "shape": shape_token(page, kinds, active_ids), "rate_count": len(rates),
    }


def cell_values(row, cell, data):
    rate = cell["rate"]
    if not cell["available"]:
        if rate:
            return (False, rate.annual_cents, rate.per_colony_cents,
                    rate.includes_district_rebate_cents)
        return (False, None, None, None)
    prefix = cell["prefix"]
    enabled = row["required"] or data[prefix + "_enabled"]
    amounts = tuple(
        data[prefix + "_" + basis] if row["basis"] in {basis, "both"} else None
        for basis in BASES
    )
    rebate = data.get(prefix + "_rebate") if row["item"].key == "IVR" else 0
    return (enabled, *amounts, rebate)


def snapshot(rate, kind):
    return catalog.snapshot(rate, RATE_FIELDS) | {
        "schedule_id": rate.schedule_id, "membership_type_name": kind.name,
    }


def changed_rate(schedule, row, cell, data):
    rate = cell["rate"]
    enabled, annual, colony, rebate = cell_values(row, cell, data)
    if rate is None and annual is None and colony is None and (row["required"] or not enabled):
        return None
    before = snapshot(rate, cell["kind"]) if rate else {}
    if not cell["available"]:
        if rate is None or not rate.enabled:
            return None
        rate.enabled = False
    else:
        rate = rate or FeeRate(schedule=schedule, membership_type=cell["kind"], item=row["item"])
        rate.schedule, rate.item = schedule, row["item"]
        rate.annual_cents, rate.per_colony_cents, rate.enabled = annual, colony, enabled
        rate.includes_district_rebate_cents = rebate
        catalog.copy_item_terms(rate)
        rate.validate_rebate()
    after = snapshot(rate, cell["kind"])
    if before == after:
        return None
    if cell["available"]:
        rate.source_note = "Manuell gepflegt; siehe Quellen und Beschluss des Jahrestarifs."
        after = snapshot(rate, cell["kind"])
    return rate, before, after


def collect_changes(schedule, projection, data):
    changes = []
    for row in projection["rows"]:
        for cell in row["cells"]:
            change = changed_rate(schedule, row, cell, data)
            if change is not None:
                changes.append(change)
    return changes


def write_changes(actor, schedule, changes, reason):
    new = [rate for rate, before, _ in changes if not before]
    old = [rate for rate, before, _ in changes if before]
    if new:
        FeeRate.objects.bulk_create(new)
    if old:
        FeeRate.objects.bulk_update(old, RATE_FIELDS)
    FeeAudit.objects.bulk_create([
        FeeAudit(target_kind="rate", target_id=rate.pk, action="update" if before else "create",
                 before=before, after=after, reason=reason, actor=actor)
        for rate, before, after in changes
    ])
    schedule.generation += 1
    schedule.save(update_fields=["generation"])


@transaction.atomic
def save_matrix(request, schedule_id, expected, page_number, data):
    actor = catalog.locked_actor(request)
    reason = catalog.required_reason(data["reason"])
    schedule = catalog.locked_draft(schedule_id, expected)
    if not schedule.matrix_mode:
        raise ValidationError("Historische Verbandsgruppentarife können nicht bearbeitet werden.")
    projection = project(schedule, page_number)
    if projection["shape"] != data["shape"]:
        raise ValidationError("Mitgliedschaftstypen oder Beitragsarten wurden geändert. Bitte neu laden.")
    changes = collect_changes(schedule, projection, data)
    if not changes:
        return schedule
    if projection["rate_count"] + sum(not before for _, before, _ in changes) > MAX_RATES:
        raise ValidationError("Zu viele Tarifpositionen.")
    write_changes(actor, schedule, changes, reason)
    return schedule
