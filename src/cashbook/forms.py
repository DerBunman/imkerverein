"""German-native forms with exact cent parsing for manual cash-book writes."""
import re
from decimal import Decimal
from uuid import uuid4

from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone

from payments.models import Payment, Refund

from .models import MAX_CENTS, CashAccount, CashEntry

EURO_PATTERN = re.compile(r"^(?:0|[1-9]\d*)(?:[.,]\d{1,2})?$")
MAX_EURO_TEXT_LENGTH = 20
MAX_ACCOUNTS = 100
DATE_FORMAT = "%Y-%m-%d"


def submission_field():
    return forms.UUIDField(widget=forms.HiddenInput)


def cents_input(cents):
    if cents is None:
        return ""
    return f"{Decimal(cents) / 100:.2f}"


def parse_cents(text, *, allow_zero=False):
    text = (text or "").strip()
    if not text:
        raise ValidationError("Bitte einen Betrag in Euro angeben.")
    if len(text) > MAX_EURO_TEXT_LENGTH:
        raise ValidationError("Betrag liegt außerhalb des zulässigen Bereichs.")
    if EURO_PATTERN.fullmatch(text) is None:
        raise ValidationError("Ungültiger Betrag (höchstens zwei Dezimalstellen).")
    normalized = text.replace(",", ".")
    whole, _, fraction = normalized.partition(".")
    try:
        cents = int(whole) * 100 + int((fraction + "00")[:2])
    except (ValueError, OverflowError):
        raise ValidationError("Ungültiger Betrag.") from None
    if cents > MAX_CENTS:
        raise ValidationError("Betrag liegt außerhalb des zulässigen Bereichs.")
    if cents == 0 and not allow_zero:
        raise ValidationError("Betrag muss positiv sein.")
    return cents


class EuroField(forms.CharField):
    widget = forms.TextInput(attrs={"inputmode": "decimal", "autocomplete": "off"})

    def __init__(self, *args, allow_zero=False, **kwargs):
        self.allow_zero = allow_zero
        super().__init__(*args, **kwargs)

    def to_python(self, value):
        if value in (None, ""):
            if not self.required:
                return None
            raise ValidationError("Bitte einen Betrag in Euro angeben.")
        if isinstance(value, int):
            return value
        return parse_cents(str(value), allow_zero=self.allow_zero)

    def validate(self, value):
        if value is None and self.required:
            raise ValidationError("Bitte einen Betrag in Euro angeben.")
        if value is not None and (type(value) is not int or value < 0 or value > MAX_CENTS):
            raise ValidationError("Ungültiger Betrag in Cent.")


def date_field(label, **kwargs):
    return forms.DateField(
        label=label, input_formats=[DATE_FORMAT],
        widget=forms.DateInput(format=DATE_FORMAT, attrs={"type": "date"}), **kwargs,
    )


