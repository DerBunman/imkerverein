"""Real parallel PostgreSQL transactions for finance integrity gaps (#182)."""
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Barrier, Event
from uuid import uuid4

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import close_old_connections, connection, connections, transaction
from django.db.models import Sum
from django.test import Client
from django.utils import timezone

from accounts import mfa, role_admin
from accounts.models import DirectPermissionGrant, RoleAdministration, User
from accounts.permissions import PermissionCode
from cashbook import selectors as cashbook_selectors
from cashbook import services as cashbook_services
from fees import annual, batch, corrections
from fees.models import (
    AnnualAssessment,
    FeeItem,
    FeeRate,
    FeeRecipient,
    FeeSchedule,
)
from members import colonies
from members.models import (
    ColonyCount,
    ColonyCountRevision,
    ColonyReportingYear,
    Member,
    Membership,
    MembershipStatusPeriod,
    MembershipType,
    MembershipTypeVersion,
)
from payments import balances, credit, finance_integrity, ledger, manual
from payments.models import Allocation, Payment, Receivable, Refund

from .helpers import account
from .test_cashbook import request_for

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.usefixtures("local_cms"),
]

READ = PermissionCode.PAYMENTS_READ
MANAGE = PermissionCode.PAYMENTS_MANAGE
GENERATE = PermissionCode.FEES_ASSESSMENTS_GENERATE
ADJUST = PermissionCode.FEES_ASSESSMENTS_ADJUST
MEMBERS_READ = PermissionCode.MEMBERS_READ
MEMBERS_MANAGE = PermissionCode.MEMBERS_MANAGE
REFUND_CENTS = 800
PARTIAL_ALLOCATED_CENTS = 700
PARTIAL_OUTSTANDING_CENTS = 300
FULL_ALLOCATED_CENTS = 1000
FULL_CREDIT_CENTS = 500
PAYMENT_CENTS = 1500
RELEASE_CENTS = 300
EXPECTED_MEMBER_COUNT = 2
CLOSING_WITH_ENTRY_CENTS = 10600
REVISED_COUNT = 15
ACCOUNT_PASSWORD = "Synthetic cms test passphrase 39!"
CHANGED_PASSWORD = "Synthetic changed passphrase 182!"
REVOCATION_KINDS = ("session", "password")
REVOCATION_ORDERS = ("revoke_first", "write_first")
RACE_TIMEOUT_SECONDS = 15
FROZEN_TODAY = date(2027, 1, 2)
ACCOUNT_OPENING = date(2027, 1, 1)


