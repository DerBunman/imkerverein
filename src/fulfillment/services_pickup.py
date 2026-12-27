"""Pickup handover, correction and remaining-quantity transactions."""
from uuid import uuid4

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from django.utils.crypto import constant_time_compare

from members.models import Member
from orders.models import (
    Campaign,
    Order,
    OrderItem,
    OrderShortfallCredit,
    apply_effective_quantities,
    shortfall_credited_quantities,
)

from . import access
from .models import (
    POSITIVE_QUANTITY_MAX,
    OrderPickup,
    OrderPickupLegacy,
    OrderPickupLine,
    allow_document_child_inserts,
)
from .services_common import (
    MAX_TEXT,
    _as_uuid,
    _clean_text,
    _digest,
    _entry_payload,
    _iso,
    _lock_actor,
    _member_details,
    _order_audit,
    _quantity_int,
    _require_reason,
    _required_submission_key,
    _validate_input_quantity,
)
from .services_notices import close_order_notices_locked

# --- Pickup -------------------------------------------------------------------


def _load_pickup_order_locked(request, actor, order_id):
    key = _as_uuid(order_id)
    if key is None:
        raise PermissionDenied
    preview = Order.objects.filter(pk=key).values("campaign_id", "member_id").first()
    if preview is None:
        raise PermissionDenied
    campaign = Campaign.objects.select_for_update().get(pk=preview["campaign_id"])
    access.require_campaign(request, actor, campaign)
    member = Member.objects.select_for_update().get(pk=preview["member_id"])
    access.require_member_scope(request, member)
    order = (
        Order.objects.select_for_update(of=("self",))
        .select_related("campaign", "member")
        .get(pk=key)
    )
    return order, campaign, member


def _bump_order_campaign_revision(campaign):
    campaign.revision += 1
    campaign.save(update_fields=["revision", "updated_at"])


def _has_legacy_pickup(order):
    return OrderPickupLegacy.objects.filter(order=order).exists()


def _order_credited_quantities(order, items):
    credits = list(OrderShortfallCredit.objects.filter(order=order))
    by_product = shortfall_credited_quantities(credits)
    return {
        item.pk: by_product.get(str(item.campaign_product_id), 0)
        for item in items
    }


def order_remaining_pickup(order):
    items, totals, credited = _order_items_and_totals(order)
    return sum(
        max(
            getattr(item, "effective_quantity", item.quantity)
            - credited.get(item.pk, 0) - totals.get(item.pk, 0), 0,
        )
        for item in items
    )


def _order_items_and_totals(order):
    items = apply_effective_quantities(list(
        OrderItem.objects.filter(order=order).order_by("pk"),
    ))
    totals = {
        row["order_item_id"]: row["total"] or 0
        for row in OrderPickupLine.objects.filter(pickup__order=order).values(
            "order_item_id",
        ).annotate(total=Sum("quantity_delta"))
    }
    if _has_legacy_pickup(order):
        for item in items:
            totals[item.pk] = totals.get(item.pk, 0) + item.effective_quantity
    credited = _order_credited_quantities(order, items)
    return items, totals, credited


def _pickup_key(raw_key):
    if isinstance(raw_key, bool):
        return None
    if isinstance(raw_key, int):
        return raw_key
    try:
        return int(str(raw_key))
    except (ValueError, TypeError):
        return None


def _pickup_entries(entries, items, *, kind):
    if not isinstance(entries, dict):
        raise ValidationError("Ungültige Mengenangaben.")
    by_id = {item.pk: item for item in items}
    parsed = {}
    for raw_key, raw_value in entries.items():
        key = _pickup_key(raw_key)
        item = by_id.get(key)
        if item is None:
            raise ValidationError("Unbekannte Bestellposition.")
        quantity = _quantity_int(raw_value)
        if quantity is None:
            continue
        if key in parsed:
            raise ValidationError("Position doppelt angegeben.")
        _validate_input_quantity(quantity, kind)
        parsed[key] = quantity
    if not parsed:
        raise ValidationError("Bitte mindestens eine Menge angeben.")
    return parsed


