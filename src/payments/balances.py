"""Read-only derived amounts. No stored paid flags or mutable totals."""
from django.db.models import Sum

from .models import Allocation, AllocationRelease, Receivable


def total(queryset, field="amount_cents"):
    return queryset.aggregate(value=Sum(field, default=0))["value"]


def allocated(payment):
    return total(payment.allocations) - total(AllocationRelease.objects.filter(allocation__payment=payment))


def credit(payment):
    return payment.amount_cents - total(payment.refunds) - allocated(payment)


def liability(receivable):
    return receivable.amount_cents + total(receivable.adjustments, "delta_cents")


def assigned(receivable):
    return total(receivable.allocations) - total(AllocationRelease.objects.filter(allocation__receivable=receivable))


def outstanding(receivable):
    return liability(receivable) - assigned(receivable)


def releasable(allocation):
    return allocation.amount_cents - total(allocation.releases)


def member_totals(member):
    """Fixed number of aggregates regardless of history size; caller owns read authorization."""
    receivables = Receivable.objects.filter(member=member)
    adjustments = total(receivables.values("adjustments__delta_cents"), "adjustments__delta_cents")
    allocations = total(Allocation.objects.filter(payment__member=member))
    releases = total(AllocationRelease.objects.filter(allocation__payment__member=member))
    net_assigned = allocations - releases
    billed = total(receivables) + adjustments
    received = total(member.payments)
    refunded = total(member.payments.values("refunds__amount_cents"), "refunds__amount_cents")
    return {"billed": billed, "received": received, "refunded": refunded, "assigned": net_assigned,
            "outstanding": billed - net_assigned, "credit": received - refunded - net_assigned}
