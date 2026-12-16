from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from . import account_views, mail_retry, manual_delivery, notices, statement_pdf
from .models import ManualNoticeDelivery


class DeliveryForm(forms.Form):
    method = forms.ChoiceField(label="Tatsächlicher Zustellweg",
                               choices=ManualNoticeDelivery._meta.get_field("method").choices)
    occurred_on = forms.DateField(label="Datum des Versands / der Übergabe", input_formats=["%Y-%m-%d"],
                                  widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))
    reason = forms.CharField(label="Nachweis / Begründung", max_length=300)
    confirm = forms.BooleanField(label="Genau diese Fassung wurde tatsächlich versandt oder übergeben")


class RetryForm(forms.Form):
    event = forms.UUIDField(widget=forms.HiddenInput)
    reason = forms.CharField(label="Begründung der Wiederholung", max_length=300)
    confirm = forms.BooleanField(label="Fehler geprüft; einmalige Wiederholung veranlassen")


def index(request, members):
    kind = request.GET.get("art", "assessment")
    if kind not in manual_delivery.KINDS:
        raise Http404
    target = request.GET.get("beleg")
    base = reverse("member_admin:colony_batch") + f"?zustellung=1&art={kind}"
    if target is not None:
        if not target.isascii() or not target.isdecimal() or len(target) > 18:
            raise Http404
        item = get_object_or_404(manual_delivery.rows_for(kind).filter(
            assessment__member__in=members,
        ).select_related("assessment__member", "manual_delivery__actor"), pk=int(target))
        if kind == "assessment" and request.GET.get("pdf") == "1":
            if request.method not in {"GET", "HEAD"}:
                raise Http404
            return account_views.statement_response(item.assessment, str(item.revision))
        item.label = manual_delivery.label(item)
        if kind == "assessment":
            item.archived_pdf = item.revision in statement_pdf.archived_revisions(item.assessment, [item.revision])
        notices.attach_delivery([item], explain_unplanned=True)
        retry_post = request.method == "POST" and request.POST.get("action") == "retry"
        form = DeliveryForm(request.POST if request.method == "POST" and not retry_post else None,
                            initial={"occurred_on": timezone.localdate()})
        retry_state = mail_retry.projection(item, kind)
        retry_form = RetryForm(request.POST if retry_post else None,
                               initial={"event": retry_state["retry_event"]}, auto_id="retry_%s")
        if retry_post and retry_form.is_valid():
            data = retry_form.cleaned_data.copy()
            data.pop("confirm")
            try:
                mail_retry.retry(request, kind, item.pk, **data)
            except ValidationError as error:
                retry_form.add_error(None, error)
            else:
                messages.success(request, "Einmalige Mailwiederholung vorgemerkt.")
                return redirect(base + f"&beleg={item.pk}")
        if request.method == "POST" and not retry_post and form.is_valid():
            data = form.cleaned_data.copy()
            data.pop("confirm")
            try:
                manual_delivery.record(request, kind, item.pk, **data)
            except ValidationError as error:
                form.add_error(None, error)
            else:
                messages.success(request, "Externer Versand / Übergabe dokumentiert.")
                return redirect(base)
        return render(request, "fees/manual_delivery.html", {
            "item": item, "form": form, "base": base, "kind": kind,
            "retry_form": retry_form, **retry_state,
        }, status=400 if request.method == "POST" else 200)
    if request.method == "POST":
        raise Http404
    page = Paginator(manual_delivery.outstanding(members, kind).select_related(
        "assessment__member",
    ).order_by("created_at", "pk"), 25).get_page(request.GET.get("page"))
    items = list(page)
    for item in items:
        item.label = manual_delivery.label(item)
    notices.attach_delivery(items, explain_unplanned=True)
    return render(request, "fees/manual_delivery.html", {
        "page": page, "kind": kind, "base": base, "items": items,
        "filter_query": f"zustellung=1&art={kind}",
    })