def _pickup_details(items, parsed, totals, credited=None):
    credited = credited or {}
    details = []
    for item_id, delta in parsed.items():
        item = next(item for item in items if item.pk == item_id)
        before = totals.get(item.pk, 0)
        after = before + delta
        item_credited = credited.get(item.pk, 0)
        expected = max(getattr(item, "effective_quantity", item.quantity) - item_credited, 0)
        details.append({
            "order_item_id": str(item.pk), "product_name": item.product_name,
            "unit_name": item.unit_name, "unit_abbreviation": item.unit_abbreviation,
            "ordered_quantity": getattr(item, "effective_quantity", item.quantity),
            "original_quantity": item.quantity, "credited_quantity": item_credited,
            "quantity": delta, "quantity_delta": delta,
            "picked_before": before, "picked_after": after,
            "open_after": max(expected - after, 0),
            "over_after": max(after - expected, 0),
        })
    return details


def _pickup_state(order, items, totals, credited=None):
    credited = credited or {}
    return bool(items) and all(
        totals.get(item.pk, 0) + credited.get(item.pk, 0)
        >= getattr(item, "effective_quantity", item.quantity)
        for item in items
    )


def _validate_handover_totals(items, parsed, totals, credited=None):
    credited = credited or {}
    after_totals = dict(totals)
    for item_id, quantity in parsed.items():
        item = next(item for item in items if item.pk == item_id)
        effective = getattr(item, "effective_quantity", item.quantity)
        item_credited = credited.get(item.pk, 0)
        allowed = max(effective - item_credited, 0)
        new_value = totals.get(item.pk, 0) + quantity
        if new_value > allowed:
            raise ValidationError(
                f"Menge für „{item.product_name}“ überschreitet die bestellte Menge "
                f"({allowed} nach Gutschrift). Bitte ausdrückliche Korrektur verwenden.",
            )
        after_totals[item.pk] = new_value
    return after_totals


def _validate_correction_totals(items, parsed, totals, credited=None):
    credited = credited or {}
    after_totals = dict(totals)
    for item_id, delta in parsed.items():
        item = next(item for item in items if item.pk == item_id)
        new_value = totals.get(item.pk, 0) + delta
        if new_value < 0:
            raise ValidationError("Abholmenge darf nicht negativ werden.")
        if new_value > POSITIVE_QUANTITY_MAX:
            raise ValidationError("Abholmenge überschreitet die zulässige Höchstmenge.")
        item_credited = credited.get(item.pk, 0)
        if item_credited:
            effective = getattr(item, "effective_quantity", item.quantity)
            allowed = max(effective - item_credited, 0)
            if new_value > allowed:
                raise ValidationError(
                    f"Abholmenge für „{item.product_name}“ überschreitet die bestellte Menge "
                    f"({allowed} nach Gutschrift).",
                )
        after_totals[item.pk] = new_value
    return after_totals


def _apply_pickup_transition(order, actor, now, full, any_credited):
    was_fulfilled = order.status == "fulfilled"
    reopened = was_fulfilled and not full
    newly_fulfilled = not was_fulfilled and full
    if reopened:
        order.status = "confirmed"
        order.pickup_status = "ready"
        order.fulfilled_by = None
        order.fulfilled_at = None
    elif newly_fulfilled:
        order.status = "fulfilled"
        order.pickup_status = "shortfall" if any_credited else "collected"
        order.fulfilled_by = actor
        order.fulfilled_at = now
    return reopened, newly_fulfilled


def _pickup_options(options, *, required_reason=False):
    allowed = {"note", "submission_id", "reason"}
    if not set(options) <= allowed:
        raise TypeError("Ungültige Optionen für die Abholung.")
    if required_reason or "reason" in options:
        reason = _require_reason(options.get("reason"))
    else:
        reason = ""
    return reason, _clean_text(options.get("note", ""), MAX_TEXT, "Notiz ist zu lang."), options.get("submission_id")


def _audit_pickup(actor, campaign, order, action, *, details):
    return _order_audit(actor, action, {
        "order_number": order.order_number, "campaign_title": campaign.title,
        "status": order.status, "pickup_status": order.pickup_status,
        **_member_details(order.member), "actor_is_member": False,
        **details,
    }, campaign=campaign, order=order)


