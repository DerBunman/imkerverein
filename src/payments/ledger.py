"""Trusted domain API, not an HTTP API.

All callers must authorize the business action and object before invoking these
services. No provider requests, payouts, role grants or user-facing endpoints.
Serialize mutations for a member, and enforce source identity across members.
"""
from dataclasses import dataclass
from datetime import date

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from members.models import Member

from . import balances
from .models import (
    Allocation,
    AllocationRelease,
    Payment,
    Receivable,
    ReceivableAdjustment,
    Refund,
)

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


def check_payment_owner(payment):
    if Payment.objects.values_list("member_id", flat=True).get(pk=payment.pk) != payment.member_id:
        raise ValidationError("Mitgliedszuordnung inzwischen geändert. Bitte neu laden.")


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
    if type(due_on) is not date:
        raise ValidationError("Ungültiges Fälligkeitsdatum.")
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


@dataclass(frozen=True)
class ReceiptDetails:
    received_on: date | None = None
    external_reference: str = ""
    donor_name: str = ""


def optional_text(value, size):
    if not isinstance(value, str) or len(value) > size:
        raise ValidationError("Ungültige oder zu lange Belegangabe.")
    return value.strip()


def receipt_details(member, details):
    if details.received_on is not None and (
        type(details.received_on) is not date or details.received_on > timezone.localdate()
    ):
        raise ValidationError("Ungültiges Zahlungsdatum.")
    donor = optional_text(details.donor_name, 180)
    if member is not None and donor:
        raise ValidationError("Ein Spendername ist nur ohne Mitgliedszuordnung zulässig.")
    return {"received_on": details.received_on, "external_reference": optional_text(details.external_reference, 160),
            "donor_name": donor}


@transaction.atomic
def record_manual_payment(*, member, source, reference, amount_cents, method, reason, actor,
                          donation_cents=0, details=None):
    item, _ = create_manual_payment(
        member=member, source=source, reference=reference, amount_cents=amount_cents, method=method,
        reason=reason, actor=actor, donation_cents=donation_cents, details=details,
    )
    return item


def validate_manual_amount(member, amount_cents, donation_cents):
    amount(amount_cents)
    amount(donation_cents, zero=True)
    if donation_cents > amount_cents or (member is None and donation_cents != amount_cents):
        raise ValidationError("Spendenanteil ungültig; ohne Mitglied ist nur eine reine Spende zulässig.")


def validate_allocation_capacity(cents, available, outstanding):
    if cents > min(available, outstanding):
        raise ValidationError("Zuordnung übersteigt Guthaben oder offenen Forderungsbetrag.")


def validate_release_capacity(cents, releasable):
    if cents > releasable:
        raise ValidationError("Rücknahme übersteigt die noch wirksame Zuordnung.")


@transaction.atomic
def create_manual_payment(*, member, source, reference, amount_cents, method, reason, actor,
                          donation_cents=0, details=None):
    """Return receipt and creation flag for an atomic initial allocation plan."""
    if member is not None:
        lock_member(member.pk)
    validate_manual_amount(member, amount_cents, donation_cents)
    key = identity(source, reference)
    if method not in {"bank", "cash"} or key["source"].startswith("capture:"):
        raise ValidationError("Unzulässige manuelle Zahlungsart oder Quelle.")
    values = {
        "member_id": member.pk if member is not None else None, "amount_cents": amount_cents, "currency": "EUR",
        "donation_cents": donation_cents, "method": method, "expectation_id": None, "reason": bounded(reason, 300),
        **receipt_details(member, details or ReceiptDetails()),
    }
    item, created = Payment.objects.get_or_create(**key, defaults={**values, "actor": actor})
    return verify_existing(item, values), created


@transaction.atomic
def allocate(*, payment, receivable, source, reference, amount_cents, reason, actor):
    if payment.member_id is None or payment.member_id != receivable.member_id:
        raise ValidationError("Zahlung und Forderung müssen demselben Mitglied gehören.")
    lock_member(payment.member_id)
    check_payment_owner(payment)
    key = identity(source, reference)
    values = {"payment_id": payment.pk, "receivable_id": receivable.pk,
              "amount_cents": amount(amount_cents), "reason": bounded(reason, 300)}
    item = existing(Allocation, key, values)
    if item:
        return item
    validate_allocation_capacity(amount_cents, balances.credit(payment), balances.outstanding(receivable))
    return append(Allocation, key, values, actor)