@pytest.fixture
def parallel_finance(local_cms, monkeypatch):
    """Own committed data: no reliance on migration seeds after flush."""
    day = date(2027, 1, 1)
    today = date(2027, 1, 2)
    monkeypatch.setattr(timezone, "localdate", lambda *args, **kwargs: today)
    actor, client = account(
        "parallel-finance", READ, MANAGE, GENERATE, ADJUST, MEMBERS_READ, MEMBERS_MANAGE,
    )
    kind = MembershipType.objects.create(
        key="PARALLEL_TYPE", name="Paralleler Prüfmitgliedstyp",
        statutory_class="ordinary", colony_reporting_default=True,
    )
    MembershipTypeVersion.objects.create(
        membership_type=kind, valid_from=day, local_fee_exempt=False,
        colony_reporting_required=True, approved_at=timezone.now(), approved_by=actor,
    )
    member = Member.objects.create(
        member_number="PAR-1", given_names="Parallel", family_name="Mitglied",
        contact_email="parallel-member@example.invalid",
    )
    other = Member.objects.create(
        member_number="PAR-2", given_names="Parallel", family_name="Zweitmitglied",
        contact_email="parallel-other@example.invalid",
    )
    for person in (member, other):
        Membership.objects.create(member=person, membership_type=kind, valid_from=day, recorded_by=actor)
        MembershipStatusPeriod.objects.create(member=person, status="active", valid_from=day, recorded_by=actor)
    local, _ = FeeRecipient.objects.get_or_create(key="PAR_LOCAL", defaults={"name": "Parallel Ortsverein"})
    ivr, _ = FeeRecipient.objects.get_or_create(key="PAR_IVR", defaults={"name": "Parallel Verband"})
    local_item, _ = FeeItem.objects.get_or_create(
        key="LOCAL_CLUB",
        defaults={
            "name": "Paralleler Ortsbeitrag", "recipient": local,
            "basis": "annual", "scope": "type", "required": True, "is_active": True,
        },
    )
    colony_item = FeeItem.objects.create(
        key="PAR_COLONY", name="Paralleler Völkerbeitrag", recipient=ivr,
        basis="per_colony", scope="type", required=True, is_active=True,
    )
    schedule = FeeSchedule.objects.create(
        year=2027, version=99, matrix_mode=True, reporting_date=day,
        due_date=date(2027, 2, 1), late_report_deadline=date(2027, 3, 1),
        approved_at=timezone.now(), approved_by=actor, decision="Synthetisch",
    )
    FeeRate.objects.create(
        schedule=schedule, item=local_item, membership_type=kind, label=local_item.name,
        recipient=local, recipient_name=local.name, basis="annual", scope="type",
        required=True, annual_cents=1200,
    )
    FeeRate.objects.create(
        schedule=schedule, item=colony_item, membership_type=kind, label=colony_item.name,
        recipient=ivr, recipient_name=ivr.name, basis="per_colony", scope="type",
        required=True, per_colony_cents=100,
    )
    campaign = ColonyReportingYear.objects.create(
        year=2027, reference_date=day, opens_on=date(2026, 12, 1),
        closes_on=date(2027, 1, 15), recorded_by=actor,
    )
    return {
        "actor": actor, "client": client, "member": member, "other": other,
        "schedule": schedule, "campaign": campaign, "day": day, "today": today,
        "total_10": 2200, "total_5": 1700, "total_15": 2700,
    }


def make_request(user_id, client):
    parallel = Client()
    parallel.cookies = client.cookies.copy()
    return request_for(User.objects.get(pk=user_id), parallel)


def set_report(member, campaign, actor, count, reason="Synthetische Meldung"):
    report, _ = ColonyCount.objects.get_or_create(member=member, reporting_year=campaign)
    previous = report.current_revision
    number = previous.number + 1 if previous else 1
    revision = ColonyCountRevision.objects.create(
        report=report, number=number, count=count, reference_date=campaign.reference_date,
        author=actor, reason=reason if number > 1 else "",
    )
    report.current_revision = revision
    report.save(update_fields=["current_revision"])
    return revision


def issue_assessment(actor, client, member, campaign):
    preview = annual.projection(member, campaign, issue_actor=actor.pk)["issue"]
    request = make_request(actor.pk, client)
    assert annual.issue(
        request, Member.objects.get(pk=member.pk),
        ColonyReportingYear.objects.get(pk=campaign.pk), token=preview["token"],
        confirm_options=True,
    )
    return preview["prepared"]


@pytest.mark.django_db(transaction=True)
def test_parallel_payment_and_assessment_issue_conserve_credit(parallel_finance):
    data = parallel_finance
    set_report(data["member"], data["campaign"], data["actor"], 10)
    preview = annual.projection(data["member"], data["campaign"], issue_actor=data["actor"].pk)["issue"]
    barrier = Barrier(2, timeout=15)

    def issue():
        close_old_connections()
        try:
            request = make_request(data["actor"].pk, data["client"])
            barrier.wait()
            created = annual.issue(
                request, Member.objects.get(pk=data["member"].pk),
                ColonyReportingYear.objects.get(pk=data["campaign"].pk),
                token=preview["token"], confirm_options=True,
            )
            return ("issue", created)
        finally:
            connections.close_all()

    def payment():
        close_old_connections()
        try:
            local_actor = User.objects.get(pk=data["actor"].pk)
            local_member = Member.objects.get(pk=data["member"].pk)
            booking = manual.Booking(
                member=local_member, reference="parallel-payment", amount_cents=data["total_10"],
                method="bank", details=ledger.ReceiptDetails(received_on=data["today"]),
            )
            barrier.wait()
            manual.book(local_actor, booking)
            return ("payment", True)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = sorted(pool.map(lambda fn: fn(), (issue, payment)))
    assert results == [("issue", True), ("payment", True)]
    claim = Receivable.objects.get(member=data["member"], source="annual-fee")
    charge = Payment.objects.get(reference="parallel-payment")
    assert claim.amount_cents == charge.amount_cents == data["total_10"]
    assert list(Allocation.objects.values_list("payment_id", "receivable_id", "amount_cents")) == [
        (charge.pk, claim.pk, data["total_10"]),
    ]
    assert balances.outstanding(claim) == balances.credit(charge) == 0
    assert finance_integrity.scan() == {}