@transaction.atomic
def record_pickup(request, order_id, expected, quantities, **options):
    """Document a partial or full handover; never exceed ordered quantities."""
    actor = _lock_actor(request)
    _reason, note, submission_id = _pickup_options(options)
    order, campaign, _member = _load_pickup_order_locked(request, actor, order_id)
    items, totals, credited = _order_items_and_totals(order)
    parsed = _pickup_entries(quantities, items, kind="handover")
    submission = _required_submission_key(submission_id)
    request_digest = _digest({
        "kind": "handover", "order_id": str(order.pk), "note": note,
        "entries": _entry_payload(parsed),
    })
    existing = OrderPickup.objects.select_for_update().filter(submission_id=submission).first()
    if existing is not None:
        if (
            existing.order_id != order.pk or existing.kind != "handover"
            or not constant_time_compare(bytes(existing.submission_digest), request_digest)
        ):
            raise ValidationError("Vorgang wurde bereits mit anderen Angaben verwendet.")
        return existing
    if order.status != "confirmed" or order.pickup_status != "ready":
        raise ValidationError(
            "Nur abholbereite bestätigte Bestellungen können als abgeholt dokumentiert werden.",
        )
    if type(expected) is not int or expected != order.revision:
        raise ValidationError("Die Bestellung wurde inzwischen geändert. Bitte neu laden.")
    after_totals = _validate_handover_totals(items, parsed, totals, credited)
    full = _pickup_state(order, items, after_totals, credited)
    now = timezone.now()
    pickup = OrderPickup.objects.create(
        order=order, kind="handover", reason="", note=note,
        submission_id=submission, submission_digest=request_digest, actor=actor,
    )
    with allow_document_child_inserts():
        OrderPickupLine.objects.bulk_create([
            OrderPickupLine(pickup=pickup, order_item_id=item_id, quantity_delta=quantity)
            for item_id, quantity in parsed.items()
        ])
    _reopened, _newly = _apply_pickup_transition(
        order, actor, now, full, any(credited.values()),
    )
    order.revision += 1
    order.save()
    _bump_order_campaign_revision(campaign)
    if full:
        close_order_notices_locked(
            order, actor,
            "shortfall" if order.pickup_status == "shortfall" else "pickup_completed",
        )
    open_total = sum(
        max(
            getattr(item, "effective_quantity", item.quantity)
            - credited.get(item.pk, 0) - after_totals.get(item.pk, 0), 0,
        )
        for item in items
    )
    over_total = sum(
        max(
            after_totals.get(item.pk, 0)
            - max(getattr(item, "effective_quantity", item.quantity) - credited.get(item.pk, 0), 0),
            0,
        )
        for item in items
    )
    if full and order.pickup_status == "shortfall":
        action = "order_shortfall_settled"
    else:
        action = "order_collected" if full else "order_partial_pickup"
    _audit_pickup(actor, campaign, order, action, details={
        "completion_reason": "shortfall" if action == "order_shortfall_settled" else "",
        "note": note, "partial": not full,
        "fulfilled_at": _iso(now) if full else None,
        "items": _pickup_details(items, parsed, totals, credited),
        "open_total": open_total,
        "over_total": over_total,
    })
    return pickup


