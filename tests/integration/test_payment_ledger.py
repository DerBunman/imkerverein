from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from threading import Barrier

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, close_old_connections, connection, connections, transaction
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from members.models import Member
from payments import balances, captures, credit, ledger, manual
from payments.models import Allocation, CaptureReview, Payment, Receivable, Refund

pytestmark = pytest.mark.django_db


@pytest.fixture
def parties():
    actor = get_user_model().objects.create_user("ledger-actor@example.invalid")
    first = Member.objects.create(member_number="L-01", given_names="Demo", family_name="Eins")
    second = Member.objects.create(member_number="L-02", given_names="Demo", family_name="Zwei")
    return actor, first, second


def claim(actor, member, reference="fee", cents=1200):
    return ledger.issue_receivable(member=member, source="synthetic", reference=reference,
                                   amount_cents=cents, description="Testforderung",
                                   due_on=timezone.localdate(), actor=actor)


def receipt(actor, member, reference="payment", cents=2000):
    return ledger.record_manual_payment(member=member, source="bank-test", reference=reference,
                                        amount_cents=cents, method="bank", reason="Testbeleg", actor=actor)


def assign(actor, payment, receivable, reference, cents):
    return ledger.allocate(payment=payment, receivable=receivable, source="test", reference=reference,
                           amount_cents=cents, reason="Testzuordnung", actor=actor)


def adjust(actor, receivable, reference, cents):
    return ledger.adjust_receivable(receivable=receivable, source="test", reference=reference,
                                    delta_cents=cents, reason="Testkorrektur", actor=actor)


def test_partial_split_credit_corrections_and_idempotency(parties):
    actor, member, other = parties
    fee = claim(actor, member)
    order = claim(actor, member, "order", 500)
    zero = claim(actor, member, "exemption", 0)
    payment = receipt(actor, member)
    assert claim(actor, member).pk == fee.pk
    assert receipt(actor, member).pk == payment.pk
    with pytest.raises(ValidationError):
        claim(actor, other)
    with pytest.raises(ValidationError):
        receipt(actor, other)
    first = assign(actor, payment, fee, "a1", 700)
    assert assign(actor, payment, fee, "a1", 700).pk == first.pk
    with pytest.raises(ValidationError):
        assign(actor, payment, fee, "a1", 701)
    assign(actor, payment, order, "a2", 500)
    second = receipt(actor, member, "payment2", 600)
    assign(actor, second, fee, "a3", 500)
    assert balances.outstanding(fee) == balances.outstanding(order) == balances.outstanding(zero) == 0
    assert balances.credit(payment) == 800
    assert balances.credit(second) == 100
    with pytest.raises(ValidationError):
        assign(actor, payment, claim(actor, other, "other-fee"), "foreign", 100)
    with pytest.raises(ValidationError):
        assign(actor, payment, zero, "too-much", 1)
    with pytest.raises(ValidationError):
        adjust(actor, fee, "invalid", -1)
    ledger.release(allocation=first, source="test", reference="release", amount_cents=200,
                   reason="Testkorrektur", actor=actor)
    change = adjust(actor, fee, "corrected", -200)
    assert adjust(actor, fee, "corrected", -200).pk == change.pk
    fee.refresh_from_db()
    assert fee.amount_cents == 1200
    with CaptureQueriesContext(connection) as captured:
        totals = balances.member_totals(member)
    assert len(captured) == 1
    assert totals == {"billed": 1500, "received": 2600, "refunded": 0, "assigned": 1500,
                      "outstanding": 0, "credit": 1100}
    assert balances.member_totals(other)["outstanding"] == 1200


def test_refund_reopens_selected_receivable_atomically_and_replays(parties):
    actor, member, other = parties
    fee = claim(actor, member)
    payment = receipt(actor, member, cents=1500)
    allocation = assign(actor, payment, fee, "a1", 1200)
    stranger = receipt(actor, other, "stranger")
    foreign = assign(actor, stranger, claim(actor, other, "other-fee"), "foreign", 600)
    values = {"payment": payment, "source": "refund-test", "reference": "r1", "amount_cents": 800,
              "kind": "reversal", "reason": "Nachgewiesene Rückbuchung", "actor": actor}
    with pytest.raises(ValidationError):
        ledger.record_refund(**values)
    with pytest.raises(ValidationError):
        ledger.record_refund(**values, releases={foreign.pk: 500})
    assert not Refund.objects.exists()
    refund = ledger.record_refund(**values, releases={allocation.pk: 500})
    assert ledger.record_refund(**values, releases={allocation.pk: 500}).pk == refund.pk
    with pytest.raises(ValidationError):
        ledger.record_refund(**values, releases={allocation.pk: 501})
    assert refund.releases.get().actor_id == actor.pk
    assert balances.outstanding(fee) == 500
    assert balances.credit(payment) == 0
    assert balances.member_totals(member)["refunded"] == 800
    assert balances.member_totals(other)["outstanding"] == 600
    assert Allocation.objects.get(pk=allocation.pk).amount_cents == 1200


