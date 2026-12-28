"""Shortfall credit preview and write services for collective orders (B05)."""
from django.core import signing
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Sum

from accounts import mfa
from payments import access as payment_access
from payments import balances, ledger

from . import pricing
from .models import (
    MAX_CENTS,
    Campaign,
    OrderShortfallCredit,
    apply_effective_quantities,
    shortfall_credited_quantities,
)
from .services_common import (
    _actor_member,
    _audit,
    _bump_campaign_revision,
    _clean_text,
    _load_order_locked,
    _lock_actor,
    _member_details,
    _parse_order_quantity,
    _require_campaign_scope,
    _require_member_scope,
    _require_reason,
    _submission_key,
)

# B05: Short deliveries and non-pickup do not trigger automatic refunds, fees or
# ledger changes. Short deliveries are settled through the explicit documented
# shortfall credit service below; an unpicked order keeps its receivable unchanged.


def _shortfall_entries(order, quantities):
    if not isinstance(quantities, dict):
        raise ValidationError("Ungültige Mengenangaben.")
    items = {str(item.campaign_product_id): item for item in order.items.all()}
    entries = []
    for raw_key, raw_quantity in quantities.items():
        key = str(raw_key)
        item = items.get(key)
        if item is None:
            raise ValidationError("Unbekannte Position für diese Bestellung.")
        quantity = _parse_order_quantity(raw_quantity)
        if quantity is None:
            continue
        pricing.validate_quantity(quantity)
        entries.append((item, quantity))
    if not entries:
        raise ValidationError("Bitte mindestens eine Fehlmenge größer als 0 angeben.")
    entries.sort(key=lambda pair: str(pair[0].campaign_product_id))
    return entries


def _shortfall_payload(order, entries, reason, reference, confirmed):
    return {
        "order_id": str(order.pk),
        "reason": reason,
        "short_delivery_reference": reference,
        "final_short_delivery_confirmed": confirmed,
        "positions": [
            {"campaign_product_id": str(item.campaign_product_id), "quantity": quantity}
            for item, quantity in entries
        ],
    }


def _shortfall_existing_payload(credit):
    positions = credit.positions if isinstance(credit.positions, list) else []
    normalized = []
    for row in positions:
        if not isinstance(row, dict):
            continue
        normalized.append({
            "campaign_product_id": str(row.get("campaign_product_id", "")),
            "quantity": row.get("quantity"),
        })
    normalized.sort(key=lambda row: row["campaign_product_id"])
    return {
        "order_id": str(credit.order_id),
        "reason": credit.reason,
        "short_delivery_reference": credit.short_delivery_reference,
        "final_short_delivery_confirmed": credit.final_short_delivery_confirmed,
        "positions": normalized,
    }


SHORTFALL_RELEASE_SALT = "orders.shortfall.release.v1"
SHORTFALL_RELEASE_MAX_AGE = 1800
MAX_SHORTFALL_RELEASES = 500


def _shortfall_picked_quantities(order):
    from fulfillment.models import OrderPickupLegacy, OrderPickupLine

    totals = {
        row["order_item_id"]: row["total"] or 0
        for row in OrderPickupLine.objects.filter(pickup__order=order).values(
            "order_item_id",
        ).annotate(total=Sum("quantity_delta"))
    }
    if OrderPickupLegacy.objects.filter(order=order).exists():
        for item in order.items.all():
            totals[item.pk] = totals.get(item.pk, 0) + getattr(
                item, "effective_quantity", item.quantity,
            )
    return totals


def _shortfall_amounts(order, entries):
    items = apply_effective_quantities(list(
        order.items.select_related("campaign_product", "campaign_product__product").order_by("pk"),
    ))
    by_key = {str(item.campaign_product_id): item for item in items}
    picked = _shortfall_picked_quantities(order)
    credits = list(OrderShortfallCredit.objects.filter(order=order))
    credited = shortfall_credited_quantities(credits)
    positions = []
    lines = []
    for entry_item, quantity in entries:
        item = by_key.get(str(entry_item.campaign_product_id), entry_item)
        key = str(item.campaign_product_id)
        effective = getattr(item, "effective_quantity", item.quantity)
        picked_qty = picked.get(item.pk, 0)
        already_credited = credited.get(key, 0)
        remaining = effective - picked_qty - already_credited
        if quantity > remaining:
            if remaining <= 0 and picked_qty >= effective:
                raise ValidationError(
                    f"Die Position „{item.product_name}“ ist bereits vollständig abgeholt; "
                    "keine Fehlmengen-Gutschrift möglich.",
                )
            if remaining <= 0:
                raise ValidationError(
                    f"Die Position „{item.product_name}“ ist bereits vollständig gutgeschrieben.",
                )
            raise ValidationError(
                f"Fehlmenge für „{item.product_name}“ überschreitet die noch offene Menge "
                f"({remaining} = bestellt - abgeholt - gutgeschrieben).",
            )
        price = item.unit_price_cents
        if type(price) is not int or not 1 <= price <= MAX_CENTS:
            raise ValidationError(f"Einzelpreis für „{item.product_name}“ fehlt.")
        line_total = pricing.validate_line(quantity, price)
        lines.append((quantity, price))
        positions.append({
            "order_item_id": item.pk,
            "campaign_product_id": key,
            "product_name": item.product_name,
            "category_name": item.category_name,
            "supplier_name": item.supplier_name,
            "unit_name": item.unit_name,
            "unit_abbreviation": item.unit_abbreviation,
            "quantity": quantity,
            "unit_price_cents": price,
            "amount_cents": line_total,
        })
    return positions, pricing.exact_total(lines)


