"""Explicit confirmation for existing unallocated manual receipts."""

import hashlib
import json
from uuid import uuid4

from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from accounts import role_admin
from members import member_admin
from members.models import Member

from . import access, credit
from .models import Allocation, Payment, Receivable
from .views import money

SALT = "payments.credit.confirm.v1"


def digest(entries):
    return hashlib.sha256(json.dumps(entries, separators=(",", ":")).encode()).hexdigest()


def preview(request):
    members = list(credit.candidates()[:credit.MAX_MEMBERS + 1])
    if len(members) > credit.MAX_MEMBERS:
        raise ValidationError("Mehr als 250 betroffene Mitglieder. Bitte Bestand einzeln prüfen.")
    plans = credit.plans([member.pk for member in members])
    payment_ids = {item[0] for entries in plans.values() for item in entries}
    receivable_ids = {item[1] for entries in plans.values() for item in entries}
    payments = Payment.objects.in_bulk(payment_ids)
    receivables = Receivable.objects.in_bulk(receivable_ids)
    rows = [{
        "member": member, "amount": money(sum(item[2] for item in plans[member.pk])),
        "positions": [{"payment": payments[payment_id], "receivable": receivables[receivable_id],
                       "amount": money(cents)} for payment_id, receivable_id, cents in plans[member.pk]],
    } for member in members if member.pk in plans]
    token = signing.dumps({
        "actor": str(request.user.pk), "operation": uuid4().hex,
        "plans": {str(key): digest(entries) for key, entries in plans.items()},
    }, salt=SALT, compress=True)
    return {"rows": rows, "token": token,
            "total": money(sum(item[2] for entries in plans.values() for item in entries))}


@transaction.atomic
def execute(request, token):
    role_admin.lock_control()
    actor = member_admin.actor_for(request, lock=True)
    access.require(request, manage=True)
    if actor is None:
        raise PermissionDenied
    try:
        data = signing.loads(token, salt=SALT, max_age=1800)
    except signing.BadSignature as error:
        raise ValidationError("Vorschau ungültig oder abgelaufen. Bitte erneut prüfen.") from error
    if data["actor"] != str(actor.pk):
        raise PermissionDenied
    operation = data["operation"]
    expected = data["plans"]
    keys = list(Member.objects.filter(pk__in=expected).order_by("pk").select_for_update().values_list("pk", flat=True))
    if Allocation.objects.filter(source=credit.SOURCE, reference__startswith=f"{operation}:").exists():
        return {"amount": money(0), "count": 0, "skipped": 0, "repeated": True}
    current = credit.plans(keys)
    accepted = {key: entries for key, entries in current.items() if digest(entries) == expected[str(key)]}
    amount = credit.apply_plans(actor, accepted, operation=operation)
    return {"amount": money(amount), "count": len(accepted),
            "skipped": len(expected) - len(accepted), "repeated": False}


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "HEAD", "POST"])
def index(request):
    access.require(request, manage=True)
    outcome = None
    error = ""
    context = {}
    try:
        if request.method == "POST":
            if request.POST.get("confirm") != "on":
                raise ValidationError("Bitte die Verrechnung bestätigen.")
            outcome = execute(request, request.POST.get("token", ""))
        context = preview(request)
    except ValidationError as exc:
        error = " ".join(exc.messages)
    return render(request, "payments/credit.html", {
        **context, "outcome": outcome, "error": error,
    }, status=400 if error else 200)
