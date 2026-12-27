"""Ledger check group for the read-only finance integrity diagnostics."""
from django.db.models import CharField, F, Q, Value
from django.db.models.functions import Cast, Concat

from . import balances, integrity
from .finance_integrity_core import MAX_CENTS
from .models import AllocationRelease, Payment, PaymentMemberCorrection


def _invalid_refund_release_source():
    reserved = Q(source__startswith="refund:")
    expected_source = Concat(Value("refund:"), Cast("refund_id", CharField()))
    return AllocationRelease.objects.filter(
        reserved & (
            Q(refund__isnull=True)
            | ~Q(source=expected_source)
            | ~Q(reference=Cast("allocation_id", CharField()))
        )
        | Q(refund__isnull=False) & ~Q(source=expected_source),
    )


def ledger_violations():
    """Reuse the ten established ledger classes plus additional conservation checks."""
    result = dict(integrity.violations())
    payments = balances.payment_rows(Payment.objects.all())
    result["payment_balance_out_of_range"] = payments.filter(
        Q(credit_cents__gt=F("amount_cents")) | Q(credit_cents__gt=MAX_CENTS),
    )
    result["nonmember_payment_credit"] = payments.filter(member__isnull=True).exclude(
        credit_cents=0,
    )
    result["invalid_refund_release_source"] = _invalid_refund_release_source()
    result["invalid_member_correction"] = PaymentMemberCorrection.objects.filter(
        ~Q(payment__method__in=["bank", "cash"]) | Q(payment__donation_cents__gt=0),
    )
    return result


