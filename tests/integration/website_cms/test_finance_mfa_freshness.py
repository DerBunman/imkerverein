"""Central fresh MFA boundary and negative tests for finance mutations (FIN-01)."""
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.conf import settings
from django.urls import reverse
from django.utils import timezone

from accounts import mfa
from accounts.models import DirectPermissionGrant
from accounts.permissions import PermissionCode
from fees.models import FeePaymentPolicy, FeeReminderEvent
from members.models import Member
from payments import ledger
from payments.models import (
    Allocation,
    AllocationRelease,
    Payment,
    PaymentMemberCorrection,
    Receivable,
    Refund,
)

from .helpers import account

pytestmark = pytest.mark.django_db

MANAGE = PermissionCode.PAYMENTS_MANAGE
READ = PermissionCode.PAYMENTS_READ


def _tag():
    return uuid4().hex[:10]


def _set_marker(client, user, *, age, now):
    session = client.session
    session[mfa.MARKER] = {
        "user": user.pk,
        "epoch": user.mfa_epoch,
        "at": int(now.timestamp()) - age,
    }
    session.save()


def _post_at_age(client, path, data, *, age, now):
    session = client.session
    marker = dict(session[mfa.MARKER])
    marker["at"] = int(now.timestamp()) - age
    session[mfa.MARKER] = marker
    session.save()
    with patch("accounts.mfa.timezone.now", return_value=now):
        return client.post(path, data)


def _manual_entry():
    tag = _tag()
    actor, client = account(f"mfa-manual-{tag}", MANAGE)
    member = Member.objects.create(
        member_number=f"MF-{tag}", given_names="Demo", family_name="Biene",
    )
    reference = str(uuid4())
    path = reverse("payments:create", args=[member.pk])
    data = {
        "reference": reference,
        "received_on": timezone.localdate().isoformat(),
        "method": "cash",
        "amount": "20.00",
        "donation": "5.00",
    }
    return actor, client, path, data, lambda: (
        Payment.objects.filter(reference=reference).count(),
        Allocation.objects.count(),
        Receivable.objects.count(),
    )


def _member_correction_entry():
    tag = _tag()
    actor, client = account(f"mfa-correction-{tag}", MANAGE)
    old = Member.objects.create(
        member_number=f"MC-A-{tag}", given_names="Demo", family_name="Alt",
    )
    new = Member.objects.create(
        member_number=f"MC-B-{tag}", given_names="Demo", family_name="Neu",
    )
    claim = ledger.issue_receivable(
        member=old, source="mfa-test", reference=f"mc-claim-{tag}", amount_cents=1000,
        description="Beitrag", due_on=timezone.localdate(), actor=actor,
    )
    payment = ledger.record_manual_payment(
        member=old, source="mfa-test", reference=f"mc-pay-{tag}", amount_cents=1500,
        method="cash", reason="Test", actor=actor,
    )
    ledger.allocate(
        payment=payment, receivable=claim, source="mfa-test", reference=f"mc-alloc-{tag}",
        amount_cents=1000, reason="Test", actor=actor,
    )
    path = reverse("payments:member_correction_confirm", args=[payment.pk, new.pk])
    response = client.get(path)
    assert response.status_code == 200
    data = {
        "token": response.context["form"].initial["token"],
        "reason": "Falsches Konto",
        "confirm": "on",
    }
    return actor, client, path, data, lambda: (
        PaymentMemberCorrection.objects.filter(payment=payment).count(),
        AllocationRelease.objects.count(),
        Payment.objects.get(pk=payment.pk).member_id,
    )


