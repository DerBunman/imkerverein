"""Trusted domain API, not an HTTP API.

All callers must authorize the business action and object before invoking these
services. No provider requests, payouts, role grants or user-facing endpoints.
Serialize mutations for a member, and enforce source identity across members.
"""
from django.core.exceptions import ValidationError
from django.db import transaction

from members.models import Member

from . import balances
from .models import Allocation, AllocationRelease, Payment, Receivable, ReceivableAdjustment, Refund

MAX_CENTS = 10**12


def amount(value, *, zero=False, signed=False):
    minimum = -MAX_CENTS if signed else int(not zero)
    if type(value) is not int or not minimum <= value <= MAX_CENTS or (signed and value == 0):
        raise ValidationError("Ungültiger Betrag in Cent.")
    return value


def bounded(value, size):
    if not isinstance(value, str) or not value.strip() or len(value) > size:
        raise ValidationError("Pflichtangabe fehlt oder ist zu lang.")
    return value


def identity(source, reference):
    return {"source": bounded(source, 40), "reference": bounded(reference, 160)}


def lock_member(member_id):
    return Member.objects.select_for_update().get(pk=member_id)


def verify_existing(item, values):
    if any(getattr(item, name) != value for name, value in values.items()):
        raise ValidationError("Buchungsreferenz wurde bereits mit anderen Angaben verwendet.")
    return item


def existing(model, key, values):
    item = model.objects.filter(**key).first()
    return verify_existing(item, values) if item else None


def append(model, key, values, actor):
    # The unique constraint also handles concurrent collisions across members.
    item, _ = model.objects.get_or_create(**key, defaults={**values, "actor": actor})
    return verify_existing(item, values)


@transaction.atomic
def issue_receivable(*, member, source, reference, amount_cents, description, due_on, actor):
    lock_member(member.pk)
    return append(Receivable, identity(source, reference), {
        "member_id": member.pk, "amount_cents": amount(amount_cents, zero=True),
        "description": bounded(description, 180), "due_on": due_on, "currency": "EUR",
    }, actor)


@transaction.atomic
def adjust_receivable(*, receivable, source, reference, delta_cents, reason, actor):
    lock_member(receivable.member_id)
    key = identity(source, reference)
    values = {"receivable_id": receivable.pk, "delta_cents": amount(delta_cents, signed=True),
              "reason": bounded(reason, 300)}
    item = existing(ReceivableAdjustment, key, values)
    if item:
        return item
    # Reducing a paid liability requires an explicit allocation release first.
    updated = balances.liability(receivable) + delta_cents
    if not balances.assigned(receivable) <= updated <= MAX_CENTS:
        raise ValidationError("Korrektur widerspricht dem zugeordneten Betrag oder Betragslimit.")
    return append(ReceivableAdjustment, key, values, actor)


@transaction.atomic
def record_manual_payment(*, member, source, reference, amount_cents, method, reason, actor):
    lock_member(member.pk)
    if method not in {"bank", "cash"} or source.startswith("capture:"):
        raise ValidationError("Unzulässige manuelle Zahlungsart oder Quelle.")
    return append(Payment, identity(source, reference), {
        "member_id": member.pk, "amount_cents": amount(amount_cents), "currency": "EUR",
        "method": method, "expectation_id": None, "reason": bounded(reason, 300),
    }, actor)


@transaction.atomic
def allocate(*, payment, receivable, source, reference, amount_cents, reason, actor):
    lock_member(payment.member_id)
    if payment.member_id != receivable.member_id:
        raise ValidationError("Zahlung und Forderung müssen demselben Mitglied gehören.")
    key = identity(source, reference)
    values = {"payment_id": payment.pk, "receivable_id": receivable.pk,
              "amount_cents": amount(amount_cents), "reason": bounded(reason, 300)}
    item = existing(Allocation, key, values)
    if item:
        return item
    if amount_cents > min(balances.credit(payment), balances.outstanding(receivable)):
        raise ValidationError("Zuordnung übersteigt Guthaben oder offenen Forderungsbetrag.")
    return append(Allocation, key, values, actor)


@transaction.atomic
def release(*, allocation, source, reference, amount_cents, reason, actor):
    lock_member(allocation.payment.member_id)
    key = identity(source, reference)
    values = {"allocation_id": allocation.pk, "refund_id": None,
              "amount_cents": amount(amount_cents), "reason": bounded(reason, 300)}
    item = existing(AllocationRelease, key, values)
    if item:
        return item
    if amount_cents > balances.releasable(allocation):
        raise ValidationError("Rücknahme übersteigt die noch wirksame Zuordnung.")
    return append(AllocationRelease, key, values, actor)


def refund_values(payment, amount_cents, kind, reason):
    if kind not in {"refund", "reversal"}:
        raise ValidationError("Unbekannte Rückbuchungsart.")
    return {"payment_id": payment.pk, "amount_cents": amount(amount_cents),
            "kind": kind, "reason": bounded(reason, 300)}


@transaction.atomic
def record_refund(*, payment, source, reference, amount_cents, kind, reason, actor):
    """Record already evidenced money leaving the club, never initiate a transfer.

    Release selected allocations explicitly first when the receipt is allocated.
    This keeps the correction decision with the authorized business caller.
    """
    lock_member(payment.member_id)
    key = identity(source, reference)
    values = refund_values(payment, amount_cents, kind, reason)
    item = existing(Refund, key, values)
    if item:
        return item
    if amount_cents > balances.credit(payment):
        raise ValidationError("Rückbuchung übersteigt das freie Guthaben. Zuerst Zuordnungen korrigieren.")
    return append(Refund, key, values, actor)
