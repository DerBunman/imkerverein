from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods, require_safe

from members.models import Member

from . import access, balances, duplicates, forms
from .models import AllocationRelease, ManualBookingDecision, Payment, Receivable


def money(cents):
    return f"{Decimal(cents) / 100:.2f}".replace(".", ",") + " €"


@never_cache
@require_safe
def index(request):
    granted = access.require(request)
    payments = Payment.objects.select_related("member", "actor").order_by("-created_at", "-pk")
    page = Paginator(payments, 25).get_page(request.GET.get("page"))
    for payment in page:
        payment.amount_label = money(payment.amount_cents)
        payment.donation_label = money(payment.donation_cents)
    return render(request, "payments/index.html", {"page": page, "can_manage": access.MANAGE in granted})


@never_cache
@require_safe
def choose(request):
    access.require(request, manage=True)
    search = request.GET.get("q", "")[:120].strip()
    rows = Member.objects.order_by("family_name", "given_names", "pk")
    if search:
        rows = rows.filter(
            Q(member_number__icontains=search) | Q(given_names__icontains=search)
            | Q(family_name__icontains=search) | Q(organization_name__icontains=search),
        )
    page = Paginator(rows, 25).get_page(request.GET.get("page"))
    return render(request, "payments/choose.html", {"page": page, "search": search})


def booking_rows(member, data):
    if member is None:
        return []
    rows = balances.receivable_rows(Receivable.objects.filter(member=member)).order_by("due_on", "pk")
    if data is not None:
        return list(rows.filter(pk__in=forms.posted_claim_ids(data)))
    return list(rows.filter(open_cents__gt=0)[:forms.MAX_ALLOCATIONS])


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "HEAD", "POST"])
def create(request, member_id=None):
    access.require(request, manage=True)
    member = get_object_or_404(Member, pk=member_id) if member_id else None
    data = request.POST if request.method == "POST" else None
    try:
        form = forms.BookingForm(member, booking_rows(member, data), data)
    except ValidationError:
        return render(request, "payments/create.html", {
            "member": member, "error": "Ungültige Forderungszuordnung. Bitte neu laden.",
        }, status=400)
    review = None
    if request.method == "POST" and form.is_valid():
        try:
            payment = access.record(request, form.booking())
        except duplicates.ReviewRequired as error:
            review = error
            for candidate in review.candidates:
                candidate.amount_label = money(candidate.amount_cents)
            form.add_error(None, error)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            return redirect("payments:detail", payment_id=payment.pk)
    return render(request, "payments/create.html", {
        "member": member, "form": form, "duplicate_review": review,
    }, status=400 if request.method == "POST" else 200)


@never_cache
@require_safe
def detail(request, payment_id):
    granted = access.require(request)
    payment = get_object_or_404(balances.payment_rows(Payment.objects.select_related("member", "actor")), pk=payment_id)
    rows = payment.allocations.select_related("receivable", "actor").annotate(
        released_total=balances.sum_for_key(AllocationRelease, "allocation_id"),
    ).order_by("-pk")
    allocations = Paginator(rows, 25)
    refunds = Paginator(payment.refunds.select_related("actor").order_by("-pk"), 25)
    allocation_page = allocations.get_page(request.GET.get("allocation_page"))
    refund_page = refunds.get_page(request.GET.get("refund_page"))
    for item in allocation_page:
        item.amount_label = money(item.amount_cents)
        item.released_label = money(item.released_total)
        item.effective_label = money(item.amount_cents - item.released_total)
        item.automatic = item.source == "auto-credit"
        item.manual = item.source == f"manual:{payment.pk}"
    for item in refund_page:
        item.amount_label = money(item.amount_cents)
        item.donation_label = money(item.donation_cents)
    return render(request, "payments/detail.html", {
        "payment": payment, "amount": money(payment.amount_cents),
        "manual_decision": ManualBookingDecision.objects.filter(payment=payment).first(),
        "member_corrections": payment.member_corrections.select_related(
            "previous_member", "target_member", "actor",
        ).order_by("-pk")[:25],
        "can_correct_member": access.MANAGE in granted and payment.member_id is not None
        and payment.method in {"bank", "cash"} and not payment.donation_cents and not payment.refund_total,
        "can_refund": access.MANAGE in granted and payment.method in {"bank", "cash"}
        and payment.amount_cents > payment.refund_total,
        "can_edit_allocations": access.MANAGE in granted and payment.member_id is not None
        and payment.method in {"bank", "cash"},
        "credit": money(payment.credit_cents),
        "assigned": money(payment.assignment_total - payment.release_total),
        "refunded": money(payment.refund_total),
        "donation": money(payment.donation_cents - payment.donation_refund_total),
        "original_donation": money(payment.donation_cents), "allocation_page": allocation_page,
        "refund_page": refund_page,
        "allocation_query": f"refund_page={refund_page.number}",
        "refund_query": f"allocation_page={allocation_page.number}",
    })