class AccountForm(forms.Form):
    name = forms.CharField(label="Kontobezeichnung", max_length=120)
    kind = forms.ChoiceField(label="Kontoart", choices=CashAccount.Kind.choices)
    description = forms.CharField(
        label="Beschreibung (optional)", max_length=500, required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    opening_on = date_field("Eröffnungsdatum")
    opening = EuroField(label="Anfangsbestand (€)", allow_zero=True)
    opening_reference = forms.CharField(
        label="Belegnachweis (z. B. Kontoauszug/Protokoll)", max_length=160,
    )
    submission_id = submission_field()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["submission_id"].initial = uuid4()


class AccountEditForm(forms.Form):
    expected = forms.IntegerField(widget=forms.HiddenInput, min_value=0)
    name = forms.CharField(label="Kontobezeichnung", max_length=120)
    description = forms.CharField(
        label="Beschreibung (optional)", max_length=500, required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    is_active = forms.BooleanField(label="Konto aktiv", required=False)


class PaymentChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        day = obj.received_on
        date_label = day.strftime("%d.%m.%Y") if day else "Datum unbekannt"
        amount = f"{Decimal(obj.amount_cents) / 100:.2f}".replace(".", ",")
        return f"Zahlung #{obj.pk} · {amount} € · {date_label} · {obj.get_method_display()}"


class RefundChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        day = obj.occurred_on
        date_label = day.strftime("%d.%m.%Y") if day else "Datum unbekannt"
        amount = f"{Decimal(obj.amount_cents) / 100:.2f}".replace(".", ",")
        return f"Rückbuchung #{obj.pk} · {amount} € · {date_label} · {obj.get_kind_display()}"


class EntryForm(forms.Form):
    booking_date = date_field("Buchungsdatum")
    direction = forms.ChoiceField(label="Richtung", choices=CashEntry.Direction.choices, initial="in")
    category = forms.ChoiceField(
        label="Kategorie", choices=[
            ("income", "Sonstige Einnahme"),
            ("expense", "Sonstige Ausgabe"),
            ("ledger_payment", "Zugeordnete Mitgliedszahlung (Ledger)"),
            ("ledger_refund", "Zugeordnete Mitgliedsrückbuchung (Ledger)"),
        ],
    )
    amount = EuroField(label="Betrag (€)")
    reference = forms.CharField(label="Belegreferenz (optional)", max_length=160, required=False)
    purpose = forms.CharField(
        label="Verwendungszweck", max_length=300,
        widget=forms.TextInput(attrs={"maxlength": 300}),
    )
    counterparty = forms.CharField(label="Zahler / Empfänger (optional)", max_length=180, required=False)
    payment = PaymentChoiceField(label="Ledger-Zahlungseingang (nur für Zuordnung)", required=False, queryset=Payment.objects.none())
    refund = RefundChoiceField(label="Ledger-Rückbuchung (nur für Zuordnung)", required=False, queryset=Refund.objects.none())
    reason = forms.CharField(
        label="Bemerkung (optional)", max_length=300, required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    submission_id = submission_field()

    def __init__(self, *args, payments=None, refunds=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["payment"].queryset = payments if payments is not None else Payment.objects.none()
        self.fields["refund"].queryset = refunds if refunds is not None else Refund.objects.none()
        self.fields["booking_date"].initial = timezone.localdate()
        self.fields["submission_id"].initial = uuid4()

    def clean(self):
        data = super().clean()
        self._clean_ledger_choice(data)
        self._clean_direction(data)
        if data.get("booking_date") and data["booking_date"] > timezone.localdate():
            self.add_error("booking_date", "Das Buchungsdatum darf nicht in der Zukunft liegen.")
        return data

    def _clean_ledger_choice(self, data):
        category = data.get("category")
        payment, refund = data.get("payment"), data.get("refund")
        if category == "ledger_payment":
            if payment is None:
                self.add_error("payment", "Bitte einen Ledger-Zahlungseingang auswählen.")
            if refund is not None:
                self.add_error("refund", "Bei einer Zahlungszuordnung ist keine Rückbuchung zulässig.")
        elif category == "ledger_refund":
            if refund is None:
                self.add_error("refund", "Bitte eine Ledger-Rückbuchung auswählen.")
            if payment is not None:
                self.add_error("payment", "Bei einer Rückbuchungszuordnung ist keine Zahlung zulässig.")
        else:
            self._clean_manual_choice(payment, refund)

    def _clean_manual_choice(self, payment, refund):
        if payment is not None:
            self.add_error("payment", "Eine Zahlungszuordnung benötigt die passende Kategorie.")
        if refund is not None:
            self.add_error("refund", "Eine Rückbuchungszuordnung benötigt die passende Kategorie.")

    def _clean_direction(self, data):
        category, direction = data.get("category"), data.get("direction")
        expected = {"income": "in", "ledger_payment": "in", "expense": "out", "ledger_refund": "out"}
        if category in expected and direction != expected[category]:
            labels = {"income": "Einnahmen", "ledger_payment": "Ledger-Zahlungseingänge",
                      "expense": "Ausgaben", "ledger_refund": "Ledger-Rückbuchungen"}
            self.add_error("direction", f"{labels[category]} müssen als "
                                        f"{'Eingang' if expected[category] == 'in' else 'Ausgang'} gebucht werden.")


class CorrectionForm(forms.Form):
    booking_date = date_field("Korrigiertes Buchungsdatum")
    direction = forms.ChoiceField(label="Richtung", choices=CashEntry.Direction.choices)
    category = forms.ChoiceField(label="Kategorie", choices=[
        ("income", "Sonstige Einnahme"), ("expense", "Sonstige Ausgabe"),
    ])
    amount = EuroField(label="Korrigierter Betrag (€)")
    reference = forms.CharField(label="Belegreferenz (optional)", max_length=160, required=False)
    purpose = forms.CharField(
        label="Korrigierter Verwendungszweck", max_length=300,
        widget=forms.TextInput(attrs={"maxlength": 300}),
    )
    counterparty = forms.CharField(label="Zahler / Empfänger (optional)", max_length=180, required=False)
    reason = forms.CharField(
        label="Korrekturgrund", max_length=300,
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    submission_id = submission_field()

    def __init__(self, *args, entry=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["submission_id"].initial = uuid4()
        if entry is not None:
            self.fields["booking_date"].initial = entry.booking_date
            self.fields["direction"].initial = entry.direction
            self.fields["category"].initial = entry.category
            self.fields["amount"].initial = cents_input(entry.amount_cents)
            self.fields["reference"].initial = entry.reference
            self.fields["purpose"].initial = entry.purpose
            self.fields["counterparty"].initial = entry.counterparty

    def clean(self):
        data = super().clean()
        if data.get("category") == "income" and data.get("direction") != "in":
            self.add_error("direction", "Einnahmen müssen als Eingang gebucht werden.")
        if data.get("category") == "expense" and data.get("direction") != "out":
            self.add_error("direction", "Ausgaben müssen als Ausgang gebucht werden.")
        if data.get("booking_date") and data["booking_date"] > timezone.localdate():
            self.add_error("booking_date", "Das Buchungsdatum darf nicht in der Zukunft liegen.")
        return data


class TransferForm(forms.Form):
    from_account = forms.ModelChoiceField(label="Von Konto", queryset=CashAccount.objects.none())
    to_account = forms.ModelChoiceField(label="An Konto", queryset=CashAccount.objects.none())
    booking_date = date_field("Buchungsdatum")
    amount = EuroField(label="Betrag (€)")
    reference = forms.CharField(label="Belegreferenz (optional)", max_length=160, required=False)
    purpose = forms.CharField(
        label="Verwendungszweck", max_length=300,
        widget=forms.TextInput(attrs={"maxlength": 300}),
    )
    submission_id = submission_field()

    def __init__(self, *args, extra_account_ids=(), **kwargs):
        super().__init__(*args, **kwargs)
        active_ids = list(CashAccount.objects.filter(is_active=True).order_by("name", "pk")
                          .values_list("pk", flat=True)[:MAX_ACCOUNTS + 1])
        self.account_overflow = len(active_ids) > MAX_ACCOUNTS
        ids = set(active_ids[:MAX_ACCOUNTS])
        ids.update(extra_account_ids)
        accounts = CashAccount.objects.filter(pk__in=ids).order_by("name", "pk")
        if self.account_overflow:
            accounts = CashAccount.objects.none()
        self.fields["from_account"].queryset = accounts
        self.fields["to_account"].queryset = accounts
        self.fields["booking_date"].initial = timezone.localdate()
        self.fields["submission_id"].initial = uuid4()

    def clean(self):
        data = super().clean()
        if self.account_overflow:
            raise forms.ValidationError(
                f"Mehr als {MAX_ACCOUNTS} aktive Kassenkonten. Bitte Konten eingrenzen.",
            )
        source, target = data.get("from_account"), data.get("to_account")
        if source is not None and source == target:
            self.add_error("to_account", "Bitte zwei unterschiedliche Konten auswählen.")
        if data.get("booking_date") and data["booking_date"] > timezone.localdate():
            self.add_error("booking_date", "Das Buchungsdatum darf nicht in der Zukunft liegen.")
        return data


class ReverseForm(forms.Form):
    booking_date = date_field("Stornodatum")
    reason = forms.CharField(
        label="Storno-Grund", max_length=300,
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    submission_id = submission_field()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["booking_date"].initial = timezone.localdate()
        self.fields["submission_id"].initial = uuid4()

    def clean_booking_date(self):
        day = self.cleaned_data["booking_date"]
        if day > timezone.localdate():
            raise ValidationError("Das Buchungsdatum darf nicht in der Zukunft liegen.")
        return day


class ReconcileForm(forms.Form):
    as_of_date = date_field("Stichtag des Abgleichs")
    actual = EuroField(label="Tatsächlicher Bestand (€)", allow_zero=True)
    note = forms.CharField(
        label="Grund / Quelle des tatsächlichen Bestands", max_length=300,
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    submission_id = submission_field()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["as_of_date"].initial = timezone.localdate()
        self.fields["submission_id"].initial = uuid4()


class PeriodForm(forms.Form):
    year = forms.IntegerField(label="Jahr", min_value=1900, max_value=9999)
    reason = forms.CharField(
        label="Grund / Hinweis (bei Wiedereröffnung Pflicht)", max_length=300, required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    preview_token = forms.CharField(widget=forms.HiddenInput, required=False, max_length=1024)
    expected_balance_cents = forms.IntegerField(widget=forms.HiddenInput, required=False)
    expected_close_event = forms.IntegerField(widget=forms.HiddenInput, required=False)
    submission_id = submission_field()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["year"].initial = timezone.localdate().year
        self.fields["submission_id"].initial = uuid4()