@pytest.mark.django_db(transaction=True)
def test_parallel_auto_credit_and_refund_never_overspend_credit(parallel_finance):
    data = parallel_finance
    actor = data["actor"]
    member = data["member"]
    claim = ledger.issue_receivable(
        member=member, source="parallel", reference="claim", amount_cents=1000,
        description="Parallelforderung", due_on=data["today"], actor=actor,
    )
    payment = ledger.record_manual_payment(
        member=member, source="parallel", reference="payment", amount_cents=1500,
        method="bank", reason="Parallelzahlung", actor=actor,
        details=ledger.ReceiptDetails(received_on=data["today"]),
    )
    barrier = Barrier(2, timeout=15)

    def settle():
        close_old_connections()
        try:
            local_actor = User.objects.get(pk=actor.pk)
            local_member = Member.objects.get(pk=member.pk)
            barrier.wait()
            try:
                return ("settle", credit.settle(local_actor, local_member))
            except ValidationError as error:
                return ("settle_error", str(error))
        finally:
            connections.close_all()

    def refund():
        close_old_connections()
        try:
            local_actor = User.objects.get(pk=actor.pk)
            local_payment = Payment.objects.get(pk=payment.pk)
            barrier.wait()
            try:
                ledger.record_refund(
                    payment=local_payment, source="parallel", reference="refund",
                    amount_cents=REFUND_CENTS, kind="refund", reason="Parallelrückbuchung",
                    actor=local_actor, occurred_on=data["today"],
                )
                return ("refund", True)
            except ValidationError as error:
                return ("refund_error", str(error))
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        settle_result, refund_result = pool.map(lambda fn: fn(), (settle, refund))
    assert settle_result[0] == "settle" and settle_result[1] in {
        PARTIAL_ALLOCATED_CENTS, FULL_ALLOCATED_CENTS,
    }
    refunded = refund_result[0] == "refund"
    if refunded:
        assert Refund.objects.get(payment=payment).amount_cents == REFUND_CENTS
        assert sum(Allocation.objects.filter(payment=payment).values_list("amount_cents", flat=True)) == PARTIAL_ALLOCATED_CENTS
        assert balances.outstanding(claim) == PARTIAL_OUTSTANDING_CENTS
        assert balances.credit(payment) == 0
    else:
        assert refund_result[0] == "refund_error"
        assert not Refund.objects.filter(payment=payment).exists()
        assert sum(Allocation.objects.filter(payment=payment).values_list("amount_cents", flat=True)) == FULL_ALLOCATED_CENTS
        assert balances.outstanding(claim) == 0
        assert balances.credit(payment) == FULL_CREDIT_CENTS
    assert Payment.objects.get(pk=payment.pk).amount_cents == PAYMENT_CENTS
    assert finance_integrity.scan() == {}


