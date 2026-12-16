"""Bounded duplicate review for manual portal receipts, not an automatic merge."""

import hashlib
import json

from django.core import signing
from django.core.exceptions import ValidationError
from django.db.models import Q

from . import ledger
from .models import Payment

SALT = "payments.manual.duplicates.v1"
MAX_CANDIDATES = 25


class ReviewRequired(ValidationError):
    def __init__(self, candidates, token):
        super().__init__("Möglicherweise wurde diese Zahlung bereits erfasst. Bitte die Belege prüfen.")
        self.candidates = candidates
        self.token = token


def candidates_for(payment):
    # A reference may be reused, e.g. a recurring payment purpose.
    similar = Q(member_id=payment.member_id, received_on=payment.received_on,
                amount_cents=payment.amount_cents)
    if payment.external_reference:
        similar |= Q(external_reference__iexact=payment.external_reference)
    rows = list(Payment.objects.filter(method=payment.method).exclude(pk=payment.pk).filter(
        similar,
    ).select_related("member").order_by("-received_on", "-pk")[:MAX_CANDIDATES + 1])
    if len(rows) > MAX_CANDIDATES:
        raise ValidationError("Zu viele ähnliche Belege. Bitte die Belegreferenz und den Finanzbestand prüfen.")
    return rows


def review_identity(actor, payment, booking, plan, candidates):
    values = [
        str(actor.pk), payment.reference, str(payment.member_id), payment.amount_cents, payment.method,
        payment.received_on.isoformat(), payment.external_reference, payment.donor_name,
        payment.donation_cents, payment.reason, booking.keep_credit, sorted(plan.items()),
        [row.pk for row in candidates],
    ]
    return hashlib.sha256(json.dumps(values, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def verify(actor, payment, booking, plan):
    candidates = candidates_for(payment)
    if not candidates:
        if booking.duplicate_token or booking.duplicate_reason:
            raise ValidationError("Keine aktuelle Dublettenprüfung erforderlich. Bitte Formular neu öffnen.")
        return "", []
    identity = review_identity(actor, payment, booking, plan, candidates)
    try:
        submitted = signing.loads(booking.duplicate_token, salt=SALT, max_age=1800)
    except signing.BadSignature:
        submitted = None
    if submitted != identity or not booking.duplicate_reason.strip():
        raise ReviewRequired(candidates, signing.dumps(identity, salt=SALT))
    return ledger.bounded(booking.duplicate_reason.strip(), 300), [row.pk for row in candidates]