def _shortfall_release_plan(receivable, new_liability, *, lock=False):
    assigned = balances.assigned(receivable)
    needed = max(0, assigned - new_liability)
    if needed <= 0:
        return [], assigned
    query = (
        receivable.allocations.select_related("payment")
        .filter(payment__method__in=["bank", "cash"], payment__donation_cents=0)
        .exclude(payment__refunds__isnull=False)
        .order_by("-created_at", "-pk")
    )
    if lock:
        query = query.select_for_update(of=("self",))
    allocations = list(query[:MAX_SHORTFALL_RELEASES + 1])
    if len(allocations) > MAX_SHORTFALL_RELEASES:
        raise ValidationError(
            "Fehlmengen-Gutschrift nicht möglich: Zu viele Zuordnungen für die Freigabe. "
            "Bitte Finanzbestand fachlich prüfen.",
        )
    plan = []
    for allocation in allocations:
        if needed <= 0:
            break
        available = balances.releasable(allocation)
        if available <= 0:
            continue
        release_amount = min(needed, available)
        plan.append([allocation.pk, allocation.payment_id, release_amount, available])
        needed -= release_amount
    if needed > 0:
        raise ValidationError(
            "Fehlmengen-Gutschrift nicht möglich: Der Freibetrag wird durch nicht freigabefähige "
            "Zuordnungen (z. B. Provider-Zahlung, Spende oder Sonderbindung) blockiert. "
            "Bitte Finanzzuordnungen manuell prüfen.",
        )
    return plan, assigned


def _shortfall_release_identity(
    actor, order, submission, reason, reference, confirmed, positions,
    liability, assigned, new_liability, plan,
):
    return {
        "v": 2,
        "actor_id": str(actor.pk),
        "order_id": str(order.pk),
        "order_revision": order.revision,
        "submission_id": str(submission),
        "reason": reason,
        "short_delivery_reference": reference,
        "final_short_delivery_confirmed": confirmed,
        "positions": [
            [row["campaign_product_id"], row["quantity"]] for row in positions
        ],
        "liability_cents": liability,
        "assigned_cents": assigned,
        "new_liability_cents": new_liability,
        "release_plan": plan,
    }


def _shortfall_release_token(identity):
    return signing.dumps(identity, salt=SHORTFALL_RELEASE_SALT, compress=True)


def _verify_shortfall_release_token(token, identity):
    if not isinstance(token, str) or not token.strip():
        raise ValidationError(
            "Bitte zuerst die Gutschriftvorschau mit Freigabeplan berechnen und bestätigen.",
        )
    try:
        submitted = signing.loads(
            token, salt=SHORTFALL_RELEASE_SALT, max_age=SHORTFALL_RELEASE_MAX_AGE,
        )
    except signing.BadSignature:
        raise ValidationError(
            "Die Gutschriftvorschau ist abgelaufen oder ungültig. Bitte neu berechnen.",
        ) from None
    if submitted != identity:
        raise ValidationError(
            "Die Vorschau oder der Freigabeplan hat sich geändert. Bitte neu laden.",
        )