def _refund_entry():
    tag = _tag()
    actor, client = account(f"mfa-refund-{tag}", MANAGE)
    member = Member.objects.create(
        member_number=f"RF-{tag}", given_names="Demo", family_name="Biene",
    )
    claim = ledger.issue_receivable(
        member=member, source="mfa-test", reference=f"rf-claim-{tag}", amount_cents=1000,
        description="Beitrag", due_on=timezone.localdate(), actor=actor,
    )
    payment = ledger.record_manual_payment(
        member=member, source="mfa-test", reference=f"rf-pay-{tag}", amount_cents=1000,
        method="cash", reason="Test", actor=actor,
    )
    ledger.allocate(
        payment=payment, receivable=claim, source="mfa-test", reference=f"rf-alloc-{tag}",
        amount_cents=500, reason="Test", actor=actor,
    )
    path = reverse("payments:refund", args=[payment.pk])
    response = client.get(path)
    assert response.status_code == 200
    data = {
        "token": response.context["form"].initial["token"],
        "kind": "refund",
        "occurred_on": timezone.localdate().isoformat(),
        "external_reference": f"refund-{tag}",
        "amount": "1.00",
        "reason": "Test",
        "confirm": "on",
    }
    return actor, client, path, data, lambda: (
        Refund.objects.filter(payment=payment).count(),
        AllocationRelease.objects.count(),
    )


def _allocation_entry():
    tag = _tag()
    actor, client = account(f"mfa-allocation-{tag}", MANAGE)
    member = Member.objects.create(
        member_number=f"AL-{tag}", given_names="Demo", family_name="Biene",
    )
    claim = ledger.issue_receivable(
        member=member, source="mfa-test", reference=f"al-claim-{tag}", amount_cents=1000,
        description="Beitrag", due_on=timezone.localdate(), actor=actor,
    )
    payment = ledger.record_manual_payment(
        member=member, source="mfa-test", reference=f"al-pay-{tag}", amount_cents=1000,
        method="cash", reason="Test", actor=actor,
    )
    path = reverse("payments:allocation_edit", args=[payment.pk, "allocate"])
    response = client.get(path)
    assert response.status_code == 200
    data = {
        "token": response.context["form"].initial["token"],
        "target": str(claim.pk),
        "amount": "5.00",
        "reason": "Test",
        "confirm": "on",
    }
    return actor, client, path, data, lambda: (
        Allocation.objects.filter(payment=payment).count(),
        AllocationRelease.objects.count(),
    )


def _credit_entry():
    tag = _tag()
    actor, client = account(f"mfa-credit-{tag}", MANAGE)
    member = Member.objects.create(
        member_number=f"CR-{tag}", given_names="Demo", family_name="Biene",
    )
    ledger.issue_receivable(
        member=member, source="mfa-test", reference=f"cr-claim-{tag}", amount_cents=1000,
        description="Beitrag", due_on=timezone.localdate(), actor=actor,
    )
    payment = ledger.record_manual_payment(
        member=member, source="mfa-test", reference=f"cr-pay-{tag}", amount_cents=1500,
        method="bank", reason="Test", actor=actor,
    )
    path = reverse("payments:credit")
    page = client.get(path)
    assert page.status_code == 200
    data = {"token": page.context["token"], "confirm": "on"}
    return actor, client, path, data, lambda: Allocation.objects.filter(
        payment=payment, source="auto-credit",
    ).count()


def _payment_policy_entry():
    tag = _tag()
    actor, client = account(f"mfa-policy-{tag}", MANAGE)
    path = reverse("payments:fee_policy")
    reason = f"Testkonfiguration {tag}"
    data = {
        "expected": 0,
        "valid_from": timezone.localdate().isoformat(),
        "recipient": "Synthetischer Verein",
        "iban": "DE36000000000000000000",
        "before_days": "",
        "after_days": "",
        "reason": reason,
        "confirm": "on",
    }
    return actor, client, path, data, lambda: (
        FeePaymentPolicy.objects.filter(reason=reason).count()
    )


def _reminder_entry():
    tag = _tag()
    actor, client = account(f"mfa-reminder-{tag}", MANAGE)
    member = Member.objects.create(
        member_number=f"RM-{tag}", given_names="Demo", family_name="Biene",
    )
    today = timezone.localdate()
    receipt = ledger.issue_receivable(
        member=member, source="annual-fee", reference=f"rm-{tag}", amount_cents=1000,
        description="Beitrag", due_on=today - timedelta(days=8), actor=actor,
    )
    FeePaymentPolicy.objects.create(
        valid_from=today, after_days=7, actor=actor, reason=f"Test {tag}",
    )
    path = reverse("payments:fee_reminders") + f"?phase=after&forderung={receipt.pk}"
    data = {"expected": 0, "reason": "Telefonisch nachgehalten", "confirm": "on"}
    return actor, client, path, data, lambda: FeeReminderEvent.objects.filter(
        receivable=receipt, phase="after",
    ).count()


