"""Record already evidenced external manual refunds; never initiate a payout."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from accounts import role_admin
from members import member_admin

from . import access, allocation_edit, ledger
from .models import Payment


@transaction.atomic
def execute(request, payment_id, data):
    role_admin.lock_control()
    actor = member_admin.actor_for(request, lock=True)
    if actor is None:
        raise PermissionDenied
    access.require(request, manage=True)
    payment = Payment.objects.get(pk=payment_id)
    if payment.method not in {"bank", "cash"}:
        raise ValidationError("Provider-Zahlungen sind hier nicht rückbuchbar.")
    if payment.member_id is not None:
        ledger.lock_member(payment.member_id)
        ledger.check_payment_owner(payment)
    else:
        payment = Payment.objects.select_for_update().get(pk=payment.pk)
    reference = allocation_edit.reference_for(actor, payment, "refund", data["token"])
    if not data["confirm"] or data["occurred_on"] is None:
        raise ValidationError("Tatsächlichen Geldabfluss bestätigen und Datum angeben.")
    return ledger.record_refund(
        payment=payment, source="manual-refund", reference=reference,
        amount_cents=data["amount_cents"], donation_cents=data["donation_cents"],
        kind=data["kind"], reason=data["reason"], actor=actor, releases=data["releases"],
        occurred_on=data["occurred_on"], external_reference=ledger.bounded(data["external_reference"], 160),
    )
