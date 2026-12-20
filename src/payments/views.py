from decimal import Decimal
from urllib.parse import urlencode

from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import F, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.dateparse import parse_date
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods, require_safe

from fees import reminders
from members.models import Member

from . import access, balances, duplicates, forms
from .models import AllocationRelease, ManualBookingDecision, Payment, Receivable


def money(cents):
    return f"{Decimal(cents) / 100:.2f}".replace(".", ",") + " €"


PAYMENT_METHODS = (("bank", "Überweisung"), ("cash", "Bar"), ("capture", "Provider"))
PAYMENT_STATES = (("credit", "Freies Guthaben"), ("assigned", "Verrechnet"),
                  ("refunded", "Rückgebucht"), ("donation", "Spendenanteil"))


def payment_filters(request):
    filters = {name: request.GET.get(name, "")[:limit].strip()
               for name, limit in (("q", 120), ("method", 12), ("status", 12), ("from", 10), ("to", 10))}
    if filters["method"] not in dict(PAYMENT_METHODS):
        filters["method"] = ""
    if filters["status"] not in dict(PAYMENT_STATES):
        filters["status"] = ""
    return filters


@never_cache
@require_safe
def index(request):
    granted = access.require(request)
    filters = payment_filters(request)
    payments = Payment.objects.select_related("member", "actor")
    for term in filters["q"].split():
        payments = payments.filter(
            Q(member__member_number__icontains=term) | Q(member__given_names__icontains=term)
            | Q(member__family_name__icontains=term) | Q(member__organization_name__icontains=term)
            | Q(donor_name__icontains=term) | Q(external_reference__icontains=term),
        )
    if filters["method"]:
        payments = payments.filter(method=filters["method"])
    error = ""
    try:
        first = parse_date(filters["from"]) if filters["from"] else None
        last = parse_date(filters["to"]) if filters["to"] else None
        if ((filters["from"] and first is None) or (filters["to"] and last is None)
                or (first and last and first > last)):
            raise ValueError
        if first:
            payments = payments.filter(received_on__gte=first)
        if last:
            payments = payments.filter(received_on__lte=last)
    except ValueError:
        error = "Bitte einen gültigen Zahlungszeitraum angeben."
        payments = payments.none()
    payments = balances.payment_rows(payments)
    if filters["status"] == "credit":
        payments = payments.filter(credit_cents__gt=0)
    elif filters["status"] == "assigned":
        payments = payments.filter(assignment_total__gt=F("release_total"))
    elif filters["status"] == "refunded":
        payments = payments.filter(refund_total__gt=0)
    elif filters["status"] == "donation":
        payments = payments.filter(donation_cents__gt=F("donation_refund_total"))
    totals = payments.aggregate(received=Sum("amount_cents", default=0), original_donation=Sum("donation_cents", default=0))
    page = Paginator(payments.order_by("-created_at", "-pk"), 25).get_page(request.GET.get("page"))
    for payment in page:
        payment.amount_label = money(payment.amount_cents)
        payment.donation_label = money(payment.donation_cents)
        payment.credit_label = money(payment.credit_cents)
        payment.assigned_label = money(payment.assignment_total - payment.release_total)
        payment.refund_label = money(payment.refund_total)
    from cashbook import access as cashbook_access

    return render(request, "payments/index.html", {
        "page": page, "can_manage": access.MANAGE in granted,
        "can_export": cashbook_access.can_export(request), "filters": filters,
        "reminder_count": reminders.render_count(request) if access.MANAGE in granted else 0,
        "methods": PAYMENT_METHODS, "states": PAYMENT_STATES, "error": error,
        "filter_query": urlencode({key: value for key, value in filters.items() if value}),
        "received_total": money(totals["received"]), "donation_total": money(totals["original_donation"]),
    })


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
