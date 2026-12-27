"""Manual association evidence forms and transactional record services (#96)."""
import uuid
from decimal import Decimal

from django import forms
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import Http404
from django.utils import timezone

from accounts import role_admin
from members import member_admin
from members.models import ColonyReportingYear
from payments import access

from .association_projection import MAX_CENTS, summarize
from .models import (
    AssociationAudit,
    AssociationEvidence,
    AssociationEvidenceAdjustment,
)

MAX_REASON_LENGTH = 300
MAX_RECIPIENT_LENGTH = 180


class EvidenceForm(forms.Form):
    kind = forms.ChoiceField(label="Vorgang", choices=AssociationEvidence.Kind.choices)
    liability_recipient = forms.CharField(
        label="Verbindlichkeitsempfänger (wirtschaftlicher Empfänger)",
        max_length=180, required=False,
        help_text="Empfänger aus der Abrechnung, dem die Zahlung zugeordnet wird. Leer = wie tatsächlicher Empfänger.",
    )
    recipient = forms.CharField(
        label="Tatsächlicher Zahlungsempfänger / Zahlungsweg", max_length=180,
    )
    reference = forms.CharField(label="Externe Belegreferenz / Nachweis", max_length=160)
    occurred_on = forms.DateField(label="Tatsächliches Datum",
                                  widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    amount = forms.DecimalField(label="Betrag in EUR", required=False,
                                min_value=Decimal("0.01"), max_digits=12, decimal_places=2)
    reason = forms.CharField(label="Grund / Verwendungszweck", max_length=300)
    confirm = forms.BooleanField(label="Externen Vorgang tatsächlich durchgeführt und geprüft")

    def clean(self):
        data = super().clean()
        if not data.get("liability_recipient"):
            for alias in ("economic_recipient", "obligation_recipient", "debtor_recipient"):
                alias_value = str(self.data.get(alias) or "").strip()
                if alias_value:
                    data["liability_recipient"] = alias_value
                    break
        if data.get("occurred_on") and data["occurred_on"] > timezone.localdate():
            self.add_error("occurred_on", "Das Datum darf nicht in der Zukunft liegen.")
        if data.get("kind") == AssociationEvidence.Kind.REPORT and data.get("amount") is not None:
            self.add_error("amount", "Eine Meldung ist keine Zahlung.")
        if data.get("kind") in {AssociationEvidence.Kind.REMITTANCE, AssociationEvidence.Kind.INVOICE} \
                and data.get("amount") is None:
            self.add_error("amount", "Bitte tatsächlichen Zahlbetrag angeben.")
        return data


class AdjustmentForm(forms.Form):
    submission_id = forms.UUIDField(widget=forms.HiddenInput)
    expected_net_cents = forms.IntegerField(
        widget=forms.HiddenInput, required=True, min_value=0,
    )
    expected_adjustment_count = forms.IntegerField(
        widget=forms.HiddenInput, required=True, min_value=0,
    )
    amount_delta = forms.DecimalField(
        label="Betragsdifferenz in EUR (Nachtrag positiv, Gegenbetrag negativ)",
        min_value=Decimal("-10000000000"), max_value=Decimal("10000000000"),
        max_digits=14, decimal_places=2,
    )
    occurred_on = forms.DateField(
        label="Tatsächliches Korrekturdatum",
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
    )
    reference = forms.CharField(label="Externe Belegreferenz der Korrektur", max_length=160)
    reason = forms.CharField(label="Grund der Korrektur", max_length=300)
    confirm = forms.BooleanField(label="Gegen-/Nachtrag tatsächlich belegt und geprüft")

    def clean(self):
        data = super().clean()
        if data.get("occurred_on") and data["occurred_on"] > timezone.localdate():
            self.add_error("occurred_on", "Das Datum darf nicht in der Zukunft liegen.")
        if data.get("amount_delta") == 0:
            self.add_error("amount_delta", "Die Differenz darf nicht 0,00 EUR sein.")
        return data


@transaction.atomic
def record_evidence(request, year, data, *, summarize_func=summarize):
    role_admin.lock_control()
    actor = member_admin.actor_for(request, lock=True)
    access.require(request, manage=True)
    if actor is None:
        raise PermissionDenied
    year = ColonyReportingYear.objects.select_for_update().get(pk=year.pk)
    key = {name: data[name] for name in ("kind", "recipient", "reference")}
    liability_recipient = str(data.get("liability_recipient") or "").strip()
    if len(liability_recipient) > MAX_RECIPIENT_LENGTH:
        raise ValidationError("Verbindlichkeitsempfänger darf maximal 180 Zeichen lang sein.")
    amount = int((data["amount"] * 100).to_integral_exact()) if data["amount"] is not None else None
    reason = str(data.get("reason") or "").strip()
    if len(reason) > MAX_REASON_LENGTH:
        raise ValidationError("Grund darf maximal 300 Zeichen lang sein.")
    existing = AssociationEvidence.objects.filter(campaign=year, **key).first()
    if existing:
        if existing.amount_cents != amount or existing.occurred_on != data["occurred_on"]:
            raise ValidationError("Belegreferenz bereits mit abweichenden Angaben erfasst.")
        if existing.liability_recipient != liability_recipient:
            raise ValidationError(
                "Belegreferenz bereits mit abweichendem Verbindlichkeitsempfänger erfasst.",
            )
        if reason and existing.reason and existing.reason != reason:
            raise ValidationError("Belegreferenz bereits mit abweichendem Grund erfasst.")
        return existing
    if not reason:
        raise ValidationError("Bitte einen Grund für den neuen Verbandsnachweis angeben.")
    evidence = AssociationEvidence.objects.create(
        campaign=year, **key, liability_recipient=liability_recipient,
        occurred_on=data["occurred_on"], amount_cents=amount,
        reason=reason, submission_id=uuid.uuid4(), snapshot=summarize_func(year), actor=actor,
    )
    AssociationAudit.objects.create(
        campaign=year, evidence=evidence, actor=actor, action="evidence_create", reason=reason,
        details={
            "kind": evidence.kind, "recipient": evidence.recipient,
            "liability_recipient": evidence.liability_recipient,
            "reference": evidence.reference, "occurred_on": evidence.occurred_on.isoformat(),
            "amount_cents": evidence.amount_cents,
        },
    )
    return evidence


def _parse_cents(value):
    if value is None:
        return 0
    return int((value * 100).to_integral_exact())


def _adjustment_values(data, evidence):
    if data["occurred_on"] < evidence.occurred_on:
        raise ValidationError("Das Korrekturdatum darf nicht vor dem ursprünglichen Nachweis liegen.")
    delta = _parse_cents(data["amount_delta"])
    if not -MAX_CENTS <= delta <= MAX_CENTS or delta == 0:
        raise ValidationError("Ungültige Betragsdifferenz.")
    reference = str(data["reference"]).strip()
    reason = str(data["reason"]).strip()
    if not reference or not reason:
        raise ValidationError("Belegreferenz und Grund der Korrektur sind erforderlich.")
    return delta, reference, reason


def _replayed_adjustment(evidence, actor, data, values):
    delta, reference, reason = values
    submission_id = data["submission_id"]
    existing = AssociationEvidenceAdjustment.objects.filter(submission_id=submission_id).first()
    if existing is None:
        return None
    expected = {
        "evidence_id": evidence.pk, "amount_delta_cents": delta,
        "occurred_on": data["occurred_on"], "reference": reference,
        "reason": reason, "actor_id": actor.pk,
    }
    if any(getattr(existing, key) != value for key, value in expected.items()):
        raise ValidationError("Vorgangsreferenz wurde bereits mit anderen Angaben verwendet.")
    return existing


def _validate_adjustment_sequence(evidence, adjustments, candidate):
    delta, occurred_on = candidate
    events = [
        (evidence.occurred_on, 0, 0, evidence.amount_cents),
        *[
            (adjustment.occurred_on, 1, adjustment.pk, adjustment.amount_delta_cents)
            for adjustment in adjustments
        ],
        (occurred_on, 2, 0, delta),
    ]
    events.sort(key=lambda item: (item[0], item[1], item[2]))
    balance = 0
    for _date, _order, _pk, amount in events:
        balance += amount
        if balance < 0:
            raise ValidationError(
                "Rückdatierte Korrektur würde einen Zwischen- oder Endsaldo negativ machen.",
            )
        if balance > MAX_CENTS:
            raise ValidationError("Korrigierter Nachweis überschreitet den zulässigen Höchstbetrag.")
    return balance


@transaction.atomic
def record_evidence_adjustment(request, campaign, evidence, data):
    role_admin.lock_control()
    actor = member_admin.actor_for(request, lock=True)
    access.require(request, manage=True)
    if actor is None:
        raise PermissionDenied
    campaign = ColonyReportingYear.objects.select_for_update().get(pk=campaign.pk)
    evidence = AssociationEvidence.objects.select_for_update().filter(
        pk=evidence.pk, campaign=campaign,
    ).first()
    if evidence is None:
        raise Http404
    if evidence.kind == AssociationEvidence.Kind.REPORT:
        raise ValidationError("Eine Meldung ist kein Geldbetrag und kann nicht betragsmäßig korrigiert werden.")
    if "expected_net_cents" not in data or "expected_adjustment_count" not in data:
        raise ValidationError(
            "Bestätigter Ausgangsstand fehlt. Bitte Seite neu laden und erneut bestätigen.",
        )
    expected_net = data["expected_net_cents"]
    expected_count = data["expected_adjustment_count"]
    if (
        type(expected_net) is not int or type(expected_count) is not int
        or expected_net < 0 or expected_count < 0
    ):
        raise ValidationError(
            "Bestätigter Ausgangsstand ist ungültig. Bitte Seite neu laden.",
        )
    values = _adjustment_values(data, evidence)
    delta, reference, reason = values
    replayed = _replayed_adjustment(evidence, actor, data, values)
    if replayed is not None:
        return replayed
    existing_adjustments = list(
        evidence.adjustments.all().order_by("occurred_on", "pk"),
    )
    current_total = evidence.amount_cents + sum(
        adjustment.amount_delta_cents for adjustment in existing_adjustments
    )
    if expected_net != current_total or expected_count != len(existing_adjustments):
        raise ValidationError(
            "Der Ausgangsstand des Nachweises hat sich geändert. Bitte Seite neu laden.",
        )
    duplicate = evidence.adjustments.filter(reference=reference).first()
    if duplicate is not None:
        if (
            duplicate.amount_delta_cents == delta
            and duplicate.occurred_on == data["occurred_on"]
            and duplicate.reason == reason
        ):
            return duplicate
        raise ValidationError(
            "Belegreferenz der Korrektur bereits mit abweichenden Angaben erfasst.",
        )
    new_total = _validate_adjustment_sequence(
        evidence, existing_adjustments, (delta, data["occurred_on"]),
    )
    adjustment = AssociationEvidenceAdjustment.objects.create(
        evidence=evidence, submission_id=data["submission_id"], amount_delta_cents=delta,
        occurred_on=data["occurred_on"], reference=reference, reason=reason, actor=actor,
    )
    AssociationAudit.objects.create(
        campaign=campaign, evidence=evidence, adjustment=adjustment, actor=actor,
        action="evidence_adjust", reason=reason,
        details={
            "evidence_id": evidence.pk, "reference": reference,
            "occurred_on": adjustment.occurred_on.isoformat(),
            "amount_delta_cents": delta,
            "before_cents": current_total, "after_cents": new_total,
        },
    )
    return adjustment
