"""Own contribution account; never accepts a member identifier from the browser."""

from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from members import profile
from payments import balances
from payments.models import Receivable

from . import presentation
from .models import AnnualAssessment


def own_member(request):
    member = profile.authorized_member(request, request.user)
    if member is None:
        raise PermissionDenied
    return member


@never_cache
@require_safe
def index(request):
    member = own_member(request)
    rows = balances.receivable_rows(Receivable.objects.filter(member=member)).order_by("-due_on", "-pk")
    page = Paginator(rows, 25).get_page(request.GET.get("page"))
    for item in page:
        item.total_label = presentation.money(item.amount_cents + item.adjustment_total)
        item.open_label = presentation.money(item.open_cents)
    totals = {key: presentation.money(value) for key, value in balances.member_totals(member).items()}
    years = AnnualAssessment.objects.filter(member=member).order_by("-campaign_id").values_list("campaign_id", flat=True)
    return render(request, "fees/own_account.html", {"page": page, "totals": totals, "years": years[:100]})


@never_cache
@require_safe
def detail(request, year):
    member = own_member(request)
    assessment = get_object_or_404(AnnualAssessment.objects.select_related("schedule", "colony_revision"),
                                   member=member, campaign_id=year)
    latest = assessment.corrections.select_related("receivable", "colony_revision").order_by("-pk").first()
    current = latest or assessment
    history = Paginator(assessment.corrections.order_by("-pk"), 25).get_page(request.GET.get("page"))
    for entry in history:
        entry.delta_label = presentation.money(entry.delta_cents)
        entry.total_label = presentation.money(entry.amount_cents)
    return render(request, "fees/own_assessment.html", {
        "assessment": assessment, "current": current, "history": history,
        "lines": [presentation.assessment_line(line) for line in current.lines],
        "total": presentation.money(current.amount_cents),
        "open": presentation.money(balances.outstanding(current.receivable) if current.receivable_id else 0),
        "original": presentation.money(assessment.amount_cents),
    })