@pytest.mark.django_db(transaction=True)
def test_parallel_auto_credit_and_release_keep_exact_cents(parallel_finance):
    data = parallel_finance
    actor = data["actor"]
    member = data["member"]
    first_claim = ledger.issue_receivable(
        member=member, source="parallel", reference="first", amount_cents=1000,
        description="Erste Forderung", due_on=data["today"], actor=actor,
    )
    second_claim = ledger.issue_receivable(
        member=member, source="parallel", reference="second", amount_cents=800,
        description="Zweite Forderung", due_on=data["today"], actor=actor,
    )
    payment = ledger.record_manual_payment(
        member=member, source="parallel", reference="payment", amount_cents=1500,
        method="bank", reason="Parallelzahlung", actor=actor,
        details=ledger.ReceiptDetails(received_on=data["today"]),
    )
    allocation = ledger.allocate(
        payment=payment, receivable=first_claim, source="parallel", reference="allocation",
        amount_cents=1000, reason="Erste Zuordnung", actor=actor,
    )
    barrier = Barrier(2, timeout=15)

    def settle():
        close_old_connections()
        try:
            local_actor = User.objects.get(pk=actor.pk)
            local_member = Member.objects.get(pk=member.pk)
            barrier.wait()
            return credit.settle(local_actor, local_member)
        finally:
            connections.close_all()

    def release():
        close_old_connections()
        try:
            local_actor = User.objects.get(pk=actor.pk)
            local_allocation = Allocation.objects.get(pk=allocation.pk)
            barrier.wait()
            ledger.release(
                allocation=local_allocation, source="parallel", reference="release",
                amount_cents=RELEASE_CENTS, reason="Parallele Rücknahme", actor=local_actor,
            )
            return RELEASE_CENTS
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        settled, released = pool.map(lambda fn: fn(), (settle, release))
    assert settled in {FULL_CREDIT_CENTS, REFUND_CENTS} and released == RELEASE_CENTS
    effective_payment = sum(
        row["amount_cents"] - row["released"]
        for row in Payment.objects.get(pk=payment.pk).allocations.annotate(
            released=Sum("releases__amount_cents", default=0),
        ).values("amount_cents", "released")
    )
    assert effective_payment + balances.credit(payment) == PAYMENT_CENTS
    assert balances.outstanding(first_claim) + balances.outstanding(second_claim) == (
        first_claim.amount_cents + second_claim.amount_cents - effective_payment
    )
    assert balances.credit(payment) >= 0
    assert finance_integrity.scan() == {}


@pytest.mark.django_db(transaction=True)
def test_parallel_payment_allocation_and_negative_correction_serialize(parallel_finance):
    data = parallel_finance
    actor = data["actor"]
    member = data["member"]
    campaign = data["campaign"]
    set_report(member, campaign, actor, 10)
    issue_assessment(actor, data["client"], member, campaign)
    assessment = AnnualAssessment.objects.get(member=member, campaign=campaign)
    set_report(member, campaign, actor, 5, reason="Korrigierte Meldung")
    payment = ledger.record_manual_payment(
        member=member, source="parallel", reference="payment", amount_cents=2500,
        method="bank", reason="Parallelzahlung", actor=actor,
        details=ledger.ReceiptDetails(received_on=data["today"]),
    )
    revision = ColonyCount.objects.get(member=member, reporting_year=campaign).current_revision
    barrier = Barrier(2, timeout=15)

    def allocate():
        close_old_connections()
        try:
            local_actor = User.objects.get(pk=actor.pk)
            local_payment = Payment.objects.get(pk=payment.pk)
            local_claim = Receivable.objects.get(pk=assessment.receivable_id)
            barrier.wait()
            try:
                ledger.allocate(
                    payment=local_payment, receivable=local_claim, source="parallel",
                    reference="allocate", amount_cents=2200, reason="Parallele Zuordnung",
                    actor=local_actor,
                )
                return ("allocate", True)
            except ValidationError as error:
                return ("allocate_error", str(error))
        finally:
            connections.close_all()

    def correct():
        close_old_connections()
        try:
            request = make_request(actor.pk, data["client"])
            barrier.wait()
            try:
                corrections.apply(
                    request, Member.objects.get(pk=member.pk),
                    ColonyReportingYear.objects.get(pk=campaign.pk),
                    expected_revision=revision.pk, expected_previous=0,
                    reason="Parallele Minderung",
                )
                return ("correct", True)
            except ValidationError as error:
                return ("correct_error", str(error))
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        allocate_result, correct_result = pool.map(lambda fn: fn(), (allocate, correct))
    successes = [allocate_result[0] == "allocate", correct_result[0] == "correct"]
    assert sorted(successes) == [False, True]
    assessment.refresh_from_db()
    if correct_result[0] == "correct":
        assert assessment.corrections.count() == 1
        assert balances.outstanding(assessment.receivable) == data["total_5"]
        assert not Allocation.objects.filter(payment=payment).exists()
    else:
        assert not assessment.corrections.exists()
        assert balances.outstanding(assessment.receivable) == 0
        assert Allocation.objects.get(payment=payment).amount_cents == data["total_10"]
    assert finance_integrity.scan() == {}