def _shortfall_prepare(
    request, actor, order, campaign, member, expected, quantities, submission_id, reason,
    short_delivery_reference, final_short_delivery_confirmed,
):
    submission = _submission_key(submission_id)
    if submission is None:
        raise ValidationError("Ungültige Vorgangskennung.")
    entries = _shortfall_entries(order, quantities)
    reason = _require_reason(reason)
    if final_short_delivery_confirmed is not True:
        raise ValidationError(
            "Bitte die endgültige Minderlieferung ausdrücklich bestätigen.",
        )
    reference = _clean_text(
        short_delivery_reference, 160, "Nachweisreferenz ist zu lang.",
    )
    if not reference:
        raise ValidationError(
            "Bitte eine Nachweisreferenz für die endgültige Minderlieferung angeben.",
        )
    payload = _shortfall_payload(
        order, entries, reason, reference, final_short_delivery_confirmed,
    )
    existing = OrderShortfallCredit.objects.filter(submission_id=submission).first()
    if existing is not None:
        if _shortfall_existing_payload(existing) == payload:
            return existing, None
        if existing.order_id != order.pk:
            raise ValidationError("Vorgangskennung ist bereits anderweitig verwendet.")
        raise ValidationError("Vorgang wurde bereits mit anderen Angaben verwendet.")
    if order.status not in {"confirmed", "fulfilled"}:
        raise ValidationError(
            "Fehlmengen-Gutschriften sind nur für bestätigte oder abgeholte Bestellungen möglich.",
        )
    if campaign.status != Campaign.Status.FULFILLING:
        raise ValidationError(
            "Fehlmengen-Gutschriften sind nur in der Abwicklung bestätigter Bestellungen möglich.",
        )
    if order.payment_receivable_id is None or type(order.total_cents) is not int:
        raise ValidationError("Bestellung hat keine verknüpfte Forderung.")
    if type(expected) is not int or expected != order.revision:
        raise ValidationError("Die Bestellung wurde inzwischen geändert. Bitte neu laden.")
    positions, total_cents = _shortfall_amounts(order, entries)
    receivable = order.payment_receivable
    liability = balances.liability(receivable)
    new_liability = liability - total_cents
    if new_liability < 0:
        raise ValidationError("Fehlmengen-Gutschrift überschreitet die bestehende Forderung.")
    plan, assigned = _shortfall_release_plan(receivable, new_liability, lock=True)
    identity = _shortfall_release_identity(
        actor, order, submission, reason, reference, final_short_delivery_confirmed,
        positions, liability, assigned, new_liability, plan,
    )
    prepared = {
        "existing": None,
        "submission": submission,
        "reason": reason,
        "short_delivery_reference": reference,
        "final_short_delivery_confirmed": final_short_delivery_confirmed,
        "entries": entries,
        "positions": positions,
        "total_cents": total_cents,
        "receivable": receivable,
        "liability_cents": liability,
        "assigned_cents": assigned,
        "new_liability_cents": new_liability,
        "release_plan": plan,
        "identity": identity,
    }
    return None, prepared


@transaction.atomic
def shortfall_credit_preview(
    request, order_id, expected, quantities, submission_id, reason,
    short_delivery_reference="", final_short_delivery_confirmed=False,
):
    actor = _lock_actor(request)
    payment_access.require(request, manage=True)
    order, campaign, member = _load_order_locked(request, actor, order_id, admin=True)
    _require_campaign_scope(request, actor, campaign)
    _require_member_scope(request, member)
    payment_access.require(request, manage=True)
    mfa.require_recent(request, actor)
    existing, prepared = _shortfall_prepare(
        request, actor, order, campaign, member, expected, quantities, submission_id, reason,
        short_delivery_reference, final_short_delivery_confirmed,
    )
    _require_campaign_scope(request, actor, campaign)
    _require_member_scope(request, member)
    payment_access.require(request, manage=True)
    mfa.require_recent(request, actor)
    if existing is not None:
        return {
            "existing": existing, "release_plan": [], "total_cents": existing.total_cents,
            "release_token": "",  # nosec B105 - signed preview, not a password
            "positions": existing.positions,
        }
    token = _shortfall_release_token(prepared["identity"])
    plan_rows = []
    plan = prepared["release_plan"]
    if plan:
        allocations = {
            row.pk: row for row in prepared["receivable"].allocations
            .select_related("payment").filter(pk__in=[entry[0] for entry in plan])
        }
        for allocation_id, _payment_id, release_cents, available_cents in plan:
            allocation = allocations.get(allocation_id)
            payment = allocation.payment if allocation is not None else None
            plan_rows.append({
                "allocation_id": allocation_id,
                "payment_id": _payment_id,
                "payment_reference": payment.reference if payment is not None else "",
                "payment_method": payment.get_method_display() if payment is not None else "",
                "payment_received_on": payment.received_on if payment is not None else None,
                "release_cents": release_cents,
                "available_cents": available_cents,
                "release_label": pricing.money(release_cents),
                "available_label": pricing.money(available_cents),
            })
    positions = [
        {
            **row,
            "unit_price_label": pricing.money(row["unit_price_cents"]),
            "amount_label": pricing.money(row["amount_cents"]),
        }
        for row in prepared["positions"]
    ]
    return {
        "existing": None,
        "positions": positions,
        "total_cents": prepared["total_cents"],
        "total_label": pricing.money(prepared["total_cents"]),
        "liability_cents": prepared["liability_cents"],
        "assigned_cents": prepared["assigned_cents"],
        "new_liability_cents": prepared["new_liability_cents"],
        "liability_label": pricing.money(prepared["liability_cents"]),
        "assigned_label": pricing.money(prepared["assigned_cents"]),
        "new_liability_label": pricing.money(prepared["new_liability_cents"]),
        "release_plan": plan,
        "release_plan_rows": plan_rows,
        "release_cents": sum(row[2] for row in plan),
        "release_cents_label": pricing.money(sum(row[2] for row in plan)),
        "release_token": token,
        "submission_id": prepared["submission"],
        "reason": prepared["reason"],
        "short_delivery_reference": prepared["short_delivery_reference"],
    }


