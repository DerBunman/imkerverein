from decimal import Decimal
from uuid import uuid4

from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone

from . import ledger, manual

MAX_ALLOCATIONS = 100


def euro_field(label, *, required=True):
    return forms.DecimalField(label=label, min_value=0, max_value=ledger.MAX_CENTS // 100,
                              max_digits=13, decimal_places=2, localize=True, required=required)


def cents(value):
    return int(value * 100) if value is not None else 0


def posted_claim_ids(data):
    ids = set()
    for key in data:
        if not key.startswith("allocation_"):
            continue
        suffix = key.removeprefix("allocation_")
        if not suffix.isascii() or not suffix.isdecimal() or len(suffix) > 18 or int(suffix) < 1:
            raise ValidationError("Ungültige Forderungsreferenz.")
        ids.add(int(suffix))
        if len(ids) > MAX_ALLOCATIONS:
            raise ValidationError("Zu viele Forderungszuordnungen.")
    return ids


class BookingForm(forms.Form):
    reference = forms.UUIDField(widget=forms.HiddenInput)
    duplicate_token = forms.CharField(widget=forms.HiddenInput, max_length=1024, required=False)
    duplicate_reason = forms.CharField(label="Warum ist dies ein eigener Zahlungseingang?", max_length=300, required=False)
    received_on = forms.DateField(label="Zahlungsdatum", input_formats=["%Y-%m-%d"],
                                  widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))
    method = forms.ChoiceField(label="Zahlungsart", choices=[("bank", "Überweisung"), ("cash", "Bar")])
    amount = euro_field("Tatsächlich vereinnahmter Betrag (€)")
    donation = euro_field("Davon ausdrücklich gespendet (€)", required=False)
    external_reference = forms.CharField(label="Belegreferenz", max_length=160, required=False)
    donor_name = forms.CharField(label="Name des Spenders (optional)", max_length=180, required=False)
    keep_credit = forms.BooleanField(label="Nicht automatisch verrechnen (Guthaben stehen lassen)", required=False)
    reason = forms.CharField(label="Bemerkung", max_length=300, required=False, widget=forms.Textarea(attrs={"rows": 2}))

    def __init__(self, member, rows, data=None):
        super().__init__(data, initial={"reference": uuid4(), "received_on": timezone.localdate()})
        self.member = member
        if member is None:
            del self.fields["donation"]
            del self.fields["keep_credit"]
        else:
            del self.fields["donor_name"]
        for row in rows:
            self.fields[f"allocation_{row.pk}"] = euro_field(
                f"{row.description} – Fälligkeit {row.due_on:%d.%m.%Y}", required=False,
            )
            self.fields[f"allocation_{row.pk}"].help_text = f"Noch offen: {Decimal(row.open_cents) / 100:.2f} €".replace(".", ",")

    def clean(self):
        cleaned = super().clean()
        if self.is_bound and posted_claim_ids(self.data) - {
            int(name.removeprefix("allocation_")) for name in self.fields if name.startswith("allocation_")
        }:
            raise ValidationError("Forderung gehört nicht zum gewählten Mitglied oder ist nicht vorhanden.")
        if cleaned.get("received_on") and cleaned["received_on"] > timezone.localdate():
            self.add_error("received_on", "Das Zahlungsdatum darf nicht in der Zukunft liegen.")
        return cleaned

    def booking(self):
        data = self.cleaned_data
        return manual.Booking(
            member=self.member, reference=str(data["reference"]), amount_cents=cents(data["amount"]),
            method=data["method"], donation_cents=cents(data["amount"] if self.member is None else data.get("donation")),
            details=ledger.ReceiptDetails(received_on=data["received_on"],
                                          external_reference=data["external_reference"],
                                          donor_name=data.get("donor_name", "")),
            reason=data["reason"] or "Manueller Zahlungseingang",
            keep_credit=data.get("keep_credit", False),
            duplicate_token=data["duplicate_token"], duplicate_reason=data["duplicate_reason"],
            allocations={int(name.removeprefix("allocation_")): cents(value) for name, value in data.items()
                         if name.startswith("allocation_") and value},
        )