@pytest.mark.django_db(transaction=True)
def test_parallel_batch_batch_and_batch_single_create_once(parallel_finance):
    data = parallel_finance
    actor = data["actor"]
    second_actor, second_client = account(
        "parallel-batch-second", READ, MANAGE, GENERATE, ADJUST, MEMBERS_READ, MEMBERS_MANAGE,
    )
    for person in (data["member"], data["other"]):
        set_report(person, data["campaign"], actor, 10)
    first_request = make_request(actor.pk, data["client"])
    second_request = make_request(second_actor.pk, second_client)
    rows = batch.plan(Member.objects.all(), data["campaign"])
    first_token = batch.confirmation(first_request, data["campaign"], rows)
    second_token = batch.confirmation(second_request, data["campaign"], rows)
    single_preview = annual.projection(
        data["member"], data["campaign"], issue_actor=actor.pk,
    )["issue"]
    barrier = Barrier(3, timeout=15)

    def run_batch(actor_id, client, token):
        close_old_connections()
        try:
            request = make_request(actor_id, client)
            barrier.wait()
            outcome = batch.execute(
                request, ColonyReportingYear.objects.get(pk=data["campaign"].pk),
                token, confirm_options=True,
            )
            return ("batch", outcome["created"], outcome["existing"])
        finally:
            connections.close_all()

    def run_single():
        close_old_connections()
        try:
            request = make_request(actor.pk, data["client"])
            barrier.wait()
            created = annual.issue(
                request, Member.objects.get(pk=data["member"].pk),
                ColonyReportingYear.objects.get(pk=data["campaign"].pk),
                token=single_preview["token"], confirm_options=True,
            )
            return ("single", created)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(
            lambda args: args[0](*args[1:]),
            [
                (run_batch, actor.pk, data["client"], first_token),
                (run_batch, second_actor.pk, second_client, second_token),
                (run_single,),
            ],
        ))
    batch_results = sorted(item for item in results if item[0] == "batch")
    single_result = next(item for item in results if item[0] == "single")
    assert single_result in {("single", True), ("single", False)}
    if single_result == ("single", False):
        assert batch_results == [("batch", 0, 2), ("batch", 2, 0)]
    else:
        assert batch_results == [("batch", 0, 2), ("batch", 1, 1)]
    for person in (data["member"], data["other"]):
        assert AnnualAssessment.objects.filter(
            member=person, campaign=data["campaign"],
        ).count() == 1
    assert Receivable.objects.filter(source="annual-fee").count() == EXPECTED_MEMBER_COUNT
    assert finance_integrity.scan() == {}