@transaction.atomic
def credit_shortfall(
    request, order_id, expected, quantities, submission_id, reason, release_token="",  # nosec B107 - signed preview, not a password
    short_delivery_reference="", final_short_delivery_confirmed=False,
):
    actor = _lock_actor(request)
    payment_access.require(request, manage=True)
    order, campaign, member = _load_order_locked(request, actor, order_id, admin=True)
    _require_campaign_scope(request, actor, campaign)
    _require_member_scope(request, member)
    payment_access.require(request, manage=True)
    mfa.require_recent(request, actor)
    existing, prepared = _shortfall_prepare(
        request, actor, order, campaign, member, expected, quantities, submission_id, reason,
        short_delivery_reference, final_short_delivery_confirmed,
    )
    _require_campaign_scope(request, actor, campaign)
    _require_member_scope(request, member)
    payment_access.require(request, manage=True)
    mfa.require_recent(request, actor)
    if existing is not None:
        return existing
    _verify_shortfall_release_token(release_token, prepared["identity"])
    positions = prepared["positions"]
    total_cents = prepared["total_cents"]
    receivable = prepared["receivable"]
    submission = prepared["submission"]
    reason = prepared["reason"]
    reference = prepared["short_delivery_reference"]
    plan = prepared["release_plan"]
    release_reason = f"Fehlmengen-Gutschrift Bestellung {order.order_number}: {reason}"[:300]
    releases = []
    if plan:
        allocations = {
            row.pk: row for row in receivable.allocations.select_for_update(of=("self",))
            .filter(pk__in=[entry[0] for entry in plan])
        }
        for allocation_id, _payment_id, release_amount, _available in plan:
            allocation = allocations.get(allocation_id)
            if allocation is None:
                raise ValidationError(
                    "Der Freigabeplan hat sich geändert. Bitte Vorschau neu laden.",
                )
            releases.append(ledger.release(
                allocation=allocation, source="orders:shortfall",
                reference=f"{submission}:{allocation_id}", amount_cents=release_amount,
                reason=release_reason, actor=actor,
            ))
    adjustment = ledger.adjust_receivable(
        receivable=receivable, source="orders:shortfall",
        reference=f"{order.order_number}:{submission}", delta_cents=-total_cents,
        reason=release_reason, actor=actor,
    )
    try:
        with transaction.atomic():
            credit = OrderShortfallCredit.objects.create(
                order=order, submission_id=submission, reason=reason, actor=actor,
                positions=positions, total_cents=total_cents,
                short_delivery_reference=reference,
                final_short_delivery_confirmed=True,
                payment_receivable=receivable, adjustment=adjustment,
            )
    except IntegrityError:
        raise ValidationError("Vorgangskennung ist bereits anderweitig verwendet.") from None
    order.revision += 1
    order.save(update_fields=["revision", "updated_at"])
    _bump_campaign_revision(campaign)
    release_cents = sum(release.amount_cents for release in releases)
    _audit(actor, "order_shortfall_credited", {
        "order_number": order.order_number, "campaign_title": campaign.title,
        "reason": reason, "positions": positions, "items": positions,
        "short_delivery_reference": reference,
        "final_short_delivery_confirmed": True,
        "total_cents": total_cents, "status": order.status,
        "adjustment_id": str(adjustment.pk),
        "adjustment_reference": adjustment.reference,
        "adjustment_cents": -total_cents,
        "receivable_reference": order.order_number,
        "release_ids": [str(release.pk) for release in releases],
        "release_references": [release.reference for release in releases],
        "release_cents": release_cents,
        "release_plan": plan,
        "source": "verwaltung",
        **_member_details(member), "actor_is_member": _actor_member(actor, member),
    }, campaign=campaign, order=order)
    return credit
