"""Explicit allocation changes for existing manual receipts, with append-only history."""

from uuid import uuid4

from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from accounts import role_admin
from members import member_admin

from . import access, ledger
from .models import Allocation, Payment, Receivable

SALT = "payments.allocation.edit.v2"
ACTIONS = ("allocate", "release", "move")


def owner_version(payment):
    return [str(payment.member_id), payment.member_corrections.order_by("-pk").values_list("pk", flat=True).first()]


def token_for(actor, payment, action):
    return signing.dumps({
        "actor": str(actor.pk), "payment": payment.pk, "action": action, "operation": uuid4().hex,
        "owner": owner_version(payment),
    }, salt=SALT)


def reference_for(actor, payment, action, token):
    try:
        data = signing.loads(token, salt=SALT, max_age=1800)
    except signing.BadSignature as error:
        raise ValidationError("Buchungsformular ungültig oder abgelaufen. Bitte neu öffnen.") from error
    if (data["actor"], data["payment"], data["action"]) != (str(actor.pk), payment.pk, action):
        raise PermissionDenied
    if data["owner"] != owner_version(payment):
        raise ValidationError("Mitgliedszuordnung inzwischen geändert. Bitte Formular neu öffnen.")
    return data["operation"]


def require_manual(payment):
    if payment.member_id is None or payment.method not in {"bank", "cash"}:
        raise ValidationError("Nur manuelle Zahlungen eines Mitglieds können hier zugeordnet werden.")


def resolve_targets(payment, action, data):
    allocation = None
    target = None
    if action in {"release", "move"}:
        allocation = Allocation.objects.filter(payment=payment, pk=data["allocation"]).select_related("payment", "receivable").first()
        if allocation is None:
            raise ValidationError("Zuordnung gehört nicht zu diesem Zahlungseingang.")
    if action in {"allocate", "move"}:
        target = Receivable.objects.filter(member_id=payment.member_id, pk=data["target"]).first()
        if target is None:
            raise ValidationError("Forderung gehört nicht zu diesem Mitglied.")
    if action == "move" and allocation.receivable_id == target.pk:
        raise ValidationError("Bitte eine andere Zielforderung auswählen.")
    return allocation, target


@transaction.atomic
def execute(request, payment_id, action, data):
    if action not in ACTIONS:
        raise ValidationError("Unbekannte Buchungsaktion.")
    role_admin.lock_control()
    actor = member_admin.actor_for(request, lock=True)
    if actor is None:
        raise PermissionDenied
    access.require(request, manage=True)
    payment = Payment.objects.get(pk=payment_id)
    require_manual(payment)
    ledger.lock_member(payment.member_id)
    ledger.check_payment_owner(payment)
    reference = reference_for(actor, payment, action, data["token"])
    source = f"manual-{action}"
    cents = ledger.amount(data["amount_cents"])
    reason = ledger.bounded(data["reason"], 300)
    allocation, target = resolve_targets(payment, action, data)
    if allocation is not None:
        ledger.release(allocation=allocation, source=source, reference=reference,
                       amount_cents=cents, reason=reason, actor=actor)
    if target is not None:
        ledger.allocate(payment=payment, receivable=target, source=source, reference=reference,
                        amount_cents=cents, reason=reason, actor=actor)
