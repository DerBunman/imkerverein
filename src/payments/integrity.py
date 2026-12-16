"""Read-only ledger diagnostics. Use a consistent snapshot for operational reports."""

from django.db.models import F, OuterRef, Q, Subquery

from . import balances, ledger
from .models import (
    Allocation,
    AllocationRelease,
    Payment,
    PaymentMemberCorrection,
    Receivable,
    Refund,
)

SAMPLE_LIMIT = 25


def violations():
    allocations = Allocation.objects.annotate(
        released_total=balances.sum_for_key(AllocationRelease, "allocation_id"),
    )
    payments = balances.payment_rows(Payment.objects.all())
    claims = balances.receivable_rows(Receivable.objects.all())
    corrections = PaymentMemberCorrection.objects.all()
    previous = corrections.filter(payment_id=OuterRef("payment_id"), pk__lt=OuterRef("pk")).order_by("-pk")
    latest = corrections.filter(payment_id=OuterRef("pk")).order_by("-pk")
    return {
        "allocation_overreleased": allocations.filter(released_total__gt=F("amount_cents")),
        "foreign_effective_allocation": allocations.filter(amount_cents__gt=F("released_total")).filter(
            Q(payment__member__isnull=True) | ~Q(payment__member_id=F("receivable__member_id")),
        ),
        "negative_payment_credit": payments.filter(credit_cents__lt=0),
        "negative_payment_donation": payments.filter(donation_refund_total__gt=F("donation_cents")),
        "payment_overrefunded": payments.filter(refund_total__gt=F("amount_cents")),
        "invalid_receivable_balance": claims.filter(
            Q(open_cents__lt=0) | Q(release_total__gt=F("assignment_total"))
            | Q(adjustment_total__gt=ledger.MAX_CENTS - F("amount_cents"))
            | Q(adjustment_total__lt=-F("amount_cents")),
        ),
        "foreign_refund_release": AllocationRelease.objects.filter(refund__isnull=False).exclude(
            refund__payment_id=F("allocation__payment_id"),
        ),
        "refund_overreleased": Refund.objects.annotate(
            released_total=balances.sum_for_key(AllocationRelease, "refund_id"),
        ).filter(released_total__gt=F("amount_cents") - F("donation_cents")),
        "broken_member_correction_chain": corrections.annotate(
            previous_target=Subquery(previous.values("target_member_id")[:1]),
        ).filter(previous_target__isnull=False).exclude(previous_member_id=F("previous_target")),
        "wrong_current_member": Payment.objects.annotate(
            latest_target=Subquery(latest.values("target_member_id")[:1]),
        ).filter(latest_target__isnull=False).filter(
            Q(member__isnull=True) | ~Q(member_id=F("latest_target")),
        ),
    }


def scan():
    """Exact counts plus bounded IDs only; no personal data or corrective writes."""
    findings = {}
    for code, rows in violations().items():
        count = rows.count()
        if count:
            findings[code] = {"count": count, "sample_ids": list(
                rows.order_by("pk").values_list("pk", flat=True)[:SAMPLE_LIMIT],
            )}
    return findings
