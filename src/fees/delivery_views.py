from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from . import account_views, manual_delivery, notices, statement_pdf
from .models import ManualNoticeDelivery


class DeliveryForm(forms.Form):
    method = forms.ChoiceField(label="Tatsächlicher Zustellweg",
                               choices=ManualNoticeDelivery._meta.get_field("method").choices)
    occurred_on = forms.DateField(label="Datum des Versands / der Übergabe", input_formats=["%Y-%m-%d"],
                                  widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))
    reason = forms.CharField(label="Nachweis / Begründung", max_length=300)
    confirm = forms.BooleanField(label="Genau diese Fassung wurde tatsächlich versandt oder übergeben")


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
        notices.attach_delivery([item])
        form = DeliveryForm(request.POST if request.method == "POST" else None,
                            initial={"occurred_on": timezone.localdate()})
        if request.method == "POST" and form.is_valid():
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
        }, status=400 if request.method == "POST" else 200)
    if request.method == "POST":
        raise Http404
    page = Paginator(manual_delivery.outstanding(members, kind).select_related(
        "assessment__member",
    ).order_by("created_at", "pk"), 25).get_page(request.GET.get("page"))
    items = list(page)
    for item in items:
        item.label = manual_delivery.label(item)
    notices.attach_delivery(items)
    return render(request, "fees/manual_delivery.html", {
        "page": page, "kind": kind, "base": base, "items": items,
        "filter_query": f"zustellung=1&art={kind}",
    })
