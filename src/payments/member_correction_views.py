from uuid import uuid4

from django import forms
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods, require_safe

from members.models import Member

from . import access, member_correction
from .models import Payment
from .views import money


class CorrectionForm(forms.Form):
    token = forms.CharField(widget=forms.HiddenInput, max_length=16000)
    reason = forms.CharField(label="Begründung / Belegnachweis", max_length=300)
    confirm = forms.BooleanField(label="Mitglied und Folgen geprüft; Kontozuordnung verbindlich korrigieren")


@never_cache
@require_safe
def choose(request, payment_id):
    access.require(request, manage=True)
    payment = get_object_or_404(Payment.objects.select_related("member"), pk=payment_id)
    search = request.GET.get("q", "")[:120].strip()
    rows = Member.objects.exclude(pk=payment.member_id).order_by("family_name", "given_names", "pk")
    if search:
        rows = rows.filter(Q(member_number__icontains=search) | Q(given_names__icontains=search)
                           | Q(family_name__icontains=search) | Q(organization_name__icontains=search))
    return render(request, "payments/member_correction.html", {
        "payment": payment, "page": Paginator(rows, 25).get_page(request.GET.get("page")), "search": search,
    })


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "HEAD", "POST"])
def confirm(request, payment_id, member_id):
    access.require(request, manage=True)
    payment = get_object_or_404(Payment.objects.select_related("member"), pk=payment_id)
    target = get_object_or_404(Member, pk=member_id)
    form = None
    error = ""
    releases = []
    try:
        if request.method == "POST":
            form = CorrectionForm(request.POST)
            if form.is_valid():
                member_correction.execute(request, payment.pk, target.pk, form.cleaned_data["token"],
                                          form.cleaned_data["reason"])
                return redirect("payments:detail", payment_id=payment.pk)
        else:
            if payment.member_id == target.pk:
                raise ValidationError("Bitte ein anderes Mitglied auswählen.")
            releases = member_correction.plan(payment)
            form = CorrectionForm(initial={"token": member_correction.token_for(
                request.user, payment, target, releases, uuid4().hex,
            )})
    except ValidationError as exc:
        error = " ".join(exc.messages)
    return render(request, "payments/member_correction.html", {
        "payment": payment, "target": target, "form": form, "error": error,
        "amount": money(payment.amount_cents), "released": money(sum(row[1] for row in releases)),
    }, status=400 if error or request.method == "POST" else 200)
