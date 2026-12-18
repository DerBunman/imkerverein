from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from . import account_views, mail_reissue, mail_retry, manual_delivery, notices, statement_pdf
from .models import AnnualAssessment, ManualNoticeDelivery


class DeliveryForm(forms.Form):
    expected = forms.IntegerField(required=False, min_value=0, widget=forms.HiddenInput)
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


class RevocationForm(forms.Form):
    evidence = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    reason = forms.CharField(label="Grund für die Korrektur", max_length=300)
    confirm = forms.BooleanField(label="Dieser Nachweis wurde fälschlich erfasst")


class ReissueForm(forms.Form):
    token = forms.CharField(max_length=4000, widget=forms.HiddenInput)
    reason = forms.CharField(label="Ergebnis der Versandklärung", max_length=300)
    confirm = forms.BooleanField(
        label="Ich habe den bisherigen Versand geprüft und veranlasse bewusst eine neue Benachrichtigung"
    )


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
        ).select_related("assessment__member"), pk=int(target))
        if kind == "assessment" and request.GET.get("pdf") == "1":
            if request.method not in {"GET", "HEAD"}:
                raise Http404
            return account_views.statement_response(
                AnnualAssessment.objects.filter(pk=item.assessment_id, member__in=members), str(item.revision),
            )
        item.label = manual_delivery.label(item)
        if kind == "assessment":
            item.archived_pdf = item.revision in statement_pdf.archived_revisions(item.assessment, [item.revision])
        notices.attach_delivery([item], explain_unplanned=True)
        action = request.POST.get("action", "record") if request.method == "POST" else ""
        if action and action not in {"record", "retry", "revoke", "reissue"}:
            raise Http404
        active = manual_delivery.active(item).select_related("actor").first()
        historical = item.manual_deliveries.order_by("-pk").select_related("actor", "revoked_by")
        evidence_page = Paginator(historical, 10).get_page(request.GET.get("nachweise"))
        latest = historical.first()
        retry_state = mail_retry.projection(item, kind)
        reissue_state = mail_reissue.projection(item, kind, request.user)
        form = DeliveryForm(request.POST if action == "record" else None,
                            initial={"occurred_on": timezone.localdate(), "expected": latest.pk if latest else 0})
        retry_form = RetryForm(request.POST if action == "retry" else None,
                               initial={"event": retry_state["retry_event"]}, auto_id="retry_%s")
        revoke_form = RevocationForm(request.POST if action == "revoke" else None,
                                     initial={"evidence": active.pk if active else None}, auto_id="revoke_%s")
        reissue_form = ReissueForm(request.POST if action == "reissue" else None,
                                   initial={"token": reissue_state["reissue_token"]}, auto_id="reissue_%s")
        actions = {
            "record": (form, manual_delivery.record, "Externer Versand / Übergabe dokumentiert."),
            "retry": (retry_form, mail_retry.retry, "Einmalige Mailwiederholung vorgemerkt."),
            "revoke": (revoke_form, manual_delivery.revoke, "Fehlerhafter Nachweis korrigiert."),
            "reissue": (reissue_form, mail_reissue.reissue, "Neue Benachrichtigung vorgemerkt."),
        }
        if action:
            selected, service, message = actions[action]
            if selected.is_valid():
                data = selected.cleaned_data.copy()
                data.pop("confirm")
                if action == "record":
                    data["expected"] = data["expected"] or 0
                try:
                    service(request, kind, item.pk, **data)
                except ValidationError as error:
                    selected.add_error(None, error)
                else:
                    messages.success(request, message)
                    return redirect(base if action == "record" else base + f"&beleg={item.pk}")
        return render(request, "fees/manual_delivery.html", {
            "item": item, "form": form, "base": base, "kind": kind,
            "retry_form": retry_form, **retry_state, "active_evidence": active, "evidence_page": evidence_page,
            "revoke_form": revoke_form, "reissue_form": reissue_form, **reissue_state,
            "evidence_query": f"zustellung=1&art={kind}&beleg={item.pk}",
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
