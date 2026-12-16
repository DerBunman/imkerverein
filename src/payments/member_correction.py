"""Correct a mistaken manual account assignment without inventing cash movements."""

from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F

from accounts import role_admin
from members import member_admin
from members.models import Member

from . import access, balances, ledger
from .models import AllocationRelease, Payment, PaymentMemberCorrection

SALT = "payments.member.correction.v1"
MAX_RELEASES = 100


def plan(payment):
    if payment.member_id is None or payment.method not in {"bank", "cash"} or payment.donation_cents:
        raise ValidationError("Nur manuelle Mitgliedszahlungen ohne Spendenanteil sind hier korrigierbar.")
    if payment.refunds.exists():
        raise ValidationError("Zahlungen mit Rückbuchung müssen gesondert fachlich geprüft werden.")
    rows = list(payment.allocations.annotate(
        released_total=balances.sum_for_key(AllocationRelease, "allocation_id"),
    ).filter(amount_cents__gt=F("released_total")).order_by("pk")[:MAX_RELEASES + 1])
    if len(rows) > MAX_RELEASES:
        raise ValidationError("Zu viele Zuordnungen. Bitte Finanzbestand fachlich prüfen.")
    if payment.allocations.filter(amount_cents__gt=0).exclude(
        receivable__member_id=payment.member_id,
    ).annotate(released_total=balances.sum_for_key(AllocationRelease, "allocation_id")).filter(
        amount_cents__gt=F("released_total"),
    ).exists():
        raise ValidationError("Ungültige Zuordnung.")
    return [[row.pk, row.amount_cents - row.released_total] for row in rows]


def identity(actor, payment, target, releases):
    return [str(actor.pk), payment.pk, str(payment.member_id), str(target.pk), releases,
            payment.member_corrections.order_by("-pk").values_list("pk", flat=True).first()]


def token_for(actor, payment, target, releases, reference):
    return signing.dumps([identity(actor, payment, target, releases), reference], salt=SALT)


@transaction.atomic
def execute(request, payment_id, target_id, token, reason):
    role_admin.lock_control()
    actor = member_admin.actor_for(request, lock=True)
    if actor is None:
        raise PermissionDenied
    access.require(request, manage=True)
    try:
        submitted, reference = signing.loads(token, salt=SALT, max_age=1800)
    except signing.BadSignature as error:
        raise ValidationError("Vorschau ungültig oder abgelaufen.") from error
    reason = ledger.bounded(reason.strip(), 300)
    if submitted[:2] != [str(actor.pk), payment_id] or submitted[3] != str(target_id):
        raise PermissionDenied
    previous = PaymentMemberCorrection.objects.filter(reference=reference).first()
    if previous:
        if (previous.payment_id != payment_id or previous.target_member_id != target_id
                or previous.actor_id != actor.pk or previous.reason != reason):
            raise ValidationError("Korrekturreferenz wurde bereits anders verwendet.")
        return previous
    payment = Payment.objects.get(pk=payment_id)
    if payment.member_id is None or payment.member_id == target_id:
        raise ValidationError("Bitte ein anderes Mitglied auswählen.")
    members = list(Member.objects.select_for_update().filter(
        pk__in=[payment.member_id, target_id],
    ).order_by("pk"))
    if len(members) != 2:
        raise ValidationError("Mitglied nicht gefunden.")
    ledger.check_payment_owner(payment)
    target = next(member for member in members if member.pk == target_id)
    releases = plan(payment)
    if submitted != identity(actor, payment, target, releases):
        raise ValidationError("Zahlungszuordnung inzwischen geändert. Bitte Vorschau neu öffnen.")
    allocations = payment.allocations.select_related("payment").in_bulk([row[0] for row in releases])
    for key, amount in releases:
        ledger.release(allocation=allocations[key], source="member-correction",
                       reference=f"{reference}:{key}", amount_cents=amount, reason=reason, actor=actor)
    correction = PaymentMemberCorrection.objects.create(
        payment=payment, previous_member_id=payment.member_id, target_member=target,
        reference=reference, reason=reason, actor=actor,
    )
    Payment.objects.filter(pk=payment.pk).update(member=target)
    return correction
