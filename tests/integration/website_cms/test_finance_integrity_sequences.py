"""State/property sequences for finance invariants (#182).

Two complementary, reproducible layers are exercised:

* a fast reference-model loop over thousands of generated booking sequences
  (documented seeds below) checking every invariant after every operation and
  proving that rejected operations leave the state unchanged; and
* PostgreSQL-backed service sequences with the same operation vocabulary and
  per-operation invariant/rollback checks, isolated per sequence via savepoint
  and rolled back after each scenario.
"""
import random
from datetime import date
from decimal import Decimal
from fractions import Fraction
from uuid import uuid4

import pytest
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from accounts.models import User
from accounts.permissions import PermissionCode
from cashbook import selectors as cashbook_selectors
from cashbook import services as cashbook_services
from cashbook.models import (
    CashAccount,
    CashAudit,
    CashEntry,
    CashPeriodEvent,
    CashReconciliation,
    CashTransfer,
)
from members.models import Member
from payments import finance_integrity, ledger
from payments.models import (
    Allocation,
    AllocationRelease,
    Payment,
    PaymentMemberCorrection,
    Receivable,
    ReceivableAdjustment,
    Refund,
)

from .helpers import account
from .test_cashbook import request_for

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.usefixtures("local_cms", "fast_fixture_passwords"),
]

MAX_CENTS = ledger.MAX_CENTS
MODEL_SEEDS = (182_001, 182_002, 182_003, 182_004, 182_005)
MODEL_SEQUENCES_PER_SEED = 800
MODEL_SEQUENCE_OPS = (10, 18)
POSTGRES_SEEDS = (182_101, 182_102, 182_103, 182_104, 182_105)
POSTGRES_SEQUENCES_PER_SEED = 6
POSTGRES_SEQUENCE_OPS = (10, 14)
RESERVED_SOURCE_PROBABILITY = 0.08
PLAN_PROBABILITY = 0.5
REPLAY_CHANGE_PROBABILITY = 0.5
PG_PLAN_PROBABILITY = 0.1
MODEL_EXPECTED_SEQUENCES = 4_000
MODEL_EXPECTED_OPERATIONS = 55_900
MODEL_EXPECTED_ACCEPTED = 18_413
MODEL_EXPECTED_REJECTED = 37_487
MODEL_ACTIONS = (
    "issue", "adjust", "payment", "allocate", "release", "refund", "replay", "wrong",
)
MODEL_EXPECTED_BY_ACTION = {
    "issue": (6958, 4427, 2531),
    "adjust": (6999, 2728, 4271),
    "payment": (6893, 2336, 4557),
    "allocate": (6969, 1000, 5969),
    "release": (7064, 230, 6834),
    "refund": (7113, 835, 6278),
    "replay": (6857, 6857, 0),
    "wrong": (7047, 0, 7047),
}
MODEL_EXPECTED_SUCCESS_RATES = {
    action: Fraction(accepted, operations)
    for action, (operations, accepted, _rejected) in MODEL_EXPECTED_BY_ACTION.items()
}
PG_EXPECTED_BY_SEED = {
    182101: (71, 24, 34, 13),
    182102: (71, 21, 43, 7),
    182103: (74, 21, 43, 10),
    182104: (68, 17, 41, 10),
    182105: (74, 29, 36, 9),
}
PG_EXPECTED_TOTAL = (358, 112, 197, 49)
PG_EXPECTED_BY_ACTION = {
    "issue": (44, 25, 19, 0),
    "adjust": (49, 27, 22, 0),
    "payment": (38, 13, 25, 0),
    "allocate": (45, 10, 35, 0),
    "release": (40, 3, 6, 31),
    "refund": (49, 12, 37, 0),
    "replay": (40, 22, 0, 18),
    "wrong": (53, 0, 53, 0),
}
PG_EXPECTED_BY_SEED_ACTION = {
    182101: {
        "issue": (8, 2, 6, 0),
        "adjust": (7, 6, 1, 0),
        "payment": (7, 3, 4, 0),
        "allocate": (10, 2, 8, 0),
        "release": (11, 1, 1, 9),
        "refund": (10, 4, 6, 0),
        "replay": (10, 6, 0, 4),
        "wrong": (8, 0, 8, 0),
    },
    182102: {
        "issue": (9, 5, 4, 0),
        "adjust": (11, 7, 4, 0),
        "payment": (9, 4, 5, 0),
        "allocate": (7, 2, 5, 0),
        "release": (6, 0, 2, 4),
        "refund": (12, 2, 10, 0),
        "replay": (4, 1, 0, 3),
        "wrong": (13, 0, 13, 0),
    },
    182103: {
        "issue": (9, 6, 3, 0),
        "adjust": (8, 2, 6, 0),
        "payment": (7, 1, 6, 0),
        "allocate": (10, 4, 6, 0),
        "release": (7, 1, 1, 5),
        "refund": (12, 3, 9, 0),
        "replay": (9, 4, 0, 5),
        "wrong": (12, 0, 12, 0),
    },
    182104: {
        "issue": (6, 2, 4, 0),
        "adjust": (13, 6, 7, 0),
        "payment": (7, 3, 4, 0),
        "allocate": (7, 0, 7, 0),
        "release": (7, 0, 0, 7),
        "refund": (7, 1, 6, 0),
        "replay": (8, 5, 0, 3),
        "wrong": (13, 0, 13, 0),
    },
    182105: {
        "issue": (12, 10, 2, 0),
        "adjust": (10, 6, 4, 0),
        "payment": (8, 2, 6, 0),
        "allocate": (11, 2, 9, 0),
        "release": (9, 1, 2, 6),
        "refund": (8, 2, 6, 0),
        "replay": (9, 6, 0, 3),
        "wrong": (7, 0, 7, 0),
    },
}
PG_EXPECTED_SUCCESS_RATES = {
    action: Fraction(accepted, operations)
    for action, (operations, accepted, _rejected, _guard) in PG_EXPECTED_BY_ACTION.items()
}
CASH_OPENING_CENTS = 1000
CASH_YEAR_END_INCOME_CENTS = 100
CASH_NEW_YEAR_EXPENSE_CENTS = 50
CASH_TRANSFER_CENTS = 100
CASH_CLOSING_2026_CENTS = 1100
CASH_CLOSING_2027_CENTS = 950
CASH_BALANCE_AFTER_REOPEN_CENTS = 951


class _Rejected(ValueError):
    pass


class _Precondition(ValidationError):
    """Rejected before calling a real service (counted separately from service rejects)."""