ENTRIES = [
    pytest.param(_manual_entry, id="manual-payment"),
    pytest.param(_member_correction_entry, id="member-correction"),
    pytest.param(_refund_entry, id="refund"),
    pytest.param(_allocation_entry, id="allocation-edit"),
    pytest.param(_credit_entry, id="credit-settlement"),
    pytest.param(_payment_policy_entry, id="payment-policy"),
    pytest.param(_reminder_entry, id="manual-reminder"),
]


@pytest.mark.parametrize("entry", ENTRIES)
def test_finance_mutations_require_fresh_mfa_with_2h_boundary_and_negatives(
    local_cms, entry,
):
    actor, client, path, data, snapshot = entry()
    assert mfa.RECENT_SECONDS == 7200
    initial = snapshot()
    grant = DirectPermissionGrant.objects.get(user=actor, permission=MANAGE)
    now = timezone.now()

    # Boundary: exactly 2 hours and after are rejected without any mutation.
    for age in (mfa.RECENT_SECONDS, mfa.RECENT_SECONDS + 1):
        assert _post_at_age(client, path, data, age=age, now=now).status_code == 403
        assert snapshot() == initial

    # Missing marker and marker bound to another account are rejected.
    session = client.session
    session.pop(mfa.MARKER, None)
    session.save()
    with patch("accounts.mfa.timezone.now", return_value=now):
        assert client.post(path, data).status_code == 403
    assert snapshot() == initial

    _set_marker(client, actor, age=0, now=now)
    session = client.session
    marker = dict(session[mfa.MARKER])
    marker["user"] = actor.pk + 1
    session[mfa.MARKER] = marker
    session.save()
    with patch("accounts.mfa.timezone.now", return_value=now):
        assert client.post(path, data).status_code == 403
    assert snapshot() == initial

    # Expired session and credential epoch mismatch are rejected.
    _set_marker(client, actor, age=0, now=now)
    assert _post_at_age(
        client, path, data, age=settings.SESSION_COOKIE_AGE, now=now,
    ).status_code == 403
    assert snapshot() == initial

    _set_marker(client, actor, age=0, now=now)
    actor.mfa_epoch += 1
    actor.save(update_fields=["mfa_epoch"])
    with patch("accounts.mfa.timezone.now", return_value=now):
        assert client.post(path, data).status_code == 403
    assert snapshot() == initial
    actor.refresh_from_db()
    client.force_login(actor)
    _set_marker(client, actor, age=0, now=now)

    # Wrong object scope, missing manage permission and revoked grant are rejected.
    grant.scope_resource = "payments"
    grant.scope_id = "1"
    grant.save(update_fields=["scope_resource", "scope_id"])
    assert _post_at_age(client, path, data, age=0, now=now).status_code == 403
    assert snapshot() == initial
    grant.scope_resource = ""
    grant.scope_id = ""
    grant.save(update_fields=["scope_resource", "scope_id"])

    grant.permission = READ
    grant.save(update_fields=["permission"])
    assert _post_at_age(client, path, data, age=0, now=now).status_code == 403
    assert snapshot() == initial
    grant.permission = MANAGE
    grant.save(update_fields=["permission"])

    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    assert _post_at_age(client, path, data, age=0, now=now).status_code == 403
    assert snapshot() == initial
    grant.revoked_at = None
    grant.save(update_fields=["revoked_at"])

    # One second before the 2-hour boundary is valid and performs the mutation.
    response = _post_at_age(
        client, path, data, age=mfa.RECENT_SECONDS - 1, now=now,
    )
    assert response.status_code in {200, 302}
    assert snapshot() != initial
