from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import close_old_connections, connections
from django.utils import timezone

from members.models import Member
from payments import balances, integrity, ledger
from payments.models import Allocation, AllocationRelease, Payment, Receivable

pytestmark = pytest.mark.django_db


@pytest.fixture
def entries():
    actor = get_user_model().objects.create_user("integrity@example.invalid")
    members = [Member.objects.create(member_number=f"INT-{i}", given_names="Demo", family_name=str(i))
               for i in range(2)]
    claims = [ledger.issue_receivable(member=member, source="integrity", reference=f"fee-{i}",
                                      amount_cents=1000, description="Beitrag",
                                      due_on=timezone.localdate(), actor=actor)
              for i, member in enumerate(members)]
    payment = ledger.record_manual_payment(member=members[0], source="integrity", reference="receipt",
                                           amount_cents=1000, method="cash", reason="Test", actor=actor)
    return actor, members, claims, payment


def test_integrity_detects_corruption_without_repair(entries):
    actor, _, claims, payment = entries
    assert integrity.scan() == {}
    foreign = Allocation.objects.create(payment=payment, receivable=claims[1], source="broken",
                                        reference="foreign", amount_cents=1500, reason="Test", actor=actor)
    findings = integrity.scan()
    assert findings["foreign_effective_allocation"] == {"count": 1, "sample_ids": [foreign.pk]}
    assert findings["negative_payment_credit"]["sample_ids"] == [payment.pk]
    assert findings["invalid_receivable_balance"]["sample_ids"] == [claims[1].pk]
    assert Allocation.objects.get(pk=foreign.pk).amount_cents == 1500
    AllocationRelease.objects.create(allocation=foreign, source="broken", reference="release",
                                     amount_cents=1501, reason="Test", actor=actor)
    assert integrity.scan()["allocation_overreleased"]["sample_ids"] == [foreign.pk]


def test_fully_released_historical_foreign_allocation_is_not_a_violation(entries):
    actor, members, claims, payment = entries
    allocation = ledger.allocate(payment=payment, receivable=claims[0], source="integrity",
                                 reference="assigned", amount_cents=800, reason="Test", actor=actor)
    ledger.release(allocation=allocation, source="integrity", reference="released",
                   amount_cents=800, reason="Test", actor=actor)
    payment.member_corrections.create(previous_member=members[0], target_member=members[1],
                                      reference="corrected", reason="Test", actor=actor)
    Payment.objects.filter(pk=payment.pk).update(member=members[1])
    assert integrity.scan() == {}
    assert balances.member_totals(members[0])["outstanding"] == 1000
    assert balances.member_totals(members[1])["credit"] == 1000


@pytest.mark.django_db(transaction=True)
def test_refund_and_allocation_race_cannot_spend_same_credit(entries):
    actor, _, claims, payment = entries
    barrier = Barrier(2, timeout=10)

    def attempt(action):
        close_old_connections()
        try:
            local_actor = get_user_model().objects.get(pk=actor.pk)
            local_payment = Payment.objects.get(pk=payment.pk)
            local_claim = Receivable.objects.get(pk=claims[0].pk)
            barrier.wait()
            try:
                if action == "refund":
                    ledger.record_refund(payment=local_payment, source="race", reference=action,
                                         amount_cents=800, kind="refund", reason="Test", actor=local_actor)
                else:
                    ledger.allocate(payment=local_payment, receivable=local_claim, source="race",
                                    reference=action, amount_cents=800, reason="Test", actor=local_actor)
            except ValidationError:
                return False
            return True
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, ("refund", "allocate")))
    assert sorted(results) == [False, True]
    assert balances.credit(payment) == 200
    assert integrity.scan() == {}