class _ModelLedger:
    """Small independent reference state machine for the documented ledger rules."""

    def __init__(self, rng):
        self.rng = rng
        self.members = (0, 1)
        self.receivables = {}
        self.payments = {}
        self.allocations = {}
        self.releases = {}
        self.refunds = {}
        self.keys = {}
        self.next_id = 1

    def _id(self):
        value = self.next_id
        self.next_id += 1
        return value

    def _key(self, kind, source, reference, values):
        key = (kind, source, reference)
        if key in self.keys:
            obj_id, existing = self.keys[key]
            if existing != values:
                raise _Rejected("replay mismatch")
            return obj_id, True
        return None, False

    @staticmethod
    def _amount(value, *, zero=False, signed=False):
        minimum = -MAX_CENTS if signed else int(not zero)
        if type(value) is not int or not minimum <= value <= MAX_CENTS or (signed and value == 0):
            raise _Rejected("amount")
        return value

    def _assigned(self, receivable_id):
        return sum(item["amount"] for item in self.allocations.values()
                   if item["receivable"] == receivable_id) - sum(
            item["amount"] for item in self.releases.values()
            if self.allocations[item["allocation"]]["receivable"] == receivable_id
        )

    def _liability(self, receivable):
        return receivable["amount"] + sum(receivable["adjustments"])

    def _open(self, receivable_id):
        return self._liability(self.receivables[receivable_id]) - self._assigned(receivable_id)

    def _payment_assigned(self, payment_id):
        return sum(item["amount"] for item in self.allocations.values()
                   if item["payment"] == payment_id) - sum(
            item["amount"] for item in self.releases.values()
            if self.allocations[item["allocation"]]["payment"] == payment_id
        )

    def _donation_remaining(self, payment_id):
        payment = self.payments[payment_id]
        return payment["donation"] - sum(
            item["donation"] for item in self.refunds.values() if item["payment"] == payment_id
        )

    def _refund_total(self, payment_id):
        return sum(item["amount"] for item in self.refunds.values() if item["payment"] == payment_id)

    def _credit(self, payment_id):
        payment = self.payments[payment_id]
        return (
            payment["amount"] - payment["donation"] - self._refund_total(payment_id)
            + sum(item["donation"] for item in self.refunds.values() if item["payment"] == payment_id)
            - self._payment_assigned(payment_id)
        )

    def issue_receivable(self, member, amount, reference=None):
        self._amount(amount, zero=True)
        reference = reference or f"r{self.next_id}"
        key_values = (member, amount)
        existing, replay = self._key("receivable", "m", reference, key_values)
        if replay:
            return existing, False
        obj_id = self._id()
        self.receivables[obj_id] = {
            "member": member, "amount": amount, "adjustments": [],
        }
        self.keys[("receivable", "m", reference)] = (obj_id, key_values)
        return obj_id, True

    def adjust(self, receivable_id, delta, reference=None):
        self._amount(delta, signed=True)
        reference = reference or f"a{self.next_id}"
        key_values = (receivable_id, delta)
        existing, replay = self._key("adjustment", "m", reference, key_values)
        if replay:
            return existing, False
        current = self._liability(self.receivables[receivable_id])
        assigned = self._assigned(receivable_id)
        if not assigned <= current + delta <= MAX_CENTS:
            raise _Rejected("adjust")
        obj_id = self._id()
        self.receivables[receivable_id]["adjustments"].append(delta)
        self.keys[("adjustment", "m", reference)] = (obj_id, key_values)
        return obj_id, True

    def payment(self, member, amount, donation=0, reference=None):
        self._amount(amount)
        self._amount(donation, zero=True)
        if donation > amount or (member is None and donation != amount):
            raise _Rejected("donation")
        reference = reference or f"p{self.next_id}"
        key_values = (member, amount, donation)
        existing, replay = self._key("payment", "m", reference, key_values)
        if replay:
            return existing, False
        obj_id = self._id()
        self.payments[obj_id] = {
            "member": member, "amount": amount, "donation": donation,
            "reference": reference,
        }
        self.keys[("payment", "m", reference)] = (obj_id, key_values)
        return obj_id, True

    def allocate(self, payment_id, receivable_id, amount, reference=None):
        self._amount(amount)
        payment = self.payments[payment_id]
        receivable = self.receivables[receivable_id]
        if payment["member"] is None or payment["member"] != receivable["member"]:
            raise _Rejected("member")
        reference = reference or f"l{self.next_id}"
        key_values = (payment_id, receivable_id, amount)
        existing, replay = self._key("allocation", "m", reference, key_values)
        if replay:
            return existing, False
        if amount > min(self._credit(payment_id), self._open(receivable_id)):
            raise _Rejected("capacity")
        obj_id = self._id()
        self.allocations[obj_id] = {
            "payment": payment_id, "receivable": receivable_id, "amount": amount, "releases": [],
        }
        self.keys[("allocation", "m", reference)] = (obj_id, key_values)
        return obj_id, True

    def release(self, allocation_id, amount, source="m", reference=None):
        self._amount(amount)
        if source.startswith("refund:"):
            raise _Rejected("reserved")
        reference = reference or f"rel{self.next_id}"
        key_values = (allocation_id, amount)
        existing, replay = self._key("release", source, reference, key_values)
        if replay:
            return existing, False
        allocation = self.allocations[allocation_id]
        capacity = allocation["amount"] - sum(
            item["amount"] for item in self.releases.values()
            if item["allocation"] == allocation_id
        )
        if amount > capacity:
            raise _Rejected("release")
        obj_id = self._id()
        self.releases[obj_id] = {"allocation": allocation_id, "amount": amount, "refund": None}
        self.keys[("release", source, reference)] = (obj_id, key_values)
        return obj_id, True

    def refund(self, payment_id, amount, donation=0, plan=None, reference=None):
        self._amount(amount)
        self._amount(donation, zero=True)
        if donation > amount:
            raise _Rejected("donation")
        plan = dict(plan or {})
        reference = reference or f"rf{self.next_id}"
        key_values = (payment_id, amount, donation, tuple(sorted(plan.items())))
        existing, replay = self._key("refund", "m", reference, key_values)
        if replay:
            return existing, False
        if donation > self._donation_remaining(payment_id):
            raise _Rejected("donation")
        total = sum(plan.values())
        for allocation_id, value in plan.items():
            self._amount(value)
            allocation = self.allocations.get(allocation_id)
            if allocation is None or allocation["payment"] != payment_id:
                raise _Rejected("foreign")
            releasable = allocation["amount"] - sum(
                item["amount"] for item in self.releases.values()
                if item["allocation"] == allocation_id
            )
            if value > releasable:
                raise _Rejected("release")
        if total > amount - donation or amount - donation > self._credit(payment_id) + total:
            raise _Rejected("refund")
        obj_id = self._id()
        self.refunds[obj_id] = {"payment": payment_id, "amount": amount, "donation": donation}
        for allocation_id, value in plan.items():
            release_id = self._id()
            self.releases[release_id] = {
                "allocation": allocation_id, "amount": value, "refund": obj_id,
            }
        self.keys[("refund", "m", reference)] = (obj_id, key_values)
        return obj_id, True

    def signature(self):
        return repr((
            sorted(self.receivables.items()),
            sorted(self.payments.items()),
            sorted(self.allocations.items()),
            sorted(self.releases.items()),
            sorted(self.refunds.items()),
        ))

    def invariants(self):
        for receivable_id, receivable in self.receivables.items():
            liability = self._liability(receivable)
            assigned = self._assigned(receivable_id)
            assert receivable["amount"] >= 0 and 0 <= liability <= MAX_CENTS
            assert assigned >= 0 and 0 <= assigned <= liability
            for relief in (x for x in self.releases.values()
                           if self.allocations[x["allocation"]]["receivable"] == receivable_id):
                assert relief["amount"] >= 0
        for allocation_id, allocation in self.allocations.items():
            released = sum(x["amount"] for x in self.releases.values()
                           if x["allocation"] == allocation_id)
            assert 0 <= released <= allocation["amount"]
        for payment_id, payment in self.payments.items():
            credit = self._credit(payment_id)
            remaining_donation = self._donation_remaining(payment_id)
            refund_total = self._refund_total(payment_id)
            assigned = self._payment_assigned(payment_id)
            assert 0 <= payment["donation"] <= payment["amount"]
            assert credit >= 0 and credit <= payment["amount"]
            assert remaining_donation >= 0
            assert assigned >= 0
            assert assigned + credit + remaining_donation + refund_total == payment["amount"]
            if payment["member"] is None:
                assert credit == 0 and assigned == 0
        for refund_id, refund in self.refunds.items():
            payment_id = refund["payment"]
            assert 0 <= refund["donation"] <= refund["amount"]
            released = sum(x["amount"] for x in self.releases.values() if x["refund"] == refund_id)
            assert released <= refund["amount"] - refund["donation"]
            assert all(
                self.allocations[x["allocation"]]["payment"] == payment_id
                for x in self.releases.values() if x["refund"] == refund_id
            )