@pytest.mark.django_db(transaction=True)
def test_parallel_stale_cashbook_close_preview_is_rejected_or_wins(parallel_finance):
    data = parallel_finance
    actor = data["actor"]
    account_obj = cashbook_services.create_account(
        make_request(actor.pk, data["client"]),
        cashbook_services.AccountData(
            name="Parallelbank", kind="bank", description="Synthetisch",
            opening_on=date(2027, 1, 1), opening_cents=10000,
            opening_reference="Synthetischer Nachweis", submission_id=uuid4(),
        ),
    )
    cashbook_services.book_entry(
        make_request(actor.pk, data["client"]), account_obj,
        cashbook_services.EntryData(
            booking_date=data["today"], amount_cents=500, direction="in", category="income",
            purpose="Start", submission_id=uuid4(),
        ),
    )
    preview = cashbook_selectors.close_preview(account_obj, 2027)
    barrier = Barrier(2, timeout=15)

    def close():
        close_old_connections()
        try:
            request = make_request(actor.pk, data["client"])
            barrier.wait()
            try:
                event = cashbook_services.close_period(
                    request, account_obj, cashbook_services.PeriodData(
                        year=2027, reason="Paralleler Abschluss", submission_id=uuid4(),
                        preview_token=preview["token"],
                        expected_balance_cents=preview["closing_cents"],
                    ),
                )
                return ("close", event.pk)
            except ValidationError as error:
                return ("close_error", str(error))
        finally:
            connections.close_all()

    def book():
        close_old_connections()
        try:
            request = make_request(actor.pk, data["client"])
            barrier.wait()
            try:
                entry = cashbook_services.book_entry(
                    request, account_obj, cashbook_services.EntryData(
                        booking_date=data["today"], amount_cents=100, direction="in",
                        category="income", purpose="Parallele Einnahme", submission_id=uuid4(),
                    ),
                )
                return ("book", entry.pk)
            except ValidationError as error:
                return ("book_error", str(error))
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        close_result, book_result = pool.map(lambda fn: fn(), (close, book))
    assert (close_result[0] == "close") != (book_result[0] == "book")
    if close_result[0] == "close":
        assert book_result[0] == "book_error"
        assert cashbook_selectors.close_preview(account_obj, 2027)["closing_cents"] == preview["closing_cents"]
    else:
        assert close_result[0] == "close_error"
        assert cashbook_selectors.close_preview(account_obj, 2027)["closing_cents"] == CLOSING_WITH_ENTRY_CENTS
    assert finance_integrity.scan() == {}


@pytest.mark.django_db(transaction=True)
def test_parallel_stale_annual_preview_under_concurrent_report(parallel_finance):
    data = parallel_finance
    actor = data["actor"]
    member = data["member"]
    campaign = data["campaign"]
    revision = set_report(member, campaign, actor, 10)
    preview = annual.projection(member, campaign, issue_actor=actor.pk)["issue"]
    barrier = Barrier(2, timeout=15)

    def issue():
        close_old_connections()
        try:
            request = make_request(actor.pk, data["client"])
            barrier.wait()
            try:
                created = annual.issue(
                    request, Member.objects.get(pk=member.pk),
                    ColonyReportingYear.objects.get(pk=campaign.pk),
                    token=preview["token"], confirm_options=True,
                )
                return ("issue", created)
            except ValidationError as error:
                return ("issue_error", str(error))
        finally:
            connections.close_all()

    def report():
        close_old_connections()
        try:
            request = make_request(actor.pk, data["client"])
            barrier.wait()
            try:
                colonies.record(
                    request, year=campaign.pk, expected=revision.pk, count=REVISED_COUNT,
                    reason="Parallele Völkermeldung", member_id=member.pk,
                )
                return ("report", True)
            except ValidationError as error:
                return ("report_error", str(error))
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        issue_result, report_result = pool.map(lambda fn: fn(), (issue, report))
    assert (issue_result[0] == "issue") != (report_result[0] == "report")
    assessment = AnnualAssessment.objects.filter(
        member=member, campaign=campaign,
    ).first()
    if issue_result[0] == "issue":
        assert report_result[0] == "report_error"
        assert assessment is not None and assessment.amount_cents == data["total_10"]
        assert assessment.colony_revision_id == revision.pk
    else:
        assert issue_result[0] == "issue_error"
        assert assessment is None
        current = ColonyCount.objects.get(member=member, reporting_year=campaign).current_revision
        assert current.count == REVISED_COUNT
    assert finance_integrity.scan() == {}


def _database_pid():
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_backend_pid()")
        return cursor.fetchone()[0]


def _wait_for_lock_wait(pid):
    deadline = time.monotonic() + RACE_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT 1 FROM pg_stat_activity a "
                "WHERE a.pid = %s AND a.wait_event_type = 'Lock' "
                "AND EXISTS ("
                "  SELECT 1 FROM pg_locks l WHERE l.pid = a.pid AND NOT l.granted"
                ")",
                (pid,),
            )
            if cursor.fetchone() is not None:
                return
        time.sleep(0.01)
    raise AssertionError(f"Keine echte Sperr-Wartezeit für Backend {pid} beobachtet.")