def test_invalid_amount_and_database_constraints(parties):
    actor, member, _ = parties
    for value in (True, -1, 0, 1.5, 10**12 + 1):
        with pytest.raises(ValidationError):
            receipt(actor, member, cents=value)
    fee = claim(actor, member)
    with pytest.raises(IntegrityError), transaction.atomic():
        Receivable.objects.create(source=fee.source, reference=fee.reference, member=member,
                                  amount_cents=1, description="Dublettenversuch",
                                  due_on=fee.due_on, actor=actor)
    with pytest.raises(IntegrityError), transaction.atomic():
        Payment.objects.create(source="test", reference="invalid", member=member, method="bank",
                               currency="USD", amount_cents=100, reason="Test", actor=actor)


def expectation(actor, member, order="order"):
    return captures.expect(member=member, provider="mock", order_reference=order, amount_cents=1200,
                           recipient_reference="club-synthetic", actor=actor)


def verified(actor, **changes):
    values = {"provider": "mock", "order_reference": "order", "capture_reference": "capture-1",
              "amount_cents": 1200, "currency": "EUR", "recipient_reference": "club-synthetic",
              "actor": actor}
    return captures.record_verified_capture(**(values | changes))


def test_verified_capture_quarantines_wrong_evidence_and_out_of_order(parties):
    actor, member, other = parties
    early = verified(actor)
    assert isinstance(early, CaptureReview) and early.code == "unknown_order"
    assert verified(actor).pk == early.pk
    assert not Payment.objects.exists()
    expected = expectation(actor, member)
    assert expectation(actor, member).pk == expected.pk
    for changes, code in (({"amount_cents": 1100}, "amount"), ({"currency": "USD"}, "currency"),
                          ({"recipient_reference": "wrong"}, "recipient")):
        result = verified(actor, **changes)
        assert isinstance(result, CaptureReview) and result.code == code
    assert not Payment.objects.exists()
    payment = verified(actor)
    assert isinstance(payment, Payment) and payment.expectation_id == expected.pk
    assert verified(actor).pk == payment.pk
    assert verified(actor, capture_reference="capture-2").code == "order_already_paid"
    expectation(actor, other, "other-order")
    assert verified(actor, order_reference="other-order").code == "capture_conflict"
    assert Payment.objects.count() == 1
    assert balances.credit(payment) == 1200
    assert CaptureReview.objects.count() == 6


def test_member_totals_constant_query_count_with_multiple_rows(parties):
    actor, member, _ = parties
    for index in range(12):
        fee = claim(actor, member, f"fee-{index}", 100)
        payment = receipt(actor, member, f"payment-{index}", 150)
        assign(actor, payment, fee, f"a-{index}", 80)
    with CaptureQueriesContext(connection) as captured:
        totals = balances.member_totals(member)
    assert len(captured) == 1
    assert totals == {"billed": 1200, "received": 1800, "refunded": 0, "assigned": 960,
                      "outstanding": 240, "credit": 840}


@pytest.mark.django_db(transaction=True)
def test_concurrent_allocations_cannot_overspend_credit(parties):
    actor, member, _ = parties
    payment = receipt(actor, member, cents=1000)
    first = claim(actor, member, "first", 800)
    second = claim(actor, member, "second", 800)
    barrier = Barrier(2, timeout=10)

    def attempt(receivable_id):
        close_old_connections()
        try:
            local_actor = get_user_model().objects.get(pk=actor.pk)
            local_payment = Payment.objects.get(pk=payment.pk)
            local_receivable = Receivable.objects.get(pk=receivable_id)
            barrier.wait()
            try:
                assign(local_actor, local_payment, local_receivable, f"race-{receivable_id}", 800)
            except ValidationError:
                return False
            return True
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, (first.pk, second.pk)))
    assert sorted(results) == [False, True]
    assert balances.credit(payment) == 200
    assert payment.allocations.count() == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_capture_retries_book_once(parties):
    actor, member, _ = parties
    expectation(actor, member)
    barrier = Barrier(2, timeout=10)

    def attempt(_index):
        close_old_connections()
        try:
            local_actor = get_user_model().objects.get(pk=actor.pk)
            barrier.wait()
            return verified(local_actor).pk
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, (0, 1)))
    assert results[0] == results[1]
    assert Payment.objects.count() == 1


