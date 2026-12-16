"""Atomic manual receipt and initial allocation; authorization belongs to the caller."""

from dataclasses import dataclass, field

from django.core.exceptions import ValidationError
from django.db import transaction

from members.models import Member

from . import credit, duplicates, ledger
from .models import ManualBookingDecision, Receivable


@dataclass(frozen=True)
class Booking:
    member: Member | None
    reference: str
    amount_cents: int
    method: str
    details: ledger.ReceiptDetails
    reason: str = "Manueller Zahlungseingang"
    donation_cents: int = 0
    allocations: dict[int, int] = field(default_factory=dict)
    keep_credit: bool = False
    duplicate_token: str = ""
    duplicate_reason: str = ""


def allocation_plan(booking):
    plan = ledger.release_plan(booking.allocations)
    if booking.details.received_on is None:
        raise ValidationError("Bitte tatsächliches Zahlungsdatum angeben.")
    if booking.member is None and plan:
        raise ValidationError("Spenden ohne Mitglied können keiner Forderung zugeordnet werden.")
    return plan


@transaction.atomic
def book(actor, booking):
    plan = allocation_plan(booking)
    payment, created = ledger.create_manual_payment(
        member=booking.member, source="manual-portal", reference=booking.reference, amount_cents=booking.amount_cents,
        method=booking.method, reason=booking.reason, actor=actor, donation_cents=booking.donation_cents,
        details=booking.details,
    )
    source = f"manual:{payment.pk}"
    if not created:
        previous = dict(payment.allocations.filter(source=source).values_list("receivable_id", "amount_cents"))
        decision = ManualBookingDecision.objects.filter(payment=payment).first()
        if previous != plan or (decision and (
            decision.keep_credit != booking.keep_credit or decision.duplicate_reason != booking.duplicate_reason.strip()
        )):
            raise ValidationError("Buchungsreferenz wurde bereits mit anderen Angaben verwendet.")
        return payment
    duplicate_reason, candidate_ids = duplicates.verify(actor, payment, booking, plan)
    ManualBookingDecision.objects.create(
        payment=payment, keep_credit=booking.keep_credit, duplicate_reason=duplicate_reason,
        candidate_ids=candidate_ids,
    )
    rows = Receivable.objects.filter(member_id=payment.member_id, pk__in=plan).in_bulk()
    if rows.keys() != plan.keys():
        raise ValidationError("Forderung gehört nicht zum gewählten Mitglied oder ist nicht vorhanden.")
    if sum(plan.values()) > payment.amount_cents - payment.donation_cents:
        raise ValidationError("Zuordnungen übersteigen den verfügbaren Zahlungsanteil.")
    for key, cents in sorted(plan.items()):
        ledger.allocate(
            payment=payment, receivable=rows[key], source=source, reference=str(key),
            amount_cents=cents, reason=booking.reason, actor=actor,
        )
    if (booking.member is not None and not plan and not booking.keep_credit
            and payment.amount_cents > payment.donation_cents):
        credit.settle(actor, booking.member)
    return payment