def _model_issue(state, rng, step):
    amount = rng.choice([0, 1, 250, 900, 2000, -1, MAX_CENTS + 1, True])
    state.issue_receivable(
        rng.choice(state.members), amount, reference=f"i{step}-{rng.random()}",
    )


def _model_adjust(state, rng, step):
    receivable_id = rng.choice(list(state.receivables))
    delta = rng.choice([-1500, -200, 200, 800, 0, -MAX_CENTS - 1, MAX_CENTS + 1])
    state.adjust(receivable_id, delta, reference=f"a{step}-{rng.random()}")


def _model_payment(state, rng, step):
    member = rng.choice(list(state.members) + [None])
    amount = rng.choice([0, 1, 300, 1200, 2500, MAX_CENTS + 1])
    donation = rng.choice([0, 100, amount if member is None else 300, amount + 1])
    state.payment(member, amount, donation, reference=f"p{step}-{rng.random()}")


def _model_allocate(state, rng, step):
    payment_id = rng.choice(list(state.payments))
    receivable_id = rng.choice(list(state.receivables))
    amount = rng.choice([0, 1, 100, 700, 2500, MAX_CENTS + 1])
    state.allocate(
        payment_id, receivable_id, amount, reference=f"l{step}-{rng.random()}",
    )


def _model_release(state, rng, step):
    if not state.allocations:
        raise _Rejected("no allocation")
    allocation_id = rng.choice(list(state.allocations))
    amount = rng.choice([0, 1, 50, 500, MAX_CENTS + 1])
    source = "refund:probe" if rng.random() < RESERVED_SOURCE_PROBABILITY else "m"
    state.release(
        allocation_id, amount, source=source, reference=f"r{step}-{rng.random()}",
    )


def _model_refund(state, rng, step):
    payment_id = rng.choice(list(state.payments))
    amount = rng.choice([0, 1, 100, 600, 2000, MAX_CENTS + 1])
    donation = rng.choice([0, 50, 200, amount + 1])
    plan = {}
    if state.allocations and rng.random() < PLAN_PROBABILITY:
        allocation_id = rng.choice(list(state.allocations))
        plan = {allocation_id: rng.choice([1, 50, 400])}
    state.refund(payment_id, amount, donation, plan, reference=f"rf{step}-{rng.random()}")


def _model_replay(state, rng, step):
    payment_id = rng.choice(list(state.payments))
    payment = state.payments[payment_id]
    repeated_id, created = state.payment(
        payment["member"], payment["amount"], payment["donation"],
        reference=payment["reference"],
    )
    if repeated_id != payment_id or created:
        raise _Rejected("replay changed state")
    if rng.random() < REPLAY_CHANGE_PROBABILITY and payment["amount"] < MAX_CENTS:
        changed_before = state.signature()
        try:
            state.payment(
                payment["member"], payment["amount"] + 1, payment["donation"],
                reference=payment["reference"],
            )
        except _Rejected:
            assert state.signature() == changed_before
        else:
            raise _Rejected("changed replay accepted")


def _model_wrong(state, rng, step):
    pairs = [
        (payment_id, receivable_id)
        for payment_id, payment in state.payments.items()
        for receivable_id, receivable in state.receivables.items()
        if payment["member"] is None
        or payment["member"] != receivable["member"]
    ]
    if not pairs:
        raise _Rejected("no wrong-member pair")
    payment_id, receivable_id = rng.choice(pairs)
    state.allocate(
        payment_id, receivable_id, 1, reference=f"w{step}-{rng.random()}",
    )


_MODEL_ACTIONS = {
    "issue": _model_issue,
    "adjust": _model_adjust,
    "payment": _model_payment,
    "allocate": _model_allocate,
    "release": _model_release,
    "refund": _model_refund,
    "replay": _model_replay,
    "wrong": _model_wrong,
}


def _model_sequence(rng):
    state = _ModelLedger(rng)
    counts = {"accepted": 0, "rejected": 0}
    categories = {}
    first, second = state.members
    state.issue_receivable(first, rng.choice([0, 1, 500, 1200, 3000]))
    initial_amount = rng.choice([1, 500, 1500, 2500])
    state.payment(first, initial_amount, min(rng.choice([0, 200, 500]), initial_amount))
    state.issue_receivable(second, rng.choice([100, 800]))
    state.payment(second, rng.choice([100, 900, 1500]))
    operations = rng.randint(*MODEL_SEQUENCE_OPS)
    for step in range(operations):
        action = rng.choice(list(_MODEL_ACTIONS))
        entry = categories.setdefault(action, {"operations": 0, "accepted": 0, "rejected": 0})
        entry["operations"] += 1
        before = state.signature()
        try:
            _MODEL_ACTIONS[action](state, rng, step)
            counts["accepted"] += 1
            entry["accepted"] += 1
        except _Rejected:
            counts["rejected"] += 1
            entry["rejected"] += 1
            assert state.signature() == before
        state.invariants()
    return counts, categories


def test_reference_model_thousands_of_sequences_and_rollbacks():
    total_sequences = 0
    accepted = rejected = 0
    category_counts = {
        action: {"operations": 0, "accepted": 0, "rejected": 0}
        for action in MODEL_ACTIONS
    }
    for seed in MODEL_SEEDS:
        rng = random.Random(seed)
        for _ in range(MODEL_SEQUENCES_PER_SEED):
            counts, categories = _model_sequence(rng)
            total_sequences += 1
            accepted += counts["accepted"]
            rejected += counts["rejected"]
            for key, values in categories.items():
                for field in ("operations", "accepted", "rejected"):
                    category_counts[key][field] += values[field]
    assert total_sequences == MODEL_EXPECTED_SEQUENCES
    assert accepted == MODEL_EXPECTED_ACCEPTED
    assert rejected == MODEL_EXPECTED_REJECTED
    assert accepted + rejected == MODEL_EXPECTED_OPERATIONS
    actual_by_action = {
        action: (
            values["operations"], values["accepted"], values["rejected"],
        ) for action, values in category_counts.items()
    }
    assert actual_by_action == MODEL_EXPECTED_BY_ACTION
    success_rates = {
        action: Fraction(values["accepted"], values["operations"])
        for action, values in category_counts.items()
    }
    assert success_rates == MODEL_EXPECTED_SUCCESS_RATES
    assert success_rates["wrong"] == 0 and success_rates["replay"] == 1
    assert all(values["operations"] > 0 for values in category_counts.values())


def _raw_receivable_open(receivable):
    adjustments = sum(ReceivableAdjustment.objects.filter(
        receivable=receivable,
    ).values_list("delta_cents", flat=True))
    allocations = sum(Allocation.objects.filter(
        receivable=receivable,
    ).values_list("amount_cents", flat=True))
    releases = sum(AllocationRelease.objects.filter(
        allocation__receivable=receivable,
    ).values_list("amount_cents", flat=True))
    return receivable.amount_cents + adjustments - allocations + releases


