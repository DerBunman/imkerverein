"""One SQL snapshot for the selected statement and its payment instructions."""
from dataclasses import dataclass
from datetime import date

from django.db.models import BigIntegerField, Case, F, OuterRef, Subquery, When
from django.db.models.functions import JSONObject

from payments import balances
from payments.models import Receivable

from . import payment_policy
from .models import AnnualCorrection


@dataclass(frozen=True)
class BankDetails:
    pk: int
    valid_from: date
    recipient: str
    iban: str


@dataclass(frozen=True)
class PaymentInstructions:
    open_cents: int
    reference: str
    bank: BankDetails | None


def statements(rows, *, revision=None):
    """Annotate already scoped assessments; None selects the latest immutable correction."""
    corrections = AnnualCorrection.objects.filter(assessment_id=OuterRef("pk")).order_by("-pk")
    if revision is not None:
        corrections = corrections.filter(pk=revision) if revision else corrections.none()
    rows = rows.annotate(
        statement_correction_id=Subquery(corrections.values("pk")[:1]),
    ).alias(statement_receivable_id=Case(
        When(statement_correction_id__isnull=True, then=F("receivable_id")),
        default=Subquery(corrections.values("receivable_id")[:1]),
        output_field=BigIntegerField(),
    ))
    receipt = balances.receivable_rows(Receivable.objects.filter(
        pk=OuterRef("statement_receivable_id"), member_id=OuterRef("member_id"),
    ))
    bank = payment_policy.effective_rows().annotate(snapshot=JSONObject(
        pk=F("pk"), valid_from=F("valid_from"), recipient=F("recipient"), iban=F("iban"),
    ))
    return rows.annotate(
        statement_receipt=Subquery(receipt.annotate(snapshot=JSONObject(
            open_cents=F("open_cents"), reference=F("reference"),
        )).values("snapshot")[:1]),
        statement_bank=Subquery(bank.values("snapshot")[:1]),
    )


def correction_for(assessment):
    if assessment.statement_correction_id is None:
        return None
    # Read the chosen immutable row by key; never choose the latest again.
    return assessment.corrections.select_related("colony_revision").get(pk=assessment.statement_correction_id)


def payment_instructions(assessment):
    receipt = assessment.statement_receipt
    if receipt is None:
        return PaymentInstructions(0, "", None)
    bank = assessment.statement_bank
    details = (
        BankDetails(bank["pk"], date.fromisoformat(bank["valid_from"]), bank["recipient"], bank["iban"])
        if receipt["open_cents"] > 0 and bank is not None else None
    )
    return PaymentInstructions(receipt["open_cents"], receipt["reference"], details)
