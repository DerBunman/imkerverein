from typing import ClassVar

from django.conf import settings
from django.db import models


class Receivable(models.Model):
    """Immutable base liability from an approved business record."""

    source = models.CharField(max_length=40)
    reference = models.CharField(max_length=160)
    member = models.ForeignKey("members.Member", on_delete=models.PROTECT, related_name="receivables")
    amount_cents = models.PositiveBigIntegerField()
    currency = models.CharField(default="EUR", max_length=3)
    description = models.CharField(max_length=180)
    due_on = models.DateField()
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["source","reference"], name="payments_receivable_source_ref"),
            models.CheckConstraint(condition=~models.Q(source="") & ~models.Q(reference=""), name="payments_receivable_key_nonblank"),
            models.CheckConstraint(condition=models.Q(amount_cents__gte=0, amount_cents__lte=1000000000000), name="payments_receivable_amount"),
            models.CheckConstraint(condition=models.Q(currency="EUR"), name="payments_receivable_eur"),
        ]


class ReceivableAdjustment(models.Model):
    """Signed correction; original liability is never overwritten."""

    source = models.CharField(max_length=40)
    reference = models.CharField(max_length=160)
    receivable = models.ForeignKey("Receivable", on_delete=models.PROTECT, related_name="adjustments")
    delta_cents = models.BigIntegerField()
    reason = models.CharField(max_length=300)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["source","reference"], name="payments_adjustment_source_ref"),
            models.CheckConstraint(condition=~models.Q(source="") & ~models.Q(reference=""), name="payments_adjustment_key_nonblank"),
            models.CheckConstraint(condition=models.Q(delta_cents__gte=-1000000000000, delta_cents__lte=1000000000000) & ~models.Q(delta_cents=0), name="payments_adjustment_amount"),
        ]


class CaptureExpectation(models.Model):
    """Trusted server-side expectation, not a payment or browser confirmation."""

    provider = models.CharField(max_length=40)
    order_reference = models.CharField(max_length=160)
    member = models.ForeignKey("members.Member", on_delete=models.PROTECT, related_name="capture_expectations")
    amount_cents = models.PositiveBigIntegerField()
    currency = models.CharField(default="EUR", max_length=3)
    recipient_reference = models.CharField(max_length=160)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["provider","order_reference"], name="payments_expected_order"),
            models.CheckConstraint(condition=models.Q(amount_cents__gte=1, amount_cents__lte=1000000000000), name="payments_expected_amount"),
            models.CheckConstraint(condition=models.Q(currency="EUR"), name="payments_expected_eur"),
            models.CheckConstraint(condition=~models.Q(provider="") & ~models.Q(order_reference="") & ~models.Q(recipient_reference=""), name="payments_expected_nonblank"),
        ]


class Payment(models.Model):
    """An incoming receipt, independent of how it is allocated."""

    source = models.CharField(max_length=40)
    reference = models.CharField(max_length=160)
    member = models.ForeignKey("members.Member", on_delete=models.PROTECT, related_name="payments", null=True, blank=True)
    amount_cents = models.PositiveBigIntegerField()
    donation_cents = models.PositiveBigIntegerField(default=0)
    received_on = models.DateField(null=True, blank=True)
    external_reference = models.CharField(max_length=160, blank=True, default="")
    donor_name = models.CharField(max_length=180, blank=True, default="")
    currency = models.CharField(default="EUR", max_length=3)
    method = models.CharField(max_length=12, choices=[("bank", "Überweisung"), ("cash", "Bar"), ("capture", "Provider")])
    expectation = models.OneToOneField("CaptureExpectation", null=True, blank=True, on_delete=models.PROTECT, related_name="payment")
    reason = models.CharField(max_length=300)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["source","reference"], name="payments_payment_source_ref"),
            models.CheckConstraint(condition=~models.Q(source="") & ~models.Q(reference=""), name="payments_payment_key_nonblank"),
            models.CheckConstraint(condition=models.Q(amount_cents__gte=1, amount_cents__lte=1000000000000), name="payments_payment_amount"),
            models.CheckConstraint(condition=models.Q(currency="EUR"), name="payments_payment_eur"),
            models.CheckConstraint(condition=models.Q(donation_cents__lte=models.F("amount_cents")), name="payments_donation_within_receipt"),
            models.CheckConstraint(condition=models.Q(member__isnull=False) | models.Q(donation_cents=models.F("amount_cents"), method__in=["bank", "cash"]), name="payments_nonmember_donation_only"),
            models.CheckConstraint(condition=~models.Q(method="capture") | models.Q(donation_cents=0), name="payments_capture_no_donation"),
            models.CheckConstraint(condition=models.Q(member__isnull=True) | models.Q(donor_name=""), name="payments_donor_without_member"),
            models.CheckConstraint(condition=(models.Q(method="capture", expectation__isnull=False) | models.Q(method__in=["bank", "cash"], expectation__isnull=True)), name="payments_payment_method"),
        ]