def _raw_payment_credit(payment):
    refunds = list(Refund.objects.filter(payment=payment).values_list(
        "amount_cents", "donation_cents",
    ))
    allocations = sum(Allocation.objects.filter(
        payment=payment,
    ).values_list("amount_cents", flat=True))
    releases = sum(AllocationRelease.objects.filter(
        allocation__payment=payment,
    ).values_list("amount_cents", flat=True))
    return (
        payment.amount_cents - payment.donation_cents
        - sum(row[0] for row in refunds) + sum(row[1] for row in refunds)
        - allocations + releases
    )


def _db_fingerprint():
    return (
        list(Receivable.objects.order_by("pk").values_list(
            "pk", "member_id", "amount_cents", "source", "reference",
        )),
        list(ReceivableAdjustment.objects.order_by("pk").values_list(
            "pk", "receivable_id", "delta_cents", "source", "reference",
        )),
        list(Payment.objects.order_by("pk").values_list(
            "pk", "member_id", "amount_cents", "donation_cents", "source", "reference",
        )),
        list(Allocation.objects.order_by("pk").values_list(
            "pk", "payment_id", "receivable_id", "amount_cents", "source", "reference",
        )),
        list(AllocationRelease.objects.order_by("pk").values_list(
            "pk", "allocation_id", "refund_id", "amount_cents", "source", "reference",
        )),
        list(Refund.objects.order_by("pk").values_list(
            "pk", "payment_id", "amount_cents", "donation_cents", "kind", "source", "reference",
        )),
        list(PaymentMemberCorrection.objects.order_by("pk").values_list(
            "pk", "payment_id", "previous_member_id", "target_member_id", "reference",
        )),
    )


class _PgOracle:
    """Independent expected ledger state entered from operation inputs."""

    def __init__(self):
        self.receivables = {}
        self.adjustments = {}
        self.payments = {}
        self.allocations = {}
        self.releases = []
        self.refunds = {}

    def add_receivable(self, obj, member, amount, reference):
        self.receivables[obj.pk] = {
            "member_id": member.pk, "amount_cents": amount,
            "source": "seq", "reference": reference,
        }

    def add_adjustment(self, obj, receivable_id, delta):
        self.adjustments[obj.pk] = {
            "receivable_id": receivable_id, "delta_cents": delta,
            "source": "seq", "reference": obj.reference,
        }

    def add_payment(self, obj, member, amount, donation, reference):
        self.payments[obj.pk] = {
            "member_id": member.pk if member else None, "amount_cents": amount,
            "donation_cents": donation, "source": "seq", "reference": reference,
            "method": "bank",
        }

    def add_allocation(self, obj, payment_id, receivable_id, amount):
        self.allocations[obj.pk] = {
            "payment_id": payment_id, "receivable_id": receivable_id,
            "amount_cents": amount, "source": "seq", "reference": obj.reference,
        }

    def add_release(self, allocation_id, refund_id, amount, source, reference):
        self.releases.append((allocation_id, refund_id, amount, source, reference))

    def add_refund(self, obj, payment_id, amount, donation):
        self.refunds[obj.pk] = {
            "payment_id": payment_id, "amount_cents": amount,
            "donation_cents": donation, "source": "seq", "reference": obj.reference,
            "kind": obj.kind,
        }

    def _allocated(self, payment_id):
        allocated = sum(
            row["amount_cents"] for row in self.allocations.values()
            if row["payment_id"] == payment_id
        )
        released = sum(
            row[2] for row in self.releases
            if self.allocations.get(row[0], {}).get("payment_id") == payment_id
        )
        return allocated - released

    def _assigned(self, receivable_id):
        assigned = sum(
            row["amount_cents"] for row in self.allocations.values()
            if row["receivable_id"] == receivable_id
        )
        released = sum(
            row[2] for row in self.releases
            if self.allocations.get(row[0], {}).get("receivable_id") == receivable_id
        )
        return assigned - released

    def receivable_liability(self, receivable_id):
        return self.receivables[receivable_id]["amount_cents"] + sum(
            row["delta_cents"] for row in self.adjustments.values()
            if row["receivable_id"] == receivable_id
        )

    def receivable_open(self, receivable_id):
        return self.receivable_liability(receivable_id) - self._assigned(receivable_id)

    def _refund_totals(self, payment_id):
        refunds = [row for row in self.refunds.values() if row["payment_id"] == payment_id]
        return (
            sum(row["amount_cents"] for row in refunds),
            sum(row["donation_cents"] for row in refunds),
        )

    def payment_credit(self, payment_id):
        payment = self.payments[payment_id]
        refund_total, donation_refunded = self._refund_totals(payment_id)
        return (
            payment["amount_cents"] - payment["donation_cents"]
            - refund_total + donation_refunded
            - self._allocated(payment_id)
        )

    def payment_donation_remaining(self, payment_id):
        _refund_total, donation_refunded = self._refund_totals(payment_id)
        return self.payments[payment_id]["donation_cents"] - donation_refunded

    def payment_refund_total(self, payment_id):
        refund_total, _donation_refunded = self._refund_totals(payment_id)
        return refund_total


