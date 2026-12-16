from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import F, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from . import access, allocation_edit, balances, refund_edit
from .forms import MAX_ALLOCATIONS, cents, euro_field
from .models import AllocationRelease, Payment
from .views import money


def release_ids(data):
    ids = set()
    for key in data or ():
        if not key.startswith("release_"):
            continue
        suffix = key.removeprefix("release_")
        if not suffix.isascii() or not suffix.isdecimal() or len(suffix) > 18 or int(suffix) < 1:
            raise ValidationError("Ungültige Zuordnungsreferenz.")
        ids.add(int(suffix))
        if len(ids) > MAX_ALLOCATIONS:
            raise ValidationError("Zu viele Zuordnungsrücknahmen.")
    return ids


class RefundForm(forms.Form):
    token = forms.CharField(widget=forms.HiddenInput, max_length=1024)
    kind = forms.ChoiceField(label="Vorgang", choices=[("refund", "Erstattung"), ("reversal", "Rückbuchung")])
    occurred_on = forms.DateField(label="Tatsächliches Datum des Geldabflusses", input_formats=["%Y-%m-%d"],
                                  widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))
    external_reference = forms.CharField(label="Eindeutige Belegreferenz für diesen Geldabfluss", max_length=160)
    amount = euro_field("Tatsächlich zurückgezahlter / rückgebuchter Betrag (€)")
    donation = euro_field("Davon ausdrücklich zurückgenommener Spendenanteil (€)", required=False)
    reason = forms.CharField(label="Begründung", max_length=300, widget=forms.Textarea(attrs={"rows": 2}))
    confirm = forms.BooleanField(label="Geldabfluss bereits erfolgt, Beleg und Zuordnungen geprüft")

    def __init__(self, payment, token, data=None):
        super().__init__(data, initial={"token": token, "occurred_on": timezone.localdate()})
        requested = release_ids(data)
        rows = list(payment.allocations.select_related("receivable").annotate(
            released_total=balances.sum_for_key(AllocationRelease, "allocation_id"),
        ).filter(Q(amount_cents__gt=F("released_total")) | Q(pk__in=requested)).order_by(
            "receivable__due_on", "pk",
        )[:MAX_ALLOCATIONS + 1])
        if len(rows) > MAX_ALLOCATIONS:
            raise ValidationError("Zu viele wirksame Zuordnungen. Bitte Bestand einzeln prüfen.")
        if requested - {row.pk for row in rows}:
            raise ValidationError("Eine Zuordnung gehört nicht zu diesem Zahlungseingang.")
        for row in rows:
            self.fields[f"release_{row.pk}"] = euro_field(
                f"{row.receivable.description} · Zuordnung {row.pk} zurücknehmen (€)", required=False,
            )
            self.fields[f"release_{row.pk}"].help_text = (
                f"Wirksam: {money(row.amount_cents - row.released_total)} · Fällig {row.receivable.due_on:%d.%m.%Y}"
            )
        self.order_fields(["kind", "occurred_on", "external_reference", "amount", "donation", "reason",
                           *[f"release_{row.pk}" for row in rows], "confirm", "token"])

    def operation(self):
        data = self.cleaned_data.copy()
        data["amount_cents"] = cents(data.pop("amount"))
        data["donation_cents"] = cents(data.pop("donation"))
        data["releases"] = {int(key.removeprefix("release_")): cents(value) for key, value in data.items()
                            if key.startswith("release_") and value}
        return data


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "HEAD", "POST"])
def create(request, payment_id):
    access.require(request, manage=True)
    payment = get_object_or_404(balances.payment_rows(Payment.objects.select_related("member")), pk=payment_id)
    form = None
    error = ""
    try:
        if payment.method not in {"bank", "cash"}:
            raise ValidationError("Provider-Zahlungen sind hier nicht rückbuchbar.")
        data = request.POST if request.method == "POST" else None
        form = RefundForm(payment, allocation_edit.token_for(request.user, payment, "refund"), data)
        if data is not None and form.is_valid():
            try:
                refund_edit.execute(request, payment.pk, form.operation())
            except ValidationError as exc:
                form.add_error(None, exc)
            else:
                messages.success(request, "Rückbuchung dokumentiert. Es wurde keine Auszahlung ausgelöst.")
                return redirect("payments:detail", payment_id=payment.pk)
    except ValidationError as exc:
        error = " ".join(exc.messages)
    return render(request, "payments/refund.html", {
        "payment": payment, "form": form, "error": error, "credit": money(payment.credit_cents),
        "donation": money(payment.donation_cents - payment.donation_refund_total),
        "remaining": money(payment.amount_cents - payment.refund_total),
    }, status=400 if error or request.method == "POST" else 200)