def _race_write(actor_id, client, account_name, signals):
    close_old_connections()
    try:
        signals["write_pid"] = _database_pid()
        request = make_request(actor_id, client)
        signals["write_started"].set()
        try:
            created = cashbook_services.create_account(request, cashbook_services.AccountData(
                name=account_name, kind="bank", description="Synthetisch",
                opening_on=ACCOUNT_OPENING, opening_cents=1000,
                opening_reference="Synthetischer Nachweis", submission_id=uuid4(),
            ))
            return ("write", created.pk)
        except PermissionDenied:
            return ("permission_denied", None)
        except ValidationError as error:
            return ("validation_error", " ".join(error.messages))
    finally:
        connections.close_all()


def _install_write_pause(monkeypatch, signals):
    real_audit = cashbook_services._audit

    def paused_audit(actor, action, **values):
        real_audit(actor, action, **values)
        if action == "account_create":
            signals["write_at_lock"].set()
            assert signals["release_write"].wait(timeout=RACE_TIMEOUT_SECONDS)

    monkeypatch.setattr(cashbook_services, "_audit", paused_audit)


def _install_session_revoke_pause(monkeypatch, signals):
    real_advance = mfa.advance_epoch

    def paused_advance(user):
        real_advance(user)
        signals["revoke_at_lock"].set()
        assert signals["release_revoke"].wait(timeout=RACE_TIMEOUT_SECONDS)

    monkeypatch.setattr(mfa, "advance_epoch", paused_advance)


def _wait_event(event):
    assert event.wait(timeout=RACE_TIMEOUT_SECONDS)


def _events():
    return {
        name: Event()
        for name in (
            "write_started", "revoke_started", "write_at_lock", "revoke_at_lock",
            "release_write", "release_revoke",
        )
    }


def _execute_race(order, write, revoke, signals):
    with ThreadPoolExecutor(max_workers=2) as pool:
        try:
            if order == "write_first":
                write_future = pool.submit(write)
                _wait_event(signals["write_at_lock"])
                revoke_future = pool.submit(revoke)
                _wait_event(signals["revoke_started"])
                _wait_for_lock_wait(signals["revoke_pid"])
                assert not revoke_future.done()
                signals["release_write"].set()
            else:
                revoke_future = pool.submit(revoke)
                _wait_event(signals["revoke_at_lock"])
                write_future = pool.submit(write)
                _wait_event(signals["write_started"])
                _wait_for_lock_wait(signals["write_pid"])
                assert not write_future.done()
                signals["release_revoke"].set()
            return write_future.result(), revoke_future.result()
        finally:
            signals["release_write"].set()
            signals["release_revoke"].set()


def _password_revoke_task(actor_id, signals, pause_before_save):
    def revoke():
        close_old_connections()
        try:
            signals["revoke_pid"] = _database_pid()
            signals["revoke_started"].set()
            with transaction.atomic():
                target = User.objects.select_for_update(no_key=True).get(pk=actor_id)
                signals["revoke_at_lock"].set()
                if pause_before_save:
                    assert signals["release_revoke"].wait(timeout=RACE_TIMEOUT_SECONDS)
                target.set_password(CHANGED_PASSWORD)
                target.save(update_fields=["password"])
            return ("password", True)
        finally:
            connections.close_all()

    return revoke


def _session_revoke_task(actor_id, client, signals):
    def revoke():
        close_old_connections()
        try:
            signals["revoke_pid"] = _database_pid()
            request = make_request(actor_id, client)
            signals["revoke_started"].set()
            return ("revoked", mfa.revoke_other_sessions(request, ACCOUNT_PASSWORD))
        finally:
            connections.close_all()

    return revoke