def _assert_db_invariants(members, oracle=None):
    member_ids = [member.pk for member in members]
    db_receivables = {
        pk: {
            "member_id": member_id, "amount_cents": amount_cents,
            "source": source, "reference": reference,
        }
        for pk, member_id, amount_cents, source, reference in Receivable.objects.filter(
            member_id__in=member_ids,
        ).order_by("pk").values_list("pk", "member_id", "amount_cents", "source", "reference")
    }
    db_adjustments = {
        pk: {
            "receivable_id": receivable_id, "delta_cents": delta_cents,
            "source": source, "reference": reference,
        }
        for pk, receivable_id, delta_cents, source, reference in ReceivableAdjustment.objects.filter(
            receivable_id__in=db_receivables,
        ).order_by("pk").values_list("pk", "receivable_id", "delta_cents", "source", "reference")
    }
    db_payments = {
        pk: {
            "member_id": member_id, "amount_cents": amount_cents,
            "donation_cents": donation_cents, "source": source,
            "reference": reference, "method": method,
        }
        for pk, member_id, amount_cents, donation_cents, source, reference, method in Payment.objects.filter(
            member_id__in=member_ids,
        ).order_by("pk").values_list(
            "pk", "member_id", "amount_cents", "donation_cents", "source", "reference", "method",
        )
    }
    db_allocations = {
        pk: {
            "payment_id": payment_id, "receivable_id": receivable_id,
            "amount_cents": amount_cents, "source": source, "reference": reference,
        }
        for pk, payment_id, receivable_id, amount_cents, source, reference in Allocation.objects.filter(
            payment_id__in=db_payments,
        ).order_by("pk").values_list(
            "pk", "payment_id", "receivable_id", "amount_cents", "source", "reference",
        )
    }
    db_releases = sorted(AllocationRelease.objects.filter(
        allocation_id__in=db_allocations,
    ).values_list("allocation_id", "refund_id", "amount_cents", "source", "reference"))
    db_refunds = {
        pk: {
            "payment_id": payment_id, "amount_cents": amount_cents,
            "donation_cents": donation_cents, "source": source,
            "reference": reference, "kind": kind,
        }
        for pk, payment_id, amount_cents, donation_cents, source, reference, kind in Refund.objects.filter(
            payment_id__in=db_payments,
        ).order_by("pk").values_list(
            "pk", "payment_id", "amount_cents", "donation_cents", "source", "reference", "kind",
        )
    }
    if oracle is not None:
        assert db_receivables == oracle.receivables
        assert db_adjustments == oracle.adjustments
        assert db_payments == oracle.payments
        assert db_allocations == oracle.allocations
        assert db_releases == sorted(oracle.releases)
        assert db_refunds == oracle.refunds
    for receivable_id, receivable in db_receivables.items():
        adjustments = sum(
            row["delta_cents"] for row in db_adjustments.values()
            if row["receivable_id"] == receivable_id
        )
        assigned = sum(
            row["amount_cents"] for row in db_allocations.values()
            if row["receivable_id"] == receivable_id
        ) - sum(
            row[2] for row in db_releases
            if db_allocations.get(row[0], {}).get("receivable_id") == receivable_id
        )
        liability = receivable["amount_cents"] + adjustments
        open_cents = liability - assigned
        assert 0 <= liability <= MAX_CENTS
        assert open_cents >= 0
        assert assigned >= 0
        if oracle is not None:
            assert oracle.receivable_open(receivable_id) == open_cents
    for payment_id, payment in db_payments.items():
        refund_total = sum(
            row["amount_cents"] for row in db_refunds.values() if row["payment_id"] == payment_id
        )
        donation_refunded = sum(
            row["donation_cents"] for row in db_refunds.values() if row["payment_id"] == payment_id
        )
        effective_allocations = sum(
            row["amount_cents"] for row in db_allocations.values() if row["payment_id"] == payment_id
        ) - sum(
            row[2] for row in db_releases
            if db_allocations.get(row[0], {}).get("payment_id") == payment_id
        )
        credit = (
            payment["amount_cents"] - payment["donation_cents"] - refund_total
            + donation_refunded - effective_allocations
        )
        remaining_donation = payment["donation_cents"] - donation_refunded
        assert 0 <= payment["donation_cents"] <= payment["amount_cents"]
        assert 0 <= credit <= payment["amount_cents"]
        assert effective_allocations >= 0 and remaining_donation >= 0
        if oracle is not None:
            assert oracle.payment_credit(payment_id) == credit
            assert oracle.payment_donation_remaining(payment_id) == remaining_donation
            assert oracle.payment_refund_total(payment_id) == refund_total
    if oracle is not None:
        outstanding = sum(oracle.receivable_open(rid) for rid in oracle.receivables)
        credit_total = sum(oracle.payment_credit(pid) for pid in oracle.payments)
        db_outstanding = sum(
            receivable["amount_cents"]
            + sum(row["delta_cents"] for row in db_adjustments.values()
                  if row["receivable_id"] == receivable_id)
            - sum(row["amount_cents"] for row in db_allocations.values()
                  if row["receivable_id"] == receivable_id)
            + sum(row[2] for row in db_releases
                  if db_allocations.get(row[0], {}).get("receivable_id") == receivable_id)
            for receivable_id, receivable in db_receivables.items()
        )
        db_credit = sum(
            payment["amount_cents"] - payment["donation_cents"]
            - sum(row["amount_cents"] for row in db_refunds.values() if row["payment_id"] == payment_id)
            + sum(row["donation_cents"] for row in db_refunds.values() if row["payment_id"] == payment_id)
            - sum(row["amount_cents"] for row in db_allocations.values() if row["payment_id"] == payment_id)
            + sum(row[2] for row in db_releases
                  if db_allocations.get(row[0], {}).get("payment_id") == payment_id)
            for payment_id, payment in db_payments.items()
        )
        assert outstanding == db_outstanding and credit_total == db_credit