def test_manual_donation_is_not_allocatable_credit(parties):
    actor, member, _ = parties
    values = {"member": member, "source": "cash-test", "reference": "donation",
              "amount_cents": 2000, "method": "cash", "reason": "Freiwillige Spende", "actor": actor}
    payment = ledger.record_manual_payment(**values, donation_cents=500)
    assert ledger.record_manual_payment(**values, donation_cents=500).pk == payment.pk
    with pytest.raises(ValidationError):
        ledger.record_manual_payment(**values, donation_cents=0)
    fee = claim(actor, member, cents=1700)
    with pytest.raises(ValidationError):
        assign(actor, payment, fee, "over", 1501)
    assign(actor, payment, fee, "partial", 1200)
    assert balances.credit(payment) == 300
    assert balances.donation(payment) == 500
    assert balances.member_totals(member)["credit"] == 300
    values = {"payment": payment, "source": "cash-test", "reference": "refund-donation",
              "amount_cents": 200, "kind": "refund", "reason": "Belegte Rücknahme", "actor": actor}
    refund = ledger.record_refund(**values, donation_cents=200)
    assert ledger.record_refund(**values, donation_cents=200).pk == refund.pk
    with pytest.raises(ValidationError):
        ledger.record_refund(**values, donation_cents=0)
    assert balances.credit(payment) == 300
    assert balances.donation(payment) == 300
    with CaptureQueriesContext(connection) as captured:
        assert balances.member_totals(member)["credit"] == 300
    assert len(captured) == 1


def test_nonmember_donation_and_refund(parties):
    actor, member, _ = parties
    values = {"member": None, "source": "cash-test", "reference": "anonymous",
              "amount_cents": 1000, "method": "cash", "reason": "Anonyme Spende", "actor": actor}
    for invalid in (0, 900, 1001, True):
        with pytest.raises(ValidationError):
            ledger.record_manual_payment(**values, donation_cents=invalid)
    payment = ledger.record_manual_payment(**values, donation_cents=1000)
    assert payment.member_id is None
    assert balances.credit(payment) == 0
    assert balances.donation(payment) == 1000
    with pytest.raises(ValidationError):
        assign(actor, payment, claim(actor, member), "anonymous-allocation", 1)
    values = {"payment": payment, "source": "cash-test", "reference": "anonymous-refund",
              "amount_cents": 1000, "kind": "reversal", "reason": "Belegte Rückbuchung", "actor": actor}
    with pytest.raises(ValidationError):
        ledger.record_refund(**values)
    ledger.record_refund(**values, donation_cents=1000)
    assert balances.donation(payment) == balances.credit(payment) == 0
    with pytest.raises(ValidationError):
        ledger.record_refund(**(values | {"reference": "duplicate"}), donation_cents=1000)
    assert balances.member_totals(member)["received"] == 0


def test_nonmember_receipt_constraint(parties):
    actor, _, _ = parties
    with pytest.raises(IntegrityError), transaction.atomic():
        Payment.objects.create(source="cash-test", reference="invalid-donation", amount_cents=100,
                               donation_cents=99, method="cash", reason="Test", actor=actor)


def test_manual_booking_receipt_date_and_atomic_initial_plan(parties):
    actor, member, other = parties
    first = claim(actor, member, "first", 1200)
    second = claim(actor, member, "second", 500)
    foreign = claim(actor, other, "foreign", 100)
    booking = manual.Booking(
        member=member, reference="manual-receipt", amount_cents=2000, method="cash",
        details=ledger.ReceiptDetails(received_on=timezone.localdate(), external_reference="Beleg 1"),
        donation_cents=200, allocations={first.pk: 1200, second.pk: 500},
    )
    with pytest.raises(ValidationError):
        manual.book(actor, replace(booking, allocations={first.pk: 1200, foreign.pk: 100}))
    assert not Payment.objects.exists()
    with pytest.raises(ValidationError):
        manual.book(actor, replace(booking, allocations={first.pk: 1201, second.pk: 500}))
    assert not Payment.objects.exists()
    assert balances.outstanding(first) == 1200
    payment = manual.book(actor, booking)
    assert payment.received_on == timezone.localdate()
    assert payment.external_reference == "Beleg 1"
    assert balances.credit(payment) == 100
    assert manual.book(actor, booking).pk == payment.pk
    with pytest.raises(ValidationError):
        manual.book(actor, replace(booking, allocations={first.pk: 1200}))
    assert payment.allocations.count() == 2


def test_manual_booking_requires_actual_date_and_supports_named_donors(parties):
    actor, _, _ = parties
    booking = manual.Booking(member=None, reference="nonmember", amount_cents=1000, method="bank",
                             details=ledger.ReceiptDetails(), donation_cents=1000)
    with pytest.raises(ValidationError):
        manual.book(actor, booking)
    payment = manual.book(actor, replace(booking, details=ledger.ReceiptDetails(
        received_on=timezone.localdate(), donor_name="Synthetischer Spender",
    )))
    assert payment.donor_name == "Synthetischer Spender"
    assert payment.member_id is None