class Allocation(models.Model):
    """Assignment of part of a receipt to a liability of the same member."""

    source = models.CharField(max_length=40)
    reference = models.CharField(max_length=160)
    payment = models.ForeignKey("Payment", on_delete=models.PROTECT, related_name="allocations")
    receivable = models.ForeignKey("Receivable", on_delete=models.PROTECT, related_name="allocations")
    amount_cents = models.PositiveBigIntegerField()
    reason = models.CharField(max_length=300)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["source","reference"], name="payments_allocation_source_ref"),
            models.CheckConstraint(condition=~models.Q(source="") & ~models.Q(reference=""), name="payments_allocation_key_nonblank"),
            models.CheckConstraint(condition=models.Q(amount_cents__gte=1, amount_cents__lte=1000000000000), name="payments_allocation_amount"),
        ]


class Refund(models.Model):
    """Recorded external refund or reversal; never initiates a payout."""

    source = models.CharField(max_length=40)
    reference = models.CharField(max_length=160)
    payment = models.ForeignKey("Payment", on_delete=models.PROTECT, related_name="refunds")
    amount_cents = models.PositiveBigIntegerField()
    donation_cents = models.PositiveBigIntegerField(default=0)
    kind = models.CharField(max_length=12, choices=[("refund", "Erstattung"), ("reversal", "Rückbuchung")])
    occurred_on = models.DateField(null=True, blank=True)
    external_reference = models.CharField(max_length=160, blank=True, default="")
    reason = models.CharField(max_length=300)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["source","reference"], name="payments_refund_source_ref"),
            models.UniqueConstraint(fields=["payment", "external_reference"], condition=~models.Q(external_reference=""),
                                    name="payments_refund_external_ref"),
            models.CheckConstraint(condition=~models.Q(source="") & ~models.Q(reference=""), name="payments_refund_key_nonblank"),
            models.CheckConstraint(condition=models.Q(amount_cents__gte=1, amount_cents__lte=1000000000000), name="payments_refund_amount"),
            models.CheckConstraint(condition=models.Q(donation_cents__lte=models.F("amount_cents")), name="payments_refund_donation_limit"),
            models.CheckConstraint(condition=models.Q(kind__in=["refund", "reversal"]), name="payments_refund_kind"),
        ]


class AllocationRelease(models.Model):
    """Audited release of an allocation, optionally caused by a refund."""

    source = models.CharField(max_length=40)
    reference = models.CharField(max_length=160)
    allocation = models.ForeignKey("Allocation", on_delete=models.PROTECT, related_name="releases")
    refund = models.ForeignKey("Refund", on_delete=models.PROTECT, related_name="releases", null=True, blank=True)
    amount_cents = models.PositiveBigIntegerField()
    reason = models.CharField(max_length=300)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["source","reference"], name="payments_release_source_ref"),
            models.CheckConstraint(condition=~models.Q(source="") & ~models.Q(reference=""), name="payments_release_key_nonblank"),
            models.CheckConstraint(condition=models.Q(amount_cents__gte=1, amount_cents__lte=1000000000000), name="payments_release_amount"),
        ]


class CaptureReview(models.Model):
    """Quarantine for a verified but unmatched or conflicting capture; no raw payload."""

    provider = models.CharField(max_length=40)
    capture_reference = models.CharField(max_length=160)
    order_reference = models.CharField(max_length=160)
    evidence_digest = models.CharField(max_length=64)
    amount_cents = models.BigIntegerField()
    currency = models.CharField(max_length=3)
    code = models.CharField(max_length=40)
    expectation = models.ForeignKey("CaptureExpectation", on_delete=models.PROTECT, related_name="reviews", null=True, blank=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["provider","capture_reference","evidence_digest","code"], name="payments_review_evidence"),
        ]


class ManualBookingDecision(models.Model):
    """Original portal booking intent and explicit duplicate-review evidence."""

    payment = models.OneToOneField("Payment", on_delete=models.PROTECT, related_name="manual_decision")
    keep_credit = models.BooleanField(default=False)
    duplicate_reason = models.CharField(max_length=300, blank=True, default="")
    candidate_ids = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)


class PaymentMemberCorrection(models.Model):
    """Audited correction of the account owner, not a cash movement."""

    payment = models.ForeignKey("Payment", on_delete=models.PROTECT, related_name="member_corrections")
    previous_member = models.ForeignKey("members.Member", on_delete=models.PROTECT, related_name="+")
    target_member = models.ForeignKey("members.Member", on_delete=models.PROTECT, related_name="+")
    reference = models.CharField(max_length=160, unique=True)
    reason = models.CharField(max_length=300)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(condition=~models.Q(previous_member=models.F("target_member")),
                                   name="payments_correction_distinct_member"),
        ]