class _PgSequence:
    def __init__(self, seed, sequence_index):
        self.rng = random.Random(seed * 1_000 + sequence_index)
        self.actor = User.objects.create_user(
            f"seq-{seed}-{sequence_index}@example.invalid",
            password="Synthetic sequence passphrase!",
        )
        self.first = Member.objects.create(
            member_number=f"SEQ-{seed}-{sequence_index}-A",
            given_names="Folge", family_name="Eins",
        )
        self.second = Member.objects.create(
            member_number=f"SEQ-{seed}-{sequence_index}-B",
            given_names="Folge", family_name="Zwei",
        )
        self.members = [self.first, self.second]
        self.today = timezone.localdate()
        self.prefix = f"seq-{seed}-{sequence_index}"
        self.claims = []
        self.payments = []
        self.allocations = []
        self.refunds = []
        self.replay_calls = []
        self.oracle = _PgOracle()
        self.operations = self.accepted = self.rejected = self.guard_rejected = 0
        self.stats = {
            action: {
                "operations": 0, "accepted": 0, "service_rejected": 0, "guard_rejected": 0,
            }
            for action in MODEL_ACTIONS
        }

    def _create_claim(self, member, amount, reference):
        created = ledger.issue_receivable(
            member=member, source="seq", reference=reference, amount_cents=amount,
            description="Sequenzforderung", due_on=self.today, actor=self.actor,
        )
        self.oracle.add_receivable(created, member, amount, reference)
        return created

    def _create_receipt(self, member, amount, donation, reference):
        created = ledger.record_manual_payment(
            member=member, source="seq", reference=reference, amount_cents=amount,
            donation_cents=donation, method="bank", reason="Sequenzbeleg",
            actor=self.actor, details=ledger.ReceiptDetails(received_on=self.today),
        )
        self.oracle.add_payment(created, member, amount, donation, reference)
        return created

    def _issue(self, step):
        amount = self.rng.choice([0, 1, 250, 800, -1, MAX_CENTS + 1])
        member = self.rng.choice(self.members)
        reference = f"{self.prefix}-issue-{step}"
        created = self._create_claim(member, amount, reference)
        if amount >= 0 and amount <= MAX_CENTS:
            self.claims.append(created)
            self.replay_calls.append(("issue", created.pk, lambda member=member, amount=amount, reference=reference: ledger.issue_receivable(
                member=member, source="seq", reference=reference, amount_cents=amount,
                description="Sequenzforderung", due_on=self.today, actor=self.actor,
            ).pk))

    def _adjust(self, step):
        target = self.rng.choice(self.claims)
        delta = self.rng.choice([-200, 100, 500, 0, MAX_CENTS + 1])
        reference = f"{self.prefix}-adj-{step}"
        adjusted = ledger.adjust_receivable(
            receivable=target, source="seq", reference=reference,
            delta_cents=delta, reason="Sequenzkorrektur", actor=self.actor,
        )
        self.oracle.add_adjustment(adjusted, target.pk, delta)
        self.replay_calls.append(("adjust", adjusted.pk, lambda target=target, reference=reference, delta=delta: ledger.adjust_receivable(
            receivable=target, source="seq", reference=reference,
            delta_cents=delta, reason="Sequenzkorrektur", actor=self.actor,
        ).pk))

    def _payment(self, step):
        member = self.rng.choice(self.members)
        amount = self.rng.choice([0, 1, 300, 1100, MAX_CENTS + 1])
        donation = self.rng.choice([0, 50, amount + 1 if amount <= MAX_CENTS else 1])
        reference = f"{self.prefix}-pay-{step}"
        created = self._create_receipt(member, amount, donation, reference)
        if 0 < amount <= MAX_CENTS and 0 <= donation <= amount:
            self.payments.append(created)
            self.replay_calls.append(("payment", created.pk, lambda member=member, amount=amount, donation=donation, reference=reference: self._create_receipt(
                member, amount, donation, reference,
            ).pk))

    def _allocate(self, step):
        pay = self.rng.choice(self.payments)
        claim = self.rng.choice(self.claims)
        amount = self.rng.choice([0, 1, 100, 700, MAX_CENTS + 1])
        reference = f"{self.prefix}-alloc-{step}"
        allocated = ledger.allocate(
            payment=pay, receivable=claim, source="seq",
            reference=reference, amount_cents=amount,
            reason="Sequenzzuordnung", actor=self.actor,
        )
        self.oracle.add_allocation(allocated, pay.pk, claim.pk, amount)
        self.allocations.append(allocated)
        self.replay_calls.append(("allocate", allocated.pk, lambda pay=pay, claim=claim, reference=reference, amount=amount: ledger.allocate(
            payment=pay, receivable=claim, source="seq", reference=reference,
            amount_cents=amount, reason="Sequenzzuordnung", actor=self.actor,
        ).pk))

    def _wrong(self, step):
        pay = self.rng.choice(self.payments)
        candidates = [
            claim for claim in self.claims
            if pay.member_id is None or claim.member_id != pay.member_id
        ]
        if not candidates:
            raise _Precondition("Keine Fremdforderung")
        ledger.allocate(
            payment=pay, receivable=self.rng.choice(candidates), source="seq",
            reference=f"{self.prefix}-wrong-{step}", amount_cents=1,
            reason="Fremdzuordnung", actor=self.actor,
        )

    def _release(self, step):
        if not self.allocations:
            raise _Precondition("Keine Zuordnung")
        allocation = self.rng.choice(self.allocations)
        amount = self.rng.choice([0, 1, 50, 500, MAX_CENTS + 1])
        reference = f"{self.prefix}-release-{step}"
        released = ledger.release(
            allocation=allocation, source="seq",
            reference=reference, amount_cents=amount,
            reason="Sequenzrücknahme", actor=self.actor,
        )
        self.oracle.add_release(allocation.pk, None, amount, "seq", reference)
        self.replay_calls.append(("release", released.pk, lambda allocation=allocation, reference=reference, amount=amount: ledger.release(
            allocation=allocation, source="seq", reference=reference,
            amount_cents=amount, reason="Sequenzrücknahme", actor=self.actor,
        ).pk))

    def _refund(self, step):
        pay = self.rng.choice(self.payments)
        amount = self.rng.choice([0, 1, 100, 600, MAX_CENTS + 1])
        donation = self.rng.choice([0, 50, amount + 1 if amount <= MAX_CENTS else 1])
        plan = {}
        owned = [item for item in self.allocations if item.payment_id == pay.pk]
        if owned and self.rng.random() < PG_PLAN_PROBABILITY:
            plan = {self.rng.choice(owned).pk: 1}
        reference = f"{self.prefix}-refund-{step}"
        kind = self.rng.choice(["refund", "reversal"])
        created = ledger.record_refund(
            payment=pay, source="seq", reference=reference,
            amount_cents=amount, donation_cents=donation, kind=kind,
            reason="Sequenzerstattung", actor=self.actor, releases=plan,
            occurred_on=self.today,
        )
        self.oracle.add_refund(created, pay.pk, amount, donation)
        for allocation_id, value in plan.items():
            self.oracle.add_release(
                allocation_id, created.pk, value, f"refund:{created.pk}", str(allocation_id),
            )
        self.refunds.append(created)
        self.replay_calls.append(("refund", created.pk, lambda pay=pay, reference=reference, amount=amount, donation=donation, kind=kind, plan=plan: ledger.record_refund(
            payment=pay, source="seq", reference=reference,
            amount_cents=amount, donation_cents=donation, kind=kind,
            reason="Sequenzerstattung", actor=self.actor, releases=plan,
            occurred_on=self.today,
        ).pk))

    def _replay(self, step):
        del step
        if not self.replay_calls:
            raise _Precondition("Keine Wiederholung verfügbar")
        _kind, expected_pk, call = self.rng.choice(self.replay_calls)
        before = _db_fingerprint()
        assert call() == expected_pk
        assert _db_fingerprint() == before

    def _record_unchanged(self, before_fingerprint):
        assert _db_fingerprint() == before_fingerprint
        _assert_db_invariants(self.members, self.oracle)

    def _record_service_rejected(self, before_fingerprint, entry):
        self.rejected += 1
        entry["service_rejected"] += 1
        self._record_unchanged(before_fingerprint)

    def _record_guard_rejected(self, before_fingerprint, entry):
        self.guard_rejected += 1
        entry["guard_rejected"] += 1
        self._record_unchanged(before_fingerprint)

    def run(self):
        self.claims.append(self._create_claim(
            self.first, self.rng.choice([500, 1200]), f"{self.prefix}-claim-0",
        ))
        self.payments.append(self._create_receipt(
            self.first, self.rng.choice([1000, 1800]), self.rng.choice([0, 200]),
            f"{self.prefix}-pay-0",
        ))
        self.claims.append(self._create_claim(
            self.second, self.rng.choice([300, 900]), f"{self.prefix}-claim-1",
        ))
        self.payments.append(self._create_receipt(
            self.second, self.rng.choice([400, 1000]), 0, f"{self.prefix}-pay-1",
        ))
        actions = {
            "issue": self._issue, "adjust": self._adjust, "payment": self._payment,
            "allocate": self._allocate, "wrong": self._wrong, "release": self._release,
            "refund": self._refund, "replay": self._replay,
        }
        _assert_db_invariants(self.members, self.oracle)
        steps = self.rng.randint(*POSTGRES_SEQUENCE_OPS)
        for step in range(steps):
            action = self.rng.choice(list(MODEL_ACTIONS))
            entry = self.stats[action]
            entry["operations"] += 1
            self.operations += 1
            before = _db_fingerprint()
            try:
                actions[action](step)
                self.accepted += 1
                entry["accepted"] += 1
                _assert_db_invariants(self.members, self.oracle)
            except _Precondition:
                self._record_guard_rejected(before, entry)
            except ValidationError:
                self._record_service_rejected(before, entry)
        _assert_db_invariants(self.members, self.oracle)
        assert finance_integrity.scan() == {}
        return self.operations, self.accepted, self.rejected, self.guard_rejected, self.stats


class _RollbackSequence(Exception):
    pass


def _empty_pg_stats():
    return {
        "operations": 0, "accepted": 0, "service_rejected": 0, "guard_rejected": 0,
        "by_action": {
            action: {
                "operations": 0, "accepted": 0, "service_rejected": 0, "guard_rejected": 0,
            }
            for action in MODEL_ACTIONS
        },
    }


def _add_pg_stats(target, result):
    operations, accepted, rejected, guard_rejected, stats = result
    target["operations"] += operations
    target["accepted"] += accepted
    target["service_rejected"] += rejected
    target["guard_rejected"] += guard_rejected
    for action, values in stats.items():
        for field in ("operations", "accepted", "service_rejected", "guard_rejected"):
            target["by_action"][action][field] += values[field]