@transaction.atomic
def release(*, allocation, source, reference, amount_cents, reason, actor):
    lock_member(allocation.payment.member_id)
    check_payment_owner(allocation.payment)
    key = identity(source, reference)
    if key["source"].startswith("refund:"):
        raise ValidationError("Reservierte Rückbuchungsquelle.")
    values = {"allocation_id": allocation.pk, "refund_id": None,
              "amount_cents": amount(amount_cents), "reason": bounded(reason, 300)}
    item = existing(AllocationRelease, key, values)
    if item:
        return item
    validate_release_capacity(amount_cents, balances.releasable(allocation))
    return append(AllocationRelease, key, values, actor)


def refund_values(payment, amount_cents, kind, reason, donation_cents):
    if kind not in {"refund", "reversal"}:
        raise ValidationError("Unbekannte Rückbuchungsart.")
    amount(amount_cents)
    amount(donation_cents, zero=True)
    if donation_cents > amount_cents:
        raise ValidationError("Spendenrücknahme übersteigt den Rückzahlungsbetrag.")
    return {"payment_id": payment.pk, "amount_cents": amount_cents,
            "donation_cents": donation_cents, "kind": kind, "reason": bounded(reason, 300)}


def release_plan(releases):
    if releases is None:
        return {}
    if not isinstance(releases, dict) or len(releases) > 100:
        raise ValidationError("Maximal 100 explizite Zuordnungsrücknahmen je Buchung.")
    if any(type(key) is not int or key < 1 for key in releases):
        raise ValidationError("Ungültige Zuordnungsreferenz.")
    return {key: amount(value) for key, value in releases.items()}


def validate_release_plan(payment, plan, refund_amount):
    if plan:
        rows = payment.allocations.filter(pk__in=plan).annotate(released=Sum("releases__amount_cents", default=0))
        available = {row.pk: row.amount_cents - row.released for row in rows}
        if set(available) != set(plan) or any(value > available[key] for key, value in plan.items()):
            raise ValidationError("Unzulässige Zuordnungsrücknahme für diese Zahlung.")
    total = sum(plan.values())
    if total > refund_amount or refund_amount > balances.credit(payment) + total:
        raise ValidationError("Rückbuchung und Zuordnungsrücknahmen überschreiten den verfügbaren Betrag.")


def validate_refund_date(payment, plan, occurred_on):
    """Keep refund/release effective dates on or after payment and allocation dates."""
    if occurred_on is None:
        return
    if (type(occurred_on) is not date or occurred_on > timezone.localdate()
            or (payment.received_on and occurred_on < payment.received_on)):
        raise ValidationError("Ungültiges tatsächliches Rückbuchungsdatum.")
    if plan:
        for created_at in Allocation.objects.filter(pk__in=plan).values_list("created_at", flat=True):
            if occurred_on < timezone.localdate(created_at):
                raise ValidationError(
                    "Das Rückbuchungsdatum darf nicht vor der zugehörigen Zuordnung liegen.",
                )


@transaction.atomic
def record_refund(*, payment, source, reference, amount_cents, kind, reason, actor, releases=None, donation_cents=0,
                  occurred_on=None, external_reference=""):
    """Record an evidenced refund and explicit allocation releases atomically.

    Never initiate a transfer. Releases maps allocation PK to positive cents;
    the caller chooses which receivables reopen. Empty means free credit only.
    """
    if payment.member_id is None:
        payment = Payment.objects.select_for_update().get(pk=payment.pk)
    else:
        lock_member(payment.member_id)
        check_payment_owner(payment)
    key = identity(source, reference)
    values = refund_values(payment, amount_cents, kind, reason, donation_cents)
    plan = release_plan(releases)
    validate_refund_date(payment, {}, occurred_on)
    external_reference = optional_text(external_reference, 160)
    values.update(occurred_on=occurred_on, external_reference=external_reference)
    item = existing(Refund, key, values)
    if item:
        if dict(item.releases.values_list("allocation_id", "amount_cents")) != plan:
            raise ValidationError("Rückbuchungsreferenz wurde bereits anders verwendet.")
        return item
    if external_reference and payment.refunds.filter(external_reference=external_reference).exists():
        raise ValidationError("Dieser Rückbuchungsbeleg wurde für den Zahlungseingang bereits erfasst.")
    if donation_cents > balances.donation(payment):
        raise ValidationError("Rücknahme übersteigt den verbleibenden Spendenanteil.")
    validate_release_plan(payment, plan, amount_cents - donation_cents)
    validate_refund_date(payment, plan, occurred_on)
    item = append(Refund, key, values, actor)
    AllocationRelease.objects.bulk_create([
        AllocationRelease(source=f"refund:{item.pk}", reference=str(allocation_id),
                          allocation_id=allocation_id, refund=item, amount_cents=value,
                          reason=reason, actor=actor)
        for allocation_id, value in plan.items()
    ])
    return item
