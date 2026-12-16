from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from payments import access

from . import payment_policy
from .models import FeePaymentPolicy


class PolicyForm(forms.Form):
    expected = forms.IntegerField(min_value=0, widget=forms.HiddenInput)
    valid_from = forms.DateField(label="Gültig ab", widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))
    recipient = forms.CharField(label="Kontoinhaber / Empfänger", max_length=180, required=False)
    iban = forms.CharField(label="IBAN", max_length=42, required=False)
    before_days = forms.IntegerField(label="Erinnerung vor Fälligkeit (Tage)", min_value=1, max_value=30, required=False,
                                     help_text="Leer = deaktiviert.")
    after_days = forms.IntegerField(label="Erinnerung nach Fälligkeit (Tage)", min_value=1, max_value=90, required=False,
                                    help_text="Leer = deaktiviert. Keine Mahngebühr.")
    reason = forms.CharField(label="Begründung", max_length=300)
    confirm = forms.BooleanField(label="Ich habe Bankdaten und Erinnerungsregeln geprüft")


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "HEAD", "POST"])
def index(request):
    access.require(request, manage=True)
    previous = payment_policy.latest()
    initial = {key: getattr(previous, key) for key in payment_policy.FIELDS} if previous else {}
    initial["valid_from"] = max(timezone.localdate(), initial.get("valid_from") or timezone.localdate())
    initial["expected"] = previous.pk if previous else 0
    form = PolicyForm(request.POST if request.method == "POST" else None, initial=initial)
    if request.method == "POST" and form.is_valid():
        values = form.cleaned_data.copy()
        values.pop("confirm")
        try:
            payment_policy.record(request, **values)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Neue Zahlungseinstellungen gespeichert.")
            return redirect("payments:fee_policy")
    page = Paginator(FeePaymentPolicy.objects.select_related("actor").order_by("-pk"), 25).get_page(
        request.GET.get("page"),
    )
    return render(request, "fees/payment_policy.html", {
        "form": form, "current": payment_policy.current(), "page": page,
    }, status=400 if request.method == "POST" else 200)
