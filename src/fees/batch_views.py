from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from members import reporting_clock
from members.models import ColonyReportingYear

from . import access, batch, change_requests, delivery_views, presentation


def selected_campaign(year):
    if year is not None:
        return get_object_or_404(ColonyReportingYear, pk=year)
    years = ColonyReportingYear.objects.order_by("-year")
    return years.filter(reference_date__lte=reporting_clock.today()).first() or years.first()


def context(campaign, rows, granted):
    counts = {status: sum(row.status == status for row in rows) for status in ("ready", "issued", "missing", "blocked")}
    counts["corrections"] = sum(row.correction_pending for row in rows)
    return {
        "can_generate": batch.GENERATE in granted, "can_adjust": batch.ADJUST in granted,
        "campaign": campaign, "years": ColonyReportingYear.objects.order_by("-year")[:100],
        "rows": [{"row": row, "amount": presentation.money(row.amount)} for row in rows],
        "counts": counts, "total": presentation.money(sum(row.amount for row in rows if row.status == "ready")),
    }


def preview(request, campaign, rows):
    keys = None if request.POST["action"] == "all" else batch.member_keys(request.POST.getlist("members"))
    ready = [row for row in rows if row.status == "ready" and (keys is None or row.member.pk in keys)]
    if not ready:
        raise ValidationError("Keine abrechnungsbereiten Mitglieder ausgewählt.")
    if keys is not None and keys != {row.member.pk for row in ready}:
        raise ValidationError("Auswahl enthält nicht abrechnungsbereite Mitglieder. Bitte erneut auswählen.")
    return {
        "token": batch.confirmation(request, campaign, ready), "count": len(ready),
        **presentation.assessment_review_summary(ready),
        "options": any(row.prepared.selection and row.prepared.selection.items for row in ready),
    }


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "HEAD", "POST"])
def index(request, year=None):
    members = batch.require_access(request)
    granted = access.global_permissions(request, codes=batch.CODES)
    if request.GET.get("zustellung") == "1":
        if batch.ADJUST not in granted:
            raise PermissionDenied
        return delivery_views.index(request, members)
    if request.GET.get("aenderungsantraege") == "1":
        if batch.ADJUST not in granted or request.method == "POST":
            raise PermissionDenied
        rows = change_requests.pending(members).select_related("assessment__member", "base_revision", "base_selection").order_by("created_at", "pk")
        page = Paginator(rows, 25).get_page(request.GET.get("page"))
        return render(request, "fees/change_requests.html", {"page": page})
    campaign = selected_campaign(year)
    if campaign is None:
        return render(request, "fees/batch.html", context(campaign, [], granted))
    error = ""
    outcome = None
    confirmation = None
    rows = []
    try:
        if request.method == "POST" and batch.GENERATE not in granted:
            raise PermissionDenied
        if request.method == "POST" and request.POST.get("action") == "issue":
            if request.POST.get("confirm") != "on":
                raise ValidationError("Bitte die verbindliche Erstellung bestätigen.")
            outcome = batch.execute(request, campaign, request.POST.get("token", ""),
                                    confirm_options=request.POST.get("confirm_options") == "on")
        rows = batch.plan(members, campaign)
        if request.method == "POST" and request.POST.get("action") in {"all", "selected"}:
            confirmation = preview(request, campaign, rows)
    except ValidationError as exc:
        error = " ".join(exc.messages)
    return render(request, "fees/batch.html", {
        **context(campaign, rows, granted), "confirmation": confirmation, "error": error, "outcome": outcome,
    }, status=400 if error else 200)