def test_postgres_service_sequences_with_rollback_and_invariants():
    total_stats = _empty_pg_stats()
    for seed in POSTGRES_SEEDS:
        seed_stats = _empty_pg_stats()
        for sequence_index in range(POSTGRES_SEQUENCES_PER_SEED):
            before_sequence = _db_fingerprint()
            try:
                with transaction.atomic():
                    result = _PgSequence(seed, sequence_index).run()
                    _add_pg_stats(seed_stats, result)
                    raise _RollbackSequence
            except _RollbackSequence:
                pass
            assert _db_fingerprint() == before_sequence
            assert not User.objects.filter(
                email=f"seq-{seed}-{sequence_index}@example.invalid",
            ).exists()
            assert not Member.objects.filter(
                member_number__startswith=f"SEQ-{seed}-{sequence_index}-",
            ).exists()
        assert (
            seed_stats["operations"], seed_stats["accepted"],
            seed_stats["service_rejected"], seed_stats["guard_rejected"],
        ) == PG_EXPECTED_BY_SEED[seed]
        assert {
            action: (
                values["operations"], values["accepted"],
                values["service_rejected"], values["guard_rejected"],
            ) for action, values in seed_stats["by_action"].items()
        } == PG_EXPECTED_BY_SEED_ACTION[seed]
        _add_pg_stats(total_stats, (
            seed_stats["operations"], seed_stats["accepted"],
            seed_stats["service_rejected"], seed_stats["guard_rejected"],
            seed_stats["by_action"],
        ))
    actual_total = (
        total_stats["operations"], total_stats["accepted"],
        total_stats["service_rejected"], total_stats["guard_rejected"],
    )
    assert actual_total == PG_EXPECTED_TOTAL
    assert {
        action: (
            values["operations"], values["accepted"],
            values["service_rejected"], values["guard_rejected"],
        ) for action, values in total_stats["by_action"].items()
    } == PG_EXPECTED_BY_ACTION
    success_rates = {
        action: Fraction(values["accepted"], values["operations"])
        for action, values in total_stats["by_action"].items()
    }
    assert success_rates == PG_EXPECTED_SUCCESS_RATES
    accepted_ops, service_rejected, guard_rejected = (
        total_stats["accepted"], total_stats["service_rejected"],
        total_stats["guard_rejected"],
    )
    assert accepted_ops + service_rejected + guard_rejected == total_stats["operations"]
    assert service_rejected > accepted_ops
    assert service_rejected * 2 > total_stats["operations"]
    assert service_rejected > guard_rejected


def test_postgres_boundary_amounts_and_year_rollover():
    actor = User.objects.create_user(
        "seq-boundary@example.invalid", password="Synthetic boundary passphrase!",
    )
    member = Member.objects.create(
        member_number="BOUND-1", given_names="Grenze", family_name="Betrag",
    )
    other = Member.objects.create(
        member_number="BOUND-2", given_names="Grenze", family_name="Fremd",
    )
    today = timezone.localdate()
    for bad in (-1, 0, True, 1.5, MAX_CENTS + 1):
        before = _db_fingerprint()
        with pytest.raises(ValidationError):
            ledger.record_manual_payment(
                member=member, source="boundary", reference=f"bad-payment-{bad}",
                amount_cents=bad, method="cash", reason="Ungültig", actor=actor,
            )
        assert _db_fingerprint() == before
    zero_claim = ledger.issue_receivable(
        member=member, source="boundary", reference="zero", amount_cents=0,
        description="Nullforderung", due_on=date(today.year, 12, 31), actor=actor,
    )
    foreign_claim = ledger.issue_receivable(
        member=other, source="boundary", reference="foreign", amount_cents=1,
        description="Fremdforderung", due_on=today, actor=actor,
    )
    one_claim = ledger.issue_receivable(
        member=member, source="boundary", reference="one", amount_cents=1,
        description="Ein-Cent-Forderung", due_on=date(today.year + 1, 1, 1), actor=actor,
    )
    max_claim = ledger.issue_receivable(
        member=member, source="boundary", reference="max", amount_cents=MAX_CENTS,
        description="Maximalforderung", due_on=date(today.year, 12, 31), actor=actor,
    )
    for bad in (-1, MAX_CENTS + 1, True):
        before = _db_fingerprint()
        with pytest.raises(ValidationError):
            ledger.issue_receivable(
                member=member, source="boundary", reference=f"bad-claim-{bad}",
                amount_cents=bad, description="Ungültig", due_on=today, actor=actor,
            )
        assert _db_fingerprint() == before
    one_payment = ledger.record_manual_payment(
        member=member, source="boundary", reference="one-payment", amount_cents=1,
        method="cash", reason="Ein Cent", actor=actor,
        details=ledger.ReceiptDetails(received_on=date(today.year - 1, 12, 31)),
    )
    for bad in (0, -1, MAX_CENTS + 1, True):
        before = _db_fingerprint()
        with pytest.raises(ValidationError):
            ledger.allocate(
                payment=one_payment, receivable=one_claim, source="boundary",
                reference=f"bad-alloc-{bad}", amount_cents=bad, reason="Ungültig", actor=actor,
            )
        assert _db_fingerprint() == before
    allocation = ledger.allocate(
        payment=one_payment, receivable=one_claim, source="boundary", reference="one-alloc",
        amount_cents=1, reason="Ein Cent", actor=actor,
    )
    with pytest.raises(ValidationError):
        ledger.allocate(
            payment=one_payment, receivable=foreign_claim, source="boundary",
            reference="foreign-alloc", amount_cents=1, reason="Fremd", actor=actor,
        )
    with pytest.raises(ValidationError):
        ledger.release(
            allocation=allocation, source="boundary", reference="over-release",
            amount_cents=2, reason="Überrücknahme", actor=actor,
        )
    release = ledger.release(
        allocation=allocation, source="boundary", reference="one-release",
        amount_cents=1, reason="Rücknahme", actor=actor,
    )
    with pytest.raises(ValidationError):
        ledger.record_refund(
            payment=one_payment, source="boundary", reference="too-early-refund",
            amount_cents=1, kind="refund", reason="Datum", actor=actor,
            occurred_on=date(today.year - 1, 12, 30),
        )
    refund = ledger.record_refund(
        payment=one_payment, source="boundary", reference="same-day-refund",
        amount_cents=1, kind="refund", reason="Datum", actor=actor,
        occurred_on=date(today.year - 1, 12, 31),
    )
    assert (zero_claim.amount_cents, one_claim.amount_cents, max_claim.amount_cents) == (
        0, 1, MAX_CENTS,
    )
    assert _raw_receivable_open(zero_claim) == 0
    assert _raw_receivable_open(one_claim) == 1
    assert _raw_receivable_open(max_claim) == MAX_CENTS
    assert _raw_payment_credit(one_payment) == 0
    assert refund.donation_cents == 0
    assert release.amount_cents == 1
    assert finance_integrity.scan() == {}

def _cashbook_fingerprint():
    return (
        list(CashAccount.objects.order_by("pk").values_list(
            "pk", "opening_on", "opening_cents", "is_active", "revision",
        )),
        list(CashEntry.objects.order_by("pk").values_list(
            "pk", "account_id", "booking_date", "amount_cents", "direction", "category",
            "voucher_number", "payment_id", "refund_id", "reversal_of_id", "corrects_id",
            "reason", "submission_id",
        )),
        list(CashTransfer.objects.order_by("pk").values_list(
            "pk", "from_account_id", "to_account_id", "booking_date", "amount_cents",
            "reversal_of_id", "submission_id",
        )),
        list(CashPeriodEvent.objects.order_by("pk").values_list(
            "pk", "account_id", "year", "kind", "balance_cents", "reopens_id", "submission_id",
        )),
        list(CashReconciliation.objects.order_by("pk").values_list(
            "pk", "account_id", "as_of_date", "book_balance_cents", "actual_balance_cents",
            "difference_cents", "submission_id",
        )),
        list(CashAudit.objects.order_by("pk").values_list("pk", "action", "account_id")),
    )