def _assert_account_created(write_result, account_name):
    from cashbook.models import CashAccount, CashAudit

    assert write_result[0] == "write", write_result
    account_obj = CashAccount.objects.get(pk=write_result[1])
    assert account_obj.name == account_name
    assert CashAudit.objects.filter(action="account_create", account=account_obj).count() == 1


def _assert_write_denied(write_result, account_name):
    from cashbook.models import CashAccount, CashAudit

    assert write_result == ("permission_denied", None)
    assert not CashAccount.objects.filter(name=account_name).exists()
    assert not CashAudit.objects.filter(
        action="account_create", details__name=account_name,
    ).exists()


def _assert_write_order(order, write_result, revoke_result, account_name):
    assert revoke_result[0] in {"revoked", "password"}
    if order == "write_first":
        _assert_account_created(write_result, account_name)
    else:
        _assert_write_denied(write_result, account_name)
    assert finance_integrity.scan() == {}


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("order", REVOCATION_ORDERS)
def test_permission_revocation_races_finance_write_in_both_orders(monkeypatch, order):
    monkeypatch.setattr(timezone, "localdate", lambda *args, **kwargs: FROZEN_TODAY)
    account_name = f"Widerrufsbank permission {order}"
    finance_actor, finance_client = account(f"parallel-revoked-permission-{order}", MANAGE)
    grant = DirectPermissionGrant.objects.get(user=finance_actor, permission=MANAGE)
    admin, admin_client = account(f"parallel-role-admin-{order}")
    RoleAdministration.objects.create(user=admin, recovery=True, can_manage=True, can_assign=True)
    signals = _events()

    def write():
        return _race_write(finance_actor.pk, finance_client, account_name, signals)

    def revoke():
        close_old_connections()
        try:
            signals["revoke_pid"] = _database_pid()
            request = make_request(admin.pk, admin_client)
            signals["revoke_started"].set()
            role_admin.revoke(request, kind="permission", grant_id=grant.pk)
            return ("revoked", grant.pk)
        finally:
            connections.close_all()

    if order == "write_first":
        _install_write_pause(monkeypatch, signals)
    else:
        real_audit = role_admin.audit

        def paused_audit(actor, action, **kwargs):
            real_audit(actor, action, **kwargs)
            if action == "permission.revoke":
                signals["revoke_at_lock"].set()
                assert signals["release_revoke"].wait(timeout=RACE_TIMEOUT_SECONDS)

        monkeypatch.setattr(role_admin, "audit", paused_audit)
    write_result, revoke_result = _execute_race(order, write, revoke, signals)
    assert revoke_result == ("revoked", grant.pk)
    grant.refresh_from_db()
    assert grant.revoked_at is not None
    _assert_write_order(order, write_result, revoke_result, account_name)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("revocation", REVOCATION_KINDS)
@pytest.mark.parametrize("order", REVOCATION_ORDERS)
def test_session_and_password_revocation_race_finance_write_in_both_orders(
    monkeypatch, revocation, order,
):
    monkeypatch.setattr(timezone, "localdate", lambda *args, **kwargs: FROZEN_TODAY)
    account_name = f"Widerrufsbank {revocation} {order}"
    finance_actor, finance_client = account(f"parallel-revoked-{revocation}-{order}", MANAGE)
    assert finance_actor.password.startswith("argon2$")
    signals = _events()

    def write():
        return _race_write(finance_actor.pk, finance_client, account_name, signals)

    if revocation == "session":
        revoke = _session_revoke_task(finance_actor.pk, finance_client, signals)
    else:
        revoke = _password_revoke_task(finance_actor.pk, signals, order == "revoke_first")
    if order == "write_first":
        _install_write_pause(monkeypatch, signals)
    elif revocation == "session":
        _install_session_revoke_pause(monkeypatch, signals)
    write_result, revoke_result = _execute_race(order, write, revoke, signals)
    finance_actor.refresh_from_db()
    if revocation == "session":
        assert revoke_result == ("revoked", True)
        assert finance_actor.mfa_epoch == 1
    else:
        assert revoke_result == ("password", True)
        assert finance_actor.check_password(CHANGED_PASSWORD)
    _assert_write_order(order, write_result, revoke_result, account_name)
