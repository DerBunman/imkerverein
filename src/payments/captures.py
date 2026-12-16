"""Verified capture ingestion contract; signature verification belongs to future adapters."""
import hashlib
import json

from django.core.exceptions import ValidationError
from django.db import transaction

from . import ledger
from .models import CaptureExpectation, CaptureReview, Payment


@transaction.atomic
def expect(*, member, provider, order_reference, amount_cents, recipient_reference, actor):
    ledger.lock_member(member.pk)
    key = {"provider": ledger.bounded(provider, 32), "order_reference": ledger.bounded(order_reference, 160)}
    values = {"member_id": member.pk, "amount_cents": ledger.amount(amount_cents),
              "currency": "EUR", "recipient_reference": ledger.bounded(recipient_reference, 160)}
    return ledger.append(CaptureExpectation, key, values, actor)


def validate_evidence(provider, order_reference, capture_reference, amount_cents, currency, recipient_reference):
    ledger.bounded(provider, 32)
    ledger.bounded(order_reference, 160)
    ledger.bounded(capture_reference, 160)
    ledger.amount(amount_cents)
    if not isinstance(currency, str) or len(currency) != 3 or not currency.isascii() or not currency.isalpha():
        raise ValidationError("Ungültiger Währungscode.")
    ledger.bounded(recipient_reference, 160)


def review(evidence, expectation, code, actor):
    digest = hashlib.sha256(json.dumps(evidence, sort_keys=True).encode()).hexdigest()
    item, _ = CaptureReview.objects.get_or_create(
        provider=evidence["provider"], capture_reference=evidence["capture_reference"],
        evidence_digest=digest, code=code,
        defaults={"order_reference": evidence["order_reference"], "amount_cents": evidence["amount_cents"],
                  "currency": evidence["currency"], "expectation": expectation, "actor": actor},
    )
    return item


def mismatch(expected, evidence):
    if expected is None:
        return "unknown_order"
    if evidence["currency"] != expected.currency:
        return "currency"
    if evidence["amount_cents"] != expected.amount_cents:
        return "amount"
    if evidence["recipient_reference"] != expected.recipient_reference:
        return "recipient"
    return None


@transaction.atomic
def record_verified_capture(*, provider, order_reference, capture_reference, amount_cents,
                            currency, recipient_reference, actor):
    """Accept only authoritative evidence already verified by a trusted caller."""
    validate_evidence(provider, order_reference, capture_reference, amount_cents, currency, recipient_reference)
    evidence = {"provider": provider, "order_reference": order_reference, "capture_reference": capture_reference,
                "amount_cents": amount_cents, "currency": currency, "recipient_reference": recipient_reference}
    expected = CaptureExpectation.objects.filter(provider=provider, order_reference=order_reference).first()
    code = mismatch(expected, evidence)
    if code:
        return review(evidence, expected, code, actor)
    ledger.lock_member(expected.member_id)
    key = ledger.identity("capture:" + provider, capture_reference)
    values = {"member_id": expected.member_id, "amount_cents": amount_cents, "currency": currency,
              "method": "capture", "expectation_id": expected.pk, "reason": "Verifizierter Zahlungseingang"}
    prior = Payment.objects.filter(expectation=expected).first()
    if prior and (prior.source != key["source"] or prior.reference != capture_reference):
        return review(evidence, expected, "order_already_paid", actor)
    try:
        # A conflicting cross-member source key is quarantined, not overwritten.
        return ledger.append(Payment, key, values, actor)
    except ValidationError:
        return review(evidence, expected, "capture_conflict", actor)