def test_postgres_cashbook_float_cent_boundaries_and_year_rollover(monkeypatch):
    today = date(2027, 1, 2)
    monkeypatch.setattr(timezone, "localdate", lambda *args, **kwargs: today)
    actor, client = account("seq-cashbook-boundary", PermissionCode.PAYMENTS_MANAGE)
    request = request_for(actor, client)
    bank = cashbook_services.create_account(request, cashbook_services.AccountData(
        name="Sequenzbank", kind="bank", description="Synthetisch",
        opening_on=date(2026, 12, 31), opening_cents=CASH_OPENING_CENTS,
        opening_reference="Synthetischer Nachweis", submission_id=uuid4(),
    ))
    cash = cashbook_services.create_account(request, cashbook_services.AccountData(
        name="Sequenzkasse", kind="cash", description="Synthetisch",
        opening_on=date(2026, 12, 31), opening_cents=0,
        opening_reference="Synthetischer Nachweis", submission_id=uuid4(),
    ))
    for bad in (0, -1, True, 1.5, Decimal("1.00"), MAX_CENTS + 1):
        before = _cashbook_fingerprint()
        with pytest.raises(ValidationError):
            cashbook_services.book_entry(request, bank, cashbook_services.EntryData(
                booking_date=date(2026, 12, 31), amount_cents=bad, direction="in",
                category="income", purpose="Ungültiger Betrag", submission_id=uuid4(),
            ))
        assert _cashbook_fingerprint() == before
    for bad in (1.5, True, Decimal("0.10")):
        before = _cashbook_fingerprint()
        with pytest.raises(ValidationError):
            cashbook_services.create_account(request, cashbook_services.AccountData(
                name=f"Ungültig {bad}", kind="cash", description="",
                opening_on=date(2026, 12, 31), opening_cents=bad,
                opening_reference="Synthetischer Nachweis", submission_id=uuid4(),
            ))
        assert _cashbook_fingerprint() == before
    first = cashbook_services.book_entry(request, bank, cashbook_services.EntryData(
        booking_date=date(2026, 12, 31), amount_cents=CASH_YEAR_END_INCOME_CENTS,
        direction="in", category="income", purpose="Jahresende", submission_id=uuid4(),
    ))
    closing_2026 = cashbook_selectors.close_preview(bank, 2026)
    assert closing_2026["closing_cents"] == CASH_CLOSING_2026_CENTS
    close_event_2026 = cashbook_services.close_period(
        request, bank, cashbook_services.PeriodData(
            year=2026, reason="Abschluss 2026", submission_id=uuid4(),
            preview_token=closing_2026["token"],
            expected_balance_cents=closing_2026["closing_cents"],
        ),
    )
    before = _cashbook_fingerprint()
    with pytest.raises(ValidationError):
        cashbook_services.book_entry(request, bank, cashbook_services.EntryData(
            booking_date=date(2026, 12, 31), amount_cents=1, direction="in",
            category="income", purpose="Gesperrtes Vorjahr", submission_id=uuid4(),
        ))
    assert _cashbook_fingerprint() == before
    cashbook_services.book_entry(request, bank, cashbook_services.EntryData(
        booking_date=date(2027, 1, 1), amount_cents=CASH_NEW_YEAR_EXPENSE_CENTS,
        direction="out", category="expense", purpose="Neujahr", submission_id=uuid4(),
    ))
    transfer = cashbook_services.create_transfer(request, cashbook_services.TransferData(
        from_account=bank, to_account=cash, booking_date=date(2027, 1, 1),
        amount_cents=CASH_TRANSFER_CENTS, reference="Jahreswechsel", purpose="Umbuchung",
        submission_id=uuid4(),
    ))
    assert cashbook_selectors.account_balance(bank) == CASH_CLOSING_2027_CENTS
    assert cashbook_selectors.account_balance(cash) == CASH_TRANSFER_CENTS
    reconciliation = cashbook_services.record_reconciliation(
        request, bank, cashbook_services.ReconciliationData(
            as_of_date=date(2027, 1, 1), actual_cents=CASH_CLOSING_2027_CENTS,
            note="Abgleich", submission_id=uuid4(),
        ),
    )
    assert reconciliation.book_balance_cents == CASH_CLOSING_2027_CENTS
    assert reconciliation.difference_cents == 0
    preview_2027 = cashbook_selectors.close_preview(bank, 2027)
    assert preview_2027["closing_cents"] == CASH_CLOSING_2027_CENTS
    close_event_2027 = cashbook_services.close_period(
        request, bank, cashbook_services.PeriodData(
            year=2027, reason="Abschluss 2027", submission_id=uuid4(),
            preview_token=preview_2027["token"],
            expected_balance_cents=preview_2027["closing_cents"],
        ),
    )
    for bad_call in (
        lambda: cashbook_services.close_period(
            request, bank, cashbook_services.PeriodData(
                year=2028, reason="Zukunft", submission_id=uuid4(),
                preview_token="x", expected_balance_cents=0,
            ),
        ),
        lambda: cashbook_services.reopen_period(
            request, bank, cashbook_services.PeriodData(
                year=2026, reason="Zu früh", submission_id=uuid4(),
                expected_close_event=close_event_2026.pk,
            ),
        ),
    ):
        before = _cashbook_fingerprint()
        with pytest.raises(ValidationError):
            bad_call()
        assert _cashbook_fingerprint() == before
    reopened_2027 = cashbook_services.reopen_period(
        request, bank, cashbook_services.PeriodData(
            year=2027, reason="Korrektur 2027", submission_id=uuid4(),
            expected_close_event=close_event_2027.pk,
        ),
    )
    assert reopened_2027.reopens_id == close_event_2027.pk
    reopened_2026 = cashbook_services.reopen_period(
        request, bank, cashbook_services.PeriodData(
            year=2026, reason="Korrektur 2026", submission_id=uuid4(),
            expected_close_event=close_event_2026.pk,
        ),
    )
    assert reopened_2026.reopens_id == close_event_2026.pk
    cashbook_services.book_entry(request, bank, cashbook_services.EntryData(
        booking_date=date(2027, 1, 1), amount_cents=1, direction="in",
        category="income", purpose="Nach Wiedereröffnung", submission_id=uuid4(),
    ))
    assert finance_integrity.scan() == {}
    max_account = cashbook_services.create_account(request, cashbook_services.AccountData(
        name="Sequenzmaximum", kind="cash", description="Synthetisch",
        opening_on=date(2026, 12, 31), opening_cents=MAX_CENTS,
        opening_reference="Synthetischer Nachweis", submission_id=uuid4(),
    ))
    before = _cashbook_fingerprint()
    with pytest.raises(ValidationError):
        cashbook_services.book_entry(request, max_account, cashbook_services.EntryData(
            booking_date=date(2027, 1, 1), amount_cents=1, direction="in",
            category="income", purpose="Über Maximum", submission_id=uuid4(),
        ))
    assert _cashbook_fingerprint() == before
    assert first.pk and transfer.pk
    assert cashbook_selectors.account_balance(bank) == CASH_BALANCE_AFTER_REOPEN_CENTS
    assert finance_integrity.scan() == {}