def test_auto_credit_oldest_due_first_and_excludes_donations(parties):
    actor, member, other = parties
    later = claim(actor, member, "later", 1200)
    older = ledger.issue_receivable(
        member=member, source="synthetic", reference="older", amount_cents=700,
        description="Ältere Forderung", due_on=timezone.localdate() - timedelta(days=30), actor=actor,
    )
    foreign = claim(actor, other, "foreign-auto", 1000)
    payment = ledger.record_manual_payment(
        member=member, source="bank-test", reference="mixed-auto", amount_cents=2000,
        method="bank", reason="Test", actor=actor, donation_cents=500,
    )
    receipt(actor, other, "foreign-credit", 1000)
    assert credit.settle(actor, member) == 1500
    assert balances.outstanding(older) == 0
    assert balances.outstanding(later) == 400
    assert balances.outstanding(foreign) == 1000
    assert balances.credit(payment) == 0
    assert balances.donation(payment) == 500
    assert credit.settle(actor, member) == 0
    assert payment.allocations.count() == 2
    assert list(payment.allocations.order_by("pk").values_list("receivable_id", "amount_cents")) == [
        (older.pk, 700), (later.pk, 800),
    ]


def test_manual_booking_defaults_to_auto_credit_but_allows_override(parties):
    actor, member, _ = parties
    fee = claim(actor, member, cents=1200)
    booking = manual.Booking(
        member=member, reference="keep", amount_cents=500, method="cash",
        details=ledger.ReceiptDetails(received_on=timezone.localdate()), keep_credit=True,
    )
    kept = manual.book(actor, booking)
    assert balances.credit(kept) == 500
    assert balances.outstanding(fee) == 1200
    paid = manual.book(actor, replace(booking, reference="auto", amount_cents=900, keep_credit=False))
    assert balances.outstanding(fee) == 0
    assert balances.member_totals(member)["credit"] == 200
    assert manual.book(actor, replace(booking, reference="auto", amount_cents=900, keep_credit=False)).pk == paid.pk
    assert Allocation.objects.count() == 2


def test_auto_credit_plan_queries_do_not_grow_with_positions(parties):
    actor, member, _ = parties
    claim(actor, member)
    receipt(actor, member)
    with CaptureQueriesContext(connection) as captured:
        assert credit.plans([member.pk])
    baseline = len(captured)
    for index in range(12):
        claim(actor, member, f"extra-claim-{index}")
        receipt(actor, member, f"extra-receipt-{index}")
    with CaptureQueriesContext(connection) as captured:
        assert credit.plans([member.pk])
    assert len(captured) == baseline == 2


@pytest.mark.django_db(transaction=True)
def test_concurrent_auto_credit_cannot_allocate_twice(parties):
    actor, member, _ = parties
    fee = claim(actor, member, cents=1000)
    payment = receipt(actor, member, cents=1500)
    barrier = Barrier(2, timeout=10)

    def attempt():
        close_old_connections()
        try:
            barrier.wait()
            return credit.settle(actor, member)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(attempt)
        second = pool.submit(attempt)
        assert sorted([first.result(timeout=30), second.result(timeout=30)]) == [0, 1000]
    assert balances.outstanding(fee) == 0
    assert balances.credit(payment) == 500
    assert payment.allocations.count() == 1


def test_refund_date_cannot_precede_payment_or_released_allocation(parties):
    actor, member, _ = parties
    day = timezone.localdate()
    received = day - timedelta(days=5)
    claim_obj = claim(actor, member, "date-claim", 1000)
    payment = ledger.record_manual_payment(
        member=member, source="date-test", reference="payment", amount_cents=2000,
        method="bank", reason="Datumsprüfung", actor=actor,
        details=ledger.ReceiptDetails(received_on=received),
    )
    allocation = assign(actor, payment, claim_obj, "date-allocation", 500)
    with pytest.raises(ValidationError, match="Rückbuchungsdatum"):
        ledger.record_refund(
            payment=payment, source="date-test", reference="too-early-payment",
            amount_cents=100, kind="refund", reason="Datumsprüfung", actor=actor,
            occurred_on=received - timedelta(days=1),
        )
    with pytest.raises(ValidationError, match="Zuordnung"):
        ledger.record_refund(
            payment=payment, source="date-test", reference="too-early-allocation",
            amount_cents=200, kind="refund", reason="Datumsprüfung", actor=actor,
            releases={allocation.pk: 100}, occurred_on=day - timedelta(days=1),
        )
    assert not Refund.objects.filter(source="date-test").exists()
    refund = ledger.record_refund(
        payment=payment, source="date-test", reference="same-day",
        amount_cents=200, kind="refund", reason="Datumsprüfung", actor=actor,
        releases={allocation.pk: 100}, occurred_on=day,
    )
    assert refund.occurred_on == day
    assert refund.releases.get().allocation_id == allocation.pk
