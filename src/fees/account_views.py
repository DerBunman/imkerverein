"""Own contribution account; never accepts a member identifier from the browser."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from members import profile
from payments import access, balances
from payments.models import Receivable

from . import payment_policy, presentation, statement_pdf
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
        item.assigned_label = presentation.money(item.assignment_total - item.release_total)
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
    entries = list(history)
    current_revision = latest.pk if latest else 0
    revisions = [0, current_revision, *[entry.pk for entry in entries]]
    states = {revision: "archived" if document_id else "missing" if required else "legacy"
              for revision, required, document_id in assessment.notices.filter(
                  revision__in=revisions,
              ).values_list("revision", "document_required", "document__pk")}
    for entry in entries:
        entry.pdf_state = states.get(entry.pk, "legacy")
        entry.delta_label = presentation.money(entry.delta_cents)
        entry.total_label = presentation.money(entry.amount_cents)
    required = [presentation.assessment_line(line) for line in current.lines if line["required"]]
    optional = [presentation.assessment_line(line) for line in current.lines if not line["required"]]
    open_cents = balances.outstanding(current.receivable) if current.receivable_id else 0
    return render(request, "fees/own_assessment.html", {
        "assessment": assessment, "current": current, "history": history,
        "lines": [presentation.assessment_line(line) for line in current.lines],
        "required_lines": required, "optional_lines": optional,
        "required_total": presentation.money(sum(line["amount_cents"] for line in required)),
        "optional_total": presentation.money(sum(line["amount_cents"] for line in optional)),
        "total": presentation.money(current.amount_cents),
        "open": presentation.money(open_cents), "has_open": open_cents > 0,
        "payment_policy": payment_policy.current() if open_cents > 0 else None,
        "original": presentation.money(assessment.amount_cents),
        "base_pdf_state": states.get(0, "legacy"), "current_pdf_state": states.get(current_revision, "legacy"),
    })


def pending_count(request):
    member = profile.render_authorized_member(request)
    if member is None:
        return 0
    return balances.receivable_rows(Receivable.objects.filter(
        member=member, source__in=["annual-fee", "annual-correction"],
    )).filter(open_cents__gt=0).count()


def statement_response(assessment, revision=None):
    if revision is None:
        correction = assessment.corrections.select_related("receivable", "colony_revision").order_by("-pk").first()
    elif revision == "0":
        correction = None
    elif revision.isascii() and revision.isdecimal() and len(revision) <= 18:
        correction = get_object_or_404(
            assessment.corrections.select_related("receivable", "colony_revision"), pk=int(revision),
        )
    else:
        raise Http404
    try:
        content = statement_pdf.archived_content(assessment, correction)
        reconstructed = content is None
        if reconstructed:
            content = statement_pdf.document(assessment, correction, reconstructed=True)
    except ValidationError as error:
        return HttpResponse(" ".join(error.messages), status=400, content_type="text/plain")
    version = f"Korrektur-{correction.pk}" if correction else "Original"
    if reconstructed:
        version = f"Rekonstruktion-{version}"
    response = HttpResponse(content, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="Jahresabrechnung-{assessment.campaign_id}-{version}.pdf"'
    response["X-Content-Type-Options"] = "nosniff"
    return response


@never_cache
@require_safe
def pdf(request, year):
    member = own_member(request)
    return statement_response(get_object_or_404(
        AnnualAssessment.objects.select_related("member", "schedule", "receivable", "colony_revision"),
        member=member, campaign_id=year,
    ), request.GET.get("fassung"))


@never_cache
@require_safe
def admin_pdf(request, assessment_id):
    access.require(request)
    return statement_response(get_object_or_404(
        AnnualAssessment.objects.select_related("member", "schedule", "receivable", "colony_revision"),
        pk=assessment_id,
    ), request.GET.get("fassung"))
