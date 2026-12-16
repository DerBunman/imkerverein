from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import F, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from . import access, allocation_edit, balances
from .forms import cents, euro_field
from .models import AllocationRelease, Payment, Receivable
from .views import money

TITLES = {"allocate": "Guthaben zuordnen", "release": "Zuordnung zurücknehmen", "move": "Zuordnung umbuchen"}
MAX_CHOICES = 100


def selected_id(data, field):
    value = data.get(field, "") if data is not None else ""
    return int(value) if value.isascii() and value.isdecimal() and len(value) <= 18 else None


def bounded_choices(rows, label):
    values = list(rows[:MAX_CHOICES + 1])
    if len(values) > MAX_CHOICES:
        raise ValidationError("Mehr als 100 passende Buchungspositionen. Bitte Bestand fachlich prüfen.")
    return [(str(row.pk), label(row)) for row in values]


class EditForm(forms.Form):
    token = forms.CharField(widget=forms.HiddenInput, max_length=1024)
    amount = euro_field("Betrag (€)")
    reason = forms.CharField(label="Begründung / Nachweis", max_length=300)
    confirm = forms.BooleanField(label="Betrag und Zuordnung geprüft; verbindlich buchen")

    def __init__(self, payment, action, token, data=None):
        super().__init__(data, initial={"token": token})
        if action in {"release", "move"}:
            rows = payment.allocations.select_related("receivable").annotate(
                released_total=balances.sum_for_key(AllocationRelease, "allocation_id"),
            ).filter(Q(amount_cents__gt=F("released_total")) | Q(pk=selected_id(data, "allocation"))).order_by("pk")
            self.fields["allocation"] = forms.ChoiceField(label="Bisherige Zuordnung", choices=bounded_choices(
                rows, lambda row: f"{row.receivable.description} · wirksam {money(row.amount_cents - row.released_total)}",
            ))
        if action in {"allocate", "move"}:
            rows = balances.receivable_rows(Receivable.objects.filter(member_id=payment.member_id)).filter(
                Q(open_cents__gt=0) | Q(pk=selected_id(data, "target")),
            ).order_by("due_on", "pk")
            self.fields["target"] = forms.ChoiceField(label="Zielforderung", choices=bounded_choices(
                rows, lambda row: f"{row.description} · {row.due_on:%d.%m.%Y} · offen {money(row.open_cents)}",
            ))
        self.order_fields(["allocation", "target", "amount", "reason", "confirm", "token"])

    def operation(self):
        data = self.cleaned_data.copy()
        data["amount_cents"] = cents(data.pop("amount"))
        return data


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "HEAD", "POST"])
def edit(request, payment_id, action):
    access.require(request, manage=True)
    if action not in TITLES:
        raise Http404
    payment = get_object_or_404(balances.payment_rows(Payment.objects.select_related("member")), pk=payment_id)
    form = None
    error = ""
    try:
        allocation_edit.require_manual(payment)
        data = request.POST if request.method == "POST" else None
        form = EditForm(payment, action, allocation_edit.token_for(request.user, payment, action), data)
        if data is not None and form.is_valid():
            try:
                allocation_edit.execute(request, payment.pk, action, form.operation())
            except ValidationError as exc:
                form.add_error(None, exc)
            else:
                messages.success(request, "Zuordnungsänderung erfasst. Der ursprüngliche Zahlungseingang bleibt erhalten.")
                return redirect("payments:detail", payment_id=payment.pk)
    except ValidationError as exc:
        error = " ".join(exc.messages)
    return render(request, "payments/allocation_edit.html", {
        "payment": payment, "form": form, "error": error, "title": TITLES[action], "action": action,
        "credit": money(payment.credit_cents),
    }, status=400 if error or request.method == "POST" else 200)
