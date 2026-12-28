"""Shared read-projection helpers for order payment state and member scopes."""
from uuid import UUID

from django.db.models import BigIntegerField, OuterRef, Subquery
from django.utils import timezone

from members import member_admin
from payments import balances
from payments.models import Receivable

from . import pricing


def _as_uuid(value):
    try:
        return UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


def _receivable_open_subquery(ref):
    rows = balances.receivable_rows(Receivable.objects.filter(pk=OuterRef(ref)))
    return Subquery(rows.values("open_cents")[:1], output_field=BigIntegerField())


def _payment_annotation(queryset):
    return queryset.annotate(payment_open_cents=Subquery(
        balances.receivable_rows(
            Receivable.objects.filter(pk=OuterRef("payment_receivable_id")),
        ).values("open_cents")[:1],
        output_field=BigIntegerField(),
    ))


def _payment_state(key, label, tone="neutral", overdue=False):
    return {"key": key, "label": label, "tone": tone, "overdue": overdue}


def effective_payment_status(order):
    """Return label/tone/overdue for an order annotated with payment_open_cents."""
    if order.status == "cancelled":
        key, label = (
            ("cancelled", "Storniert – Forderung reduziert") if order.payment_receivable_id
            else ("none", "Storniert")
        )
        return _payment_state(key, label)
    if order.status == "reserved":
        return _payment_state("reserved", "Keine Forderung (Preis ausstehend)")
    open_cents = getattr(order, "payment_open_cents", None)
    if open_cents is None:
        key, label, tone, overdue = "unknown", "Unbekannt", "neutral", False
    elif open_cents <= 0:
        key, label, tone, overdue = "paid", "Bezahlt", "success", False
    else:
        overdue = bool(order.due_on and order.due_on < timezone.localdate())
        if overdue:
            key, label, tone = "overdue", "Überfällig", "warning"
        elif order.total_cents is not None and open_cents < order.total_cents:
            key, label, tone = "partial", "Teilweise bezahlt", "warning"
        else:
            key, label, tone = "open", "Offen", "warning"
    return _payment_state(key, label, tone, overdue)


def decorate_order(order):
    order.payment = effective_payment_status(order)
    order.payment_label = order.payment["label"]
    order.payment_tone = order.payment["tone"]
    order.payment_overdue = order.payment["overdue"]
    order.total_label = pricing.money(order.total_cents)
    order.open_label = pricing.money(getattr(order, "payment_open_cents", None))
    return order


def member_scope_projection(request):
    return member_admin.scopes_many(request, member_admin.READ, member_admin.MANAGE)


def member_scope_has_any(scopes):
    return any(value is None or bool(value) for value in scopes.values())


def visible_members_from_scopes(scopes):
    return member_admin.visible_from_scopes(scopes[member_admin.READ], scopes[member_admin.MANAGE])