@transaction.atomic
def correct_pickup(request, order_id, expected, deltas, **options):
    """Append an explicit pickup correction; may reduce/reopen or explicitly exceed."""
    actor = _lock_actor(request)
    reason, _note, submission_id = _pickup_options(options, required_reason=True)
    order, campaign, _member = _load_pickup_order_locked(request, actor, order_id)
    items, totals, credited = _order_items_and_totals(order)
    parsed = _pickup_entries(deltas, items, kind="correction")
    submission = _required_submission_key(submission_id)
    request_digest = _digest({
        "kind": "correction", "order_id": str(order.pk), "reason": reason,
        "entries": _entry_payload(parsed),
    })
    existing = OrderPickup.objects.select_for_update().filter(submission_id=submission).first()
    if existing is not None:
        if (
            existing.order_id != order.pk or existing.kind != "correction"
            or not constant_time_compare(bytes(existing.submission_digest), request_digest)
        ):
            raise ValidationError("Vorgang wurde bereits mit anderen Angaben verwendet.")
        return existing
    if order.status not in {"confirmed", "fulfilled"}:
        raise ValidationError("Abholung kann in diesem Bestellstatus nicht korrigiert werden.")
    if order.status == "confirmed" and order.pickup_status != "ready":
        raise ValidationError("Die Bestellung ist noch nicht abholbereit.")
    if type(expected) is not int or expected != order.revision:
        raise ValidationError("Die Bestellung wurde inzwischen geändert. Bitte neu laden.")
    after_totals = _validate_correction_totals(items, parsed, totals, credited)
    full = _pickup_state(order, items, after_totals, credited)
    would_reopen = order.status == "fulfilled" and not full
    if would_reopen and campaign.status in {"completed", "cancelled"}:
        raise ValidationError(
            "Abholung kann nicht wieder geöffnet werden: Die Kampagne ist abgeschlossen "
            "oder storniert. Bitte zuerst Kampagnenstatus und Abrechnung klären.",
        )
    now = timezone.now()
    pickup = OrderPickup.objects.create(
        order=order, kind="correction", reason=reason, note="",
        submission_id=submission, submission_digest=request_digest, actor=actor,
    )
    with allow_document_child_inserts():
        OrderPickupLine.objects.bulk_create([
            OrderPickupLine(pickup=pickup, order_item_id=item_id, quantity_delta=delta)
            for item_id, delta in parsed.items()
        ])
    reopened, newly_fulfilled = _apply_pickup_transition(
        order, actor, now, full, any(credited.values()),
    )
    order.revision += 1
    order.save()
    _bump_order_campaign_revision(campaign)
    if newly_fulfilled:
        close_order_notices_locked(
            order, actor,
            "shortfall" if order.pickup_status == "shortfall" else "pickup_completed",
        )
    open_total = sum(
        max(
            getattr(item, "effective_quantity", item.quantity)
            - credited.get(item.pk, 0) - after_totals.get(item.pk, 0), 0,
        )
        for item in items
    )
    over_total = sum(
        max(
            after_totals.get(item.pk, 0)
            - max(getattr(item, "effective_quantity", item.quantity) - credited.get(item.pk, 0), 0),
            0,
        )
        for item in items
    )
    _audit_pickup(actor, campaign, order, "order_pickup_corrected", details={
        "reason": reason, "reopened": reopened, "newly_fulfilled": newly_fulfilled,
        "fulfilled_at": _iso(order.fulfilled_at) if order.status == "fulfilled" else None,
        "items": _pickup_details(items, parsed, totals, credited),
        "open_total": open_total,
        "over_total": over_total,
    })
    return pickup


def record_full_pickup_locked(order, actor, note=""):
    """Create the full handover record for the existing mark_collected path.

    Caller already holds RoleControl, campaign/member/order locks and has
    checked status, revision and member scope. Order state/audit stay with the
    existing orders service path. Credited shortfalls need no fictional pickup.
    """
    items, totals, credited = _order_items_and_totals(order)
    lines = []
    for item in items:
        remaining = max(
            getattr(item, "effective_quantity", item.quantity)
            - credited.get(item.pk, 0) - totals.get(item.pk, 0), 0,
        )
        if remaining:
            lines.append((item.pk, remaining))
    if not lines:
        details = []
        for item in items:
            item_credited = credited.get(item.pk, 0)
            effective = getattr(item, "effective_quantity", item.quantity)
            if item_credited:
                details.append({
                    "order_item_id": str(item.pk), "product_name": item.product_name,
                    "unit_name": item.unit_name, "unit_abbreviation": item.unit_abbreviation,
                    "ordered_quantity": effective, "original_quantity": item.quantity,
                    "credited_quantity": item_credited,
                    "quantity": 0, "quantity_delta": 0,
                    "picked_before": totals.get(item.pk, 0),
                    "picked_after": totals.get(item.pk, 0),
                    "open_after": 0,
                    "over_after": max(
                        totals.get(item.pk, 0) - max(effective - item_credited, 0), 0,
                    ),
                })
        if not details:
            raise ValidationError("Die Bestellung ist bereits vollständig abgeholt.")
        return None, details
    submission = uuid4()
    digest = _digest({
        "kind": "handover", "order_id": str(order.pk), "note": note,
        "entries": [[str(item_id), quantity] for item_id, quantity in sorted(lines, key=lambda p: str(p[0]))],
    })
    pickup = OrderPickup.objects.create(
        order=order, kind="handover", reason="", note=note,
        submission_id=submission, submission_digest=digest, actor=actor,
    )
    with allow_document_child_inserts():
        OrderPickupLine.objects.bulk_create([
            OrderPickupLine(pickup=pickup, order_item_id=item_id, quantity_delta=quantity)
            for item_id, quantity in lines
        ])
    return pickup, _pickup_details(items, dict(lines), totals, credited)
