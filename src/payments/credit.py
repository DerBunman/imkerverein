"""Allocate existing manual receipts under the same member lock as the ledger."""

from collections import defaultdict, deque
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Exists, F, OuterRef

from members.models import Member

from . import balances, ledger
from .models import Allocation, Payment, Receivable

MAX_MEMBERS = 250
MAX_ROWS = 10000
SOURCE = "auto-credit"
REASON = "Automatische Guthabenverrechnung (älteste offene Forderung zuerst)"


def available_payments():
    # Provider captures may be purpose-bound; they are not free manual credit.
    return balances.payment_rows(Payment.objects.filter(method__in=["bank", "cash"])).filter(credit_cents__gt=0)


def open_receivables():
    return balances.receivable_rows(Receivable.objects.all()).filter(open_cents__gt=0)


def candidates():
    return Member.objects.filter(
        Exists(available_payments().filter(member_id=OuterRef("pk"))),
        Exists(open_receivables().filter(member_id=OuterRef("pk"))),
    ).order_by("pk")


def bounded(query):
    rows = list(query[:MAX_ROWS + 1])
    if len(rows) > MAX_ROWS:
        raise ValidationError("Zu viele offene Buchungspositionen. Bitte Finanzbestand einzeln prüfen.")
    return rows


def plans(member_ids):
    """Two bounded reads; no per-payment or per-claim queries."""
    return _plans(member_ids)


def preview_new_payment(member, received_on, cents):
    """Read-only projection with a virtual receipt, ordered like a new payment."""
    ledger.amount(cents)
    return _plans([member.pk], pending=(member.pk, received_on, cents)).get(member.pk, [])


def _plans(member_ids, *, pending=None):
    credits = defaultdict(deque)
    inserted = False
    for member_id, payment_id, cents, received_on in bounded(available_payments().filter(
        member_id__in=member_ids,
    ).order_by("member_id", F("received_on").asc(nulls_last=True), "created_at", "pk").values_list(
        "member_id", "pk", "credit_cents", "received_on",
    )):
        if pending and member_id == pending[0] and not inserted and (
            received_on is None or received_on > pending[1]
        ):
            credits[member_id].append((0, pending[2]))
            inserted = True
        credits[member_id].append((payment_id, cents))
    if pending and not inserted:
        credits[pending[0]].append((0, pending[2]))
    result = defaultdict(list)
    for member_id, receivable_id, outstanding in bounded(open_receivables().filter(
        member_id__in=credits.keys(),
    ).order_by("member_id", "due_on", "pk").values_list("member_id", "pk", "open_cents")):
        queue = credits[member_id]
        while outstanding and queue:
            payment_id, available = queue[0]
            cents = min(available, outstanding)
            ledger.amount(cents)
            result[member_id].append((payment_id, receivable_id, cents))
            outstanding -= cents
            if cents == available:
                queue.popleft()
            else:
                queue[0] = (payment_id, available - cents)
    return dict(result)


def apply_plans(actor, plan, *, operation=None):
    """Internal writer. Caller holds all affected member locks; never use client plans."""
    operation = operation or uuid4().hex
    rows = [
        Allocation(source=SOURCE, reference=f"{operation}:{payment_id}:{receivable_id}",
                   payment_id=payment_id, receivable_id=receivable_id, amount_cents=cents,
                   reason=REASON, actor=actor)
        for entries in plan.values() for payment_id, receivable_id, cents in entries
    ]
    Allocation.objects.bulk_create(rows, batch_size=500)
    return sum(row.amount_cents for row in rows)


@transaction.atomic
def settle(actor, member):
    ledger.lock_member(member.pk)
    return apply_plans(actor, plans([member.pk]))
