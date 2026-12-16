"""Read-only authenticated POST previews. Never call a booking or mutation service."""

from collections import defaultdict

from django.core.exceptions import ValidationError
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_POST

from members.models import Member

from . import (
    access,
    allocation_edit,
    allocation_views,
    balances,
    credit,
    forms,
    ledger,
    manual,
    refund_views,
)
from .models import Payment, Receivable
from .views import booking_rows, money

MAX_DISPLAY_POSITIONS = 25


def response(metrics, *, positions=(), note=""):
    return JsonResponse({
        "metrics": [{"label": label, "amount": money(amount)} for label, amount in metrics],
        "positions": [{"label": label, "amount": money(amount)} for label, amount in positions],
        "note": note,
    })


def invalid(error):
    return JsonResponse({"error": " ".join(error.messages)}, status=400)


def require_valid(form):
    if not form.is_valid():
        raise ValidationError([str(error) for errors in form.errors.values() for error in errors])


def position_labels(amounts):
    keys = list(amounts)[:MAX_DISPLAY_POSITIONS]
    claims = Receivable.objects.in_bulk(keys)
    return [(claims[key].description, amounts[key]) for key in keys if key in claims]


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_POST
def booking(request, member_id=None):
    access.require(request, manage=True)
    member = get_object_or_404(Member, pk=member_id) if member_id else None
    try:
        rows = booking_rows(member, request.POST)
        form = forms.BookingForm(member, rows, request.POST)
        require_valid(form)
        entry = form.booking()
        ledger.validate_manual_amount(member, entry.amount_cents, entry.donation_cents)
        plan = manual.allocation_plan(entry)
        available = entry.amount_cents - entry.donation_cents
        assigned = sum(plan.values())
        previous = 0
        positions = defaultdict(int, plan)
        if plan:
            open_by_id = {row.pk: row.open_cents for row in rows}
            if assigned > available:
                raise ValidationError("Zuordnungen übersteigen den verfügbaren Zahlungsanteil.")
            for key, cents in plan.items():
                ledger.validate_allocation_capacity(cents, available, open_by_id[key])
        elif member and not entry.keep_credit and available:
            for payment_id, claim_id, cents in credit.preview_new_payment(member, entry.details.received_on, available):
                positions[claim_id] += cents
                if payment_id == 0:
                    assigned += cents
                else:
                    previous += cents
        note = "Unverbindliche Momentaufnahme. Doppelbelegprüfung und aktuelle Salden werden beim Speichern geprüft."
        if len(positions) > MAX_DISPLAY_POSITIONS:
            note += f" Die ersten {MAX_DISPLAY_POSITIONS} von {len(positions)} Forderungen werden angezeigt."
        return response([
            ("Vereinnahmt", entry.amount_cents), ("Spende", entry.donation_cents),
            ("Verrechnung dieses Eingangs", assigned), ("Rest aus diesem Eingang", available - assigned),
            ("Zusätzlich aus bisherigem Guthaben", previous),
        ], positions=position_labels(positions), note=note)
    except ValidationError as error:
        return invalid(error)


def payment_for(payment_id):
    return get_object_or_404(balances.payment_rows(Payment.objects.select_related("member")), pk=payment_id)


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_POST
def allocation(request, payment_id, action):
    access.require(request, manage=True)
    if action not in allocation_edit.ACTIONS:
        raise Http404
    payment = payment_for(payment_id)
    try:
        allocation_edit.require_manual(payment)
        form = allocation_views.EditForm(payment, action, "", request.POST)
        # Consent and evidence are required for writes, not for this read-only preview.
        form.fields["confirm"].required = False
        form.fields["reason"].required = False
        require_valid(form)
        data = form.operation()
        allocation_edit.reference_for(request.user, payment, action, data["token"])
        amount = ledger.amount(data["amount_cents"])
        source, target = allocation_edit.resolve_targets(payment, action, data)
        free = payment.credit_cents
        positions = []
        if source:
            ledger.validate_release_capacity(amount, balances.releasable(source))
            free += amount
            positions.append((f"Danach offen: {source.receivable.description}",
                              balances.outstanding(source.receivable) + amount))
        if target:
            outstanding = balances.outstanding(target)
            ledger.validate_allocation_capacity(amount, free, outstanding)
            free -= amount
            positions.append((f"Danach offen: {target.description}", outstanding - amount))
        return response([
            ("Bisheriges Guthaben", payment.credit_cents), ("Betrag der Änderung", amount),
            ("Guthaben danach", free),
        ], positions=positions, note="Unverbindlich; keine Buchung, keine Auszahlung. Aktuelle Salden werden erneut geprüft.")
    except ValidationError as error:
        return invalid(error)


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_POST
def refund(request, payment_id):
    access.require(request, manage=True)
    payment = payment_for(payment_id)
    try:
        if payment.method not in {"bank", "cash"}:
            raise ValidationError("Provider-Zahlungen sind hier nicht rückbuchbar.")
        form = refund_views.RefundForm(payment, "", request.POST)
        form.fields["confirm"].required = False
        form.fields["reason"].required = False
        form.fields["external_reference"].required = False
        require_valid(form)
        data = form.operation()
        allocation_edit.reference_for(request.user, payment, "refund", data["token"])
        amount = data["amount_cents"]
        donation = data["donation_cents"]
        ledger.refund_values(payment, amount, data["kind"], data["reason"] or "Vorschau", donation)
        if data["occurred_on"] > timezone.localdate() or (
            payment.received_on and data["occurred_on"] < payment.received_on
        ):
            raise ValidationError("Ungültiges tatsächliches Rückbuchungsdatum.")
        current_donation = payment.donation_cents - payment.donation_refund_total
        if donation > current_donation:
            raise ValidationError("Rücknahme übersteigt den verbleibenden Spendenanteil.")
        plan = ledger.release_plan(data["releases"])
        ledger.validate_release_plan(payment, plan, amount - donation)
        released = sum(plan.values())
        return response([
            ("Geldabfluss", amount), ("Forderungen wieder offen", released),
            ("Guthaben danach", payment.credit_cents + released - amount + donation),
            ("Spendenanteil danach", current_donation - donation),
            ("Verbleibender Zahlungseingang", payment.amount_cents - payment.refund_total - amount),
        ], note="Unverbindlich; kein Geldabfluss wird ausgelöst. Beleg und Salden werden beim Speichern geprüft.")
    except ValidationError as error:
        return invalid(error)
