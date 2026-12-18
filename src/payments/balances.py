"""Read-only derived amounts. No stored paid flags or mutable totals."""
from django.db.models import BigIntegerField, F, OuterRef, Subquery, Sum, Value
from django.db.models.functions import Coalesce

from members.models import Member

from .models import Allocation, AllocationRelease, Payment, Receivable, ReceivableAdjustment, Refund


def total(queryset, field="amount_cents"):
    return queryset.aggregate(value=Sum(field, default=0))["value"]


def allocated(payment):
    return total(payment.allocations) - total(AllocationRelease.objects.filter(allocation__payment=payment))


def donation(payment):
    return payment.donation_cents - total(payment.refunds, "donation_cents")


def credit(payment):
    refunds = payment.refunds.aggregate(gross=Sum("amount_cents", default=0), donations=Sum("donation_cents", default=0))
    return payment.amount_cents - refunds["gross"] - allocated(payment) - payment.donation_cents + refunds["donations"]


def liability(receivable):
    return receivable.amount_cents + total(receivable.adjustments, "delta_cents")


def assigned(receivable):
    return total(receivable.allocations) - total(AllocationRelease.objects.filter(allocation__receivable=receivable))


def outstanding(receivable):
    """Read the base, adjustments, allocations and releases from one SQL snapshot."""
    rows = Receivable.objects.filter(pk=receivable.pk, member_id=receivable.member_id)
    return receivable_rows(rows).values_list("open_cents", flat=True).get()


def releasable(allocation):
    return allocation.amount_cents - total(allocation.releases)


def sum_for_key(model, key_field, amount_field="amount_cents"):
    rows = model.objects.filter(**{key_field: OuterRef("pk")}).order_by().values(key_field)
    totals = rows.annotate(result=Sum(amount_field)).values("result")
    return Coalesce(Subquery(totals, output_field=BigIntegerField()), Value(0), output_field=BigIntegerField())


def member_totals(member):
    """Single SQL snapshot; no fan-out joins or per-row queries. Authorize before use."""
    result = Member.objects.filter(pk=member.pk).annotate(
        billed_base=sum_for_key(Receivable, "member_id"),
        adjustments_total=sum_for_key(ReceivableAdjustment, "receivable__member_id", "delta_cents"),
        allocated_total=sum_for_key(Allocation, "receivable__member_id"),
        released_total=sum_for_key(AllocationRelease, "allocation__receivable__member_id"),
        payment_allocated=sum_for_key(Allocation, "payment__member_id"),
        payment_released=sum_for_key(AllocationRelease, "allocation__payment__member_id"),
        received_total=sum_for_key(Payment, "member_id"),
        refunded_total=sum_for_key(Refund, "payment__member_id"),
        donations_total=sum_for_key(Payment, "member_id", "donation_cents"),
        donations_refunded=sum_for_key(Refund, "payment__member_id", "donation_cents"),
    ).values("billed_base", "adjustments_total", "allocated_total", "released_total",
             "received_total", "refunded_total", "donations_total", "donations_refunded",
             "payment_allocated", "payment_released").get()
    billed = result["billed_base"] + result["adjustments_total"]
    assigned_total = result["allocated_total"] - result["released_total"]
    received, refunded = result["received_total"], result["refunded_total"]
    donation_total = result["donations_total"] - result["donations_refunded"]
    payment_assigned = result["payment_allocated"] - result["payment_released"]
    return {"billed": billed, "received": received, "refunded": refunded, "assigned": assigned_total,
            "outstanding": billed - assigned_total, "credit": received - refunded - payment_assigned - donation_total}


def receivable_rows(rows):
    """Bounded callers select rows; independent aggregates avoid join fan-out."""
    return rows.annotate(
        adjustment_total=sum_for_key(ReceivableAdjustment, "receivable_id", "delta_cents"),
        assignment_total=sum_for_key(Allocation, "receivable_id"),
        release_total=sum_for_key(AllocationRelease, "allocation__receivable_id"),
    ).annotate(open_cents=F("amount_cents") + F("adjustment_total") - F("assignment_total") + F("release_total"))


def payment_rows(rows):
    """Available non-donation balance, including refunds and allocation releases."""
    return rows.annotate(
        refund_total=sum_for_key(Refund, "payment_id"),
        donation_refund_total=sum_for_key(Refund, "payment_id", "donation_cents"),
        assignment_total=sum_for_key(Allocation, "payment_id"),
        release_total=sum_for_key(AllocationRelease, "allocation__payment_id"),
    ).annotate(credit_cents=F("amount_cents") - F("donation_cents") - F("refund_total")
               + F("donation_refund_total") - F("assignment_total") + F("release_total"))
