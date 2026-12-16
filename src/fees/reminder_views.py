from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from notifications.models import OutboxMessage
from payments import access, balances
from payments.models import Receivable

from . import notices, payment_policy, presentation, reminders
from .models import FeeReminderEvent


class FollowupForm(forms.Form):
    expected = forms.IntegerField(min_value=0, widget=forms.HiddenInput)
    reason = forms.CharField(label="Tatsächlich erfolgte Nachhaltung / Ergebnis", max_length=300)
    confirm = forms.BooleanField(label="Ich habe diese Forderung geprüft und die Nachhaltung durchgeführt")


def attach_states(events):
    jobs = OutboxMessage.objects.only("pk", "state", "updated_at").in_bulk(
        [event.mail_event for event in events if event.mail_event],
    )
    for event in events:
        job = jobs.get(event.mail_event)
        state = job.state if job else event.mail_state
        event.delivery_label = notices.STATE_LABELS.get(state, "Nicht eingeplant / unbekannt")
        event.delivery_at = job.updated_at if job else event.mail_state_at


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "HEAD", "POST"])
def index(request):
    access.require(request, manage=True)
    today = timezone.localdate()
    config = payment_policy.current(today)
    phase = request.GET.get("phase")
    if phase is None:
        phase = "after" if reminders.actionable(config, "after", today).exists() else "before"
    if phase not in reminders.PHASES:
        raise Http404
    base = reverse("payments:fee_reminders") + f"?phase={phase}"
    target = request.GET.get("forderung")
    if target is not None:
        if not target.isascii() or not target.isdecimal() or len(target) > 18:
            raise Http404
        receipt = get_object_or_404(balances.receivable_rows(Receivable.objects.filter(
            source__in=reminders.SOURCES, member__isnull=False,
        )).select_related("member"), pk=int(target))
        event = FeeReminderEvent.objects.select_related("manual_by").filter(receivable=receipt, phase=phase).first()
        if event:
            attach_states([event])
        allowed = reminders.actionable(config, phase, today).filter(pk=receipt.pk).exists()
        form = FollowupForm(request.POST if request.method == "POST" else None,
                            initial={"expected": event.pk if event else 0})
        if request.method == "POST" and form.is_valid():
            data = form.cleaned_data.copy()
            data.pop("confirm")
            try:
                reminders.record_manual(request, receipt.pk, phase, **data)
            except ValidationError as error:
                form.add_error(None, error)
            else:
                messages.success(request, "Manuelle Nachhaltung dokumentiert.")
                return redirect(base + f"&forderung={receipt.pk}")
        return render(request, "fees/reminders.html", {
            "receipt": receipt, "event": event, "open_label": presentation.money(receipt.open_cents),
            "form": form, "allowed": allowed, "base": base, "phase": phase,
        }, status=400 if request.method == "POST" else 200)
    if request.method == "POST":
        raise Http404
    history = request.GET.get("verlauf") == "1"
    if history:
        page = Paginator(FeeReminderEvent.objects.filter(phase=phase).select_related(
            "receivable__member", "manual_by",
        ).order_by("-pk"), 25).get_page(request.GET.get("page"))
        rows = list(page)
        attach_states(rows)
    else:
        page = Paginator(reminders.actionable(config, phase, today).select_related("member").order_by(
            "due_on", "pk",
        ), 25).get_page(request.GET.get("page"))
        rows = list(page)
        for receipt in rows:
            receipt.open_label = presentation.money(receipt.open_cents)
    return render(request, "fees/reminders.html", {
        "page": page, "rows": rows, "phase": phase, "base": base, "history": history,
        "enabled": reminders.offset(config, phase) is not None,
        "filter_query": f"phase={phase}" + ("&verlauf=1" if history else ""),
    })
