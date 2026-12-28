"""Deterministic two-connection lock-wait rechecks for finance write paths."""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date, timedelta
from threading import Event
from uuid import uuid4

import pyotp
import pytest
from django.core.exceptions import PermissionDenied
from django.db import close_old_connections, connection, connections, transaction
from django.test import Client, RequestFactory
from django.utils import timezone

from accounts import mfa
from accounts.models import DirectPermissionGrant, MFADevice, User
from accounts.permissions import PermissionCode
from fees import annual, corrections, reminders
from fees.models import (
    AnnualAssessment,
    AnnualCorrection,
    FeeItem,
    FeePaymentPolicy,
    FeeRate,
    FeeRecipient,
    FeeReminderEvent,
    FeeSchedule,
)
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
from orders import services as order_services
from orders.models import CampaignProduct, Order, OrderAudit, OrderShortfallCredit
from payments import access as payment_access
from payments import balances, ledger, manual, member_correction
from payments.models import (
    Allocation,
    AllocationRelease,
    ManualBookingDecision,
    Payment,
    PaymentMemberCorrection,
    Receivable,
    ReceivableAdjustment,
)

from .helpers import freeze_business_clock
from .orders_helpers import (
    advance_to_fulfilling,
    approve_orders,
    make_campaign,
    make_member,
    order_preview_token,
)

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.usefixtures("local_cms"),
]

INVALIDATIONS = ("mfa", "grant_revoked", "grant_expired")
REPLAY_SERVICES = ("preview", "credit")
RACE_TIMEOUT_SECONDS = 20
LOCK_POLL_SECONDS = 0.01
GRANT_VALID_FROM_MARGIN = timedelta(minutes=5)
GRANT_EXPIRY_WINDOW = timedelta(seconds=60)
FEE_REFERENCE_DAY = date(2043, 1, 1)
FEE_TODAY = date(2043, 1, 2)
FEE_TOTAL_10_CENTS = 2200
MEMBER_CORRECTION_CLAIM_CENTS = 1000
MEMBER_CORRECTION_PAYMENT_CENTS = 1500
SHORTFALL_ORDER_TOTAL_CENTS = 2000
SHORTFALL_PAYMENT_CENTS = 1500
SHORTFALL_REASON = "Synthetische Fehlmenge"
SHORTFALL_REFERENCE = "Lieferschein synthetisch"
REMINDER_AMOUNT_CENTS = 1000
MANAGE = PermissionCode.PAYMENTS_MANAGE


class _Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += timedelta(seconds=seconds)


@contextmanager
def _controlled_clock(monkeypatch):
    clock = _Clock(timezone.now())
    with monkeypatch.context() as patch:
        patch.setattr(mfa.timezone, "now", clock)
        yield clock


@contextmanager
def _mfa_expiry(monkeypatch):
    with _controlled_clock(monkeypatch) as clock:
        yield lambda: clock.advance(mfa.RECENT_SECONDS + 1)


def _create_grant(user, permission, *, scope_resource="", scope_id=""):
    return DirectPermissionGrant.objects.create(
        user=user,
        permission=permission,
        valid_from=timezone.now() - GRANT_VALID_FROM_MARGIN,
        scope_resource=scope_resource,
        scope_id=scope_id,
    )


def _account(name, *codes, verified=True, scope=None):
    now = timezone.now()
    user = User.objects.create_user(
        f"{name}@example.invalid", password="Synthetic cms test passphrase 39!",
    )
    for code in codes:
        _create_grant(
            user,
            code,
            scope_resource=scope[0] if scope else "",
            scope_id=scope[1] if scope else "",
        )
    MFADevice.objects.create(
        user=user, encrypted_seed=mfa.encrypt_seed(user, pyotp.random_base32()),
    )
    client = Client()
    client.force_login(user)
    if verified:
        session = client.session
        session[mfa.MARKER] = {
            "user": user.pk,
            "epoch": user.mfa_epoch,
            "at": int(now.timestamp()),
        }
        session.save()
    return user, client


def _request_for(user_id, client, method="POST"):
    parallel = Client()
    parallel.cookies = client.cookies.copy()
    request = getattr(RequestFactory(), method.lower())("/")
    request.user = User.objects.get(pk=user_id)
    request.session = parallel.session
    return request


def _database_pid():
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_backend_pid()")
        return cursor.fetchone()[0]


def _wait_for_blocked_lock(writer_pid, blocker_pid, future):
    deadline = time.monotonic() + RACE_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if future.done():
            outcome = future.result()
            raise AssertionError(
                f"Schreibpfad wartete nicht auf die gehaltene Sperre: {outcome!r}",
            )
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT 1 FROM pg_stat_activity a "
                "WHERE a.pid = %s AND a.wait_event_type = 'Lock' "
                "AND %s = ANY(pg_blocking_pids(a.pid)) "
                "AND EXISTS ("
                "  SELECT 1 FROM pg_locks l WHERE l.pid = a.pid AND NOT l.granted"
                ")",
                (writer_pid, blocker_pid),
            )
            if cursor.fetchone() is not None:
                return
        time.sleep(LOCK_POLL_SECONDS)
    raise AssertionError(
        f"Keine echte Sperr-Wartezeit für Backend {writer_pid} "
        f"blockiert durch {blocker_pid} beobachtet.",
    )


def _run_locked_write(actor_id, client, hold_lock, perform, invalidate):
    blocker_pid = _database_pid()
    started = Event()
    holder = {}

    def writer():
        close_old_connections()
        try:
            holder["pid"] = _database_pid()
            started.set()
            request = _request_for(actor_id, client)
            try:
                perform(request)
            except PermissionDenied as error:
                return ("denied", error)
            return ("ok", None)
        finally:
            connections.close_all()

    pool = ThreadPoolExecutor(max_workers=1)
    try:
        with transaction.atomic():
            hold_lock()
            future = pool.submit(writer)
            assert started.wait(timeout=RACE_TIMEOUT_SECONDS)
            _wait_for_blocked_lock(holder["pid"], blocker_pid, future)
            assert not future.done()
            invalidate()
            assert not future.done()
        return future.result(timeout=RACE_TIMEOUT_SECONDS)
    finally:
        pool.shutdown(wait=True)


def _active_grant_ids(user_id, *permissions):
    grant_ids = list(DirectPermissionGrant.objects.filter(
        user_id=user_id, permission__in=permissions, revoked_at__isnull=True,
    ).values_list("pk", flat=True))
    assert grant_ids, "Kein aktiver DirectPermissionGrant für den Invalidierungstest."
    return grant_ids


def _grant_update_invalidator(grant_ids, values):
    def invalidate():
        def worker():
            close_old_connections()
            try:
                updated = DirectPermissionGrant.objects.filter(
                    pk__in=grant_ids, revoked_at__isnull=True,
                ).update(**values)
                assert updated == len(grant_ids)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(worker).result(timeout=RACE_TIMEOUT_SECONDS)

    return invalidate


def _direct_grant_revocation(user_id, *permissions):
    grant_ids = _active_grant_ids(user_id, *permissions)
    revoked_at = timezone.now()
    invalidate = _grant_update_invalidator(grant_ids, {"revoked_at": revoked_at})

    def verify():
        assert DirectPermissionGrant.objects.filter(
            pk__in=grant_ids, revoked_at=revoked_at,
        ).count() == len(grant_ids)

    return invalidate, verify


def _assert_lock_denied(outcome, invalidation):
    assert outcome[0] == "denied", outcome
    error = outcome[1]
    assert isinstance(error, PermissionDenied)
    if invalidation == "mfa":
        assert isinstance(error, mfa.RecentMFARequired)
    else:
        assert not isinstance(error, mfa.RecentMFARequired)


def _run_denied_write(monkeypatch, invalidation, scenario, *permissions):
    actor_id, client, hold_lock, perform = scenario
    if invalidation == "mfa":
        with _mfa_expiry(monkeypatch) as expire:
            outcome = _run_locked_write(actor_id, client, hold_lock, perform, expire)
    elif invalidation == "grant_revoked":
        invalidate, verify = _direct_grant_revocation(actor_id, *permissions)
        outcome = _run_locked_write(actor_id, client, hold_lock, perform, invalidate)
        verify()
    else:
        grant_ids = _active_grant_ids(actor_id, *permissions)
        expires_at = timezone.now() + GRANT_EXPIRY_WINDOW
        updated = DirectPermissionGrant.objects.filter(
            pk__in=grant_ids, valid_until__isnull=True, revoked_at__isnull=True,
        ).update(valid_until=expires_at)
        assert updated == len(grant_ids)
        with _controlled_clock(monkeypatch) as clock:
            assert expires_at > timezone.now()
            outcome = _run_locked_write(
                actor_id, client, hold_lock, perform,
                lambda: setattr(clock, "now", expires_at),
            )
            assert expires_at <= timezone.now()
        assert DirectPermissionGrant.objects.filter(
            pk__in=grant_ids, valid_until=expires_at, revoked_at__isnull=True,
        ).count() == len(grant_ids)
    _assert_lock_denied(outcome, invalidation)


def _set_report(member, campaign, actor, count, *, reason=""):
    report, _ = ColonyCount.objects.get_or_create(member=member, reporting_year=campaign)
    previous = report.current_revision
    revision = ColonyCountRevision.objects.create(
        report=report,
        number=previous.number + 1 if previous else 1,
        count=count,
        reference_date=campaign.reference_date,
        author=actor,
        reason=reason if previous else "",
    )
    report.current_revision = revision
    report.save(update_fields=["current_revision"])
    return revision


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("invalidation", INVALIDATIONS)
def test_manual_payment_rechecks_after_member_lock_wait(monkeypatch, invalidation):
    freeze_business_clock(monkeypatch, timezone.localdate())
    tag = uuid4().hex[:8]
    actor, client = _account(f"lock-manual-{tag}", MANAGE)
    member = Member.objects.create(
        member_number=f"MP-{tag}", given_names="Lock", family_name="Payment",
    )
    reference = f"lock-manual-{tag}"

    def hold_lock():
        list(Member.objects.select_for_update().filter(pk=member.pk))

    def perform(request):
        local_member = Member.objects.get(pk=member.pk)
        booking = manual.Booking(
            member=local_member,
            reference=reference,
            amount_cents=1500,
            method="bank",
            details=ledger.ReceiptDetails(received_on=timezone.localdate()),
        )
        payment_access.record(request, booking)

    _run_denied_write(
        monkeypatch, invalidation, (actor.pk, client, hold_lock, perform), MANAGE,
    )
    assert not Payment.objects.filter(reference=reference).exists()
    assert not Allocation.objects.exists()
    assert not ManualBookingDecision.objects.exists()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("invalidation", INVALIDATIONS)
def test_member_correction_rechecks_after_member_lock_wait(monkeypatch, invalidation):
    freeze_business_clock(monkeypatch, timezone.localdate())
    tag = uuid4().hex[:8]
    actor, client = _account(f"lock-correction-{tag}", MANAGE)
    old = Member.objects.create(
        member_number=f"MC-A-{tag}", given_names="Alt", family_name="Konto",
    )
    new = Member.objects.create(
        member_number=f"MC-B-{tag}", given_names="Neu", family_name="Konto",
    )
    claim = ledger.issue_receivable(
        member=old,
        source="lock-correction",
        reference=f"claim-{tag}",
        amount_cents=MEMBER_CORRECTION_CLAIM_CENTS,
        description="Synthetischer Beitrag",
        due_on=timezone.localdate(),
        actor=actor,
    )
    payment = ledger.record_manual_payment(
        member=old,
        source="lock-correction",
        reference=f"pay-{tag}",
        amount_cents=MEMBER_CORRECTION_PAYMENT_CENTS,
        method="cash",
        reason="Synthetische Zahlung",
        actor=actor,
    )
    ledger.allocate(
        payment=payment,
        receivable=claim,
        source="lock-correction",
        reference=f"alloc-{tag}",
        amount_cents=MEMBER_CORRECTION_CLAIM_CENTS,
        reason="Synthetische Zuordnung",
        actor=actor,
    )
    releases = member_correction.plan(payment)
    reference = f"correction-{tag}"
    token = member_correction.token_for(actor, payment, new, releases, reference)

    def hold_lock():
        list(Member.objects.select_for_update().filter(
            pk__in=[old.pk, new.pk],
        ).order_by("pk"))

    def perform(request):
        member_correction.execute(
            request, payment.pk, new.pk, token, "Falsches Konto",
        )

    _run_denied_write(
        monkeypatch, invalidation, (actor.pk, client, hold_lock, perform), MANAGE,
    )
    assert not PaymentMemberCorrection.objects.filter(payment=payment).exists()
    assert not AllocationRelease.objects.exists()
    assert Payment.objects.get(pk=payment.pk).member_id == old.pk
    assert balances.assigned(claim) == MEMBER_CORRECTION_CLAIM_CENTS


def _fee_correction_setup(monkeypatch, tag):
    freeze_business_clock(monkeypatch, FEE_TODAY)
    manager, manager_client = _account(
        f"lock-fee-manager-{tag}",
        PermissionCode.FEES_ASSESSMENTS_GENERATE,
        PermissionCode.MEMBERS_READ,
    )
    adjuster, adjuster_client = _account(
        f"lock-fee-adjuster-{tag}",
        PermissionCode.FEES_ASSESSMENTS_ADJUST,
        PermissionCode.MEMBERS_READ,
    )
    kind = MembershipType.objects.create(
        key=f"LT{tag}",
        name=f"Lock type {tag}",
        statutory_class="ordinary",
        colony_reporting_default=True,
    )
    MembershipTypeVersion.objects.create(
        membership_type=kind,
        valid_from=FEE_REFERENCE_DAY,
        local_fee_exempt=False,
        colony_reporting_required=True,
        approved_at=timezone.now(),
        approved_by=manager,
    )
    member = Member.objects.create(
        member_number=f"FL-{tag}",
        given_names="Lock",
        family_name="Beitrag",
        contact_email=f"fee-lock-{tag}@example.invalid",
    )
    Membership.objects.create(
        member=member, membership_type=kind, valid_from=FEE_REFERENCE_DAY, recorded_by=manager,
    )
    MembershipStatusPeriod.objects.create(
        member=member, status="active", valid_from=FEE_REFERENCE_DAY, recorded_by=manager,
    )
    local = FeeRecipient.objects.create(key=f"RL{tag}", name=f"Lock local {tag}")
    ivr = FeeRecipient.objects.create(key=f"RV{tag}", name=f"Lock ivr {tag}")
    local_item, _ = FeeItem.objects.get_or_create(
        key="LOCAL_CLUB",
        defaults={
            "name": f"Lock local item {tag}",
            "recipient": local,
            "basis": "annual",
            "scope": "type",
            "required": True,
            "is_active": True,
        },
    )
    colony_item = FeeItem.objects.create(
        key=f"IC{tag}",
        name=f"Lock colony item {tag}",
        recipient=ivr,
        basis="per_colony",
        scope="type",
        required=True,
        is_active=True,
    )
    schedule = FeeSchedule.objects.create(
        year=FEE_REFERENCE_DAY.year,
        version=1,
        matrix_mode=True,
        reporting_date=FEE_REFERENCE_DAY,
        due_date=date(2043, 2, 1),
        late_report_deadline=date(2043, 3, 1),
        approved_at=timezone.now(),
        approved_by=manager,
        decision="Synthetischer Beschluss",
    )
    FeeRate.objects.create(
        schedule=schedule,
        item=local_item,
        membership_type=kind,
        label=local_item.name,
        recipient=local,
        recipient_name=local.name,
        basis="annual",
        scope="type",
        required=True,
        annual_cents=1200,
    )
    FeeRate.objects.create(
        schedule=schedule,
        item=colony_item,
        membership_type=kind,
        label=colony_item.name,
        recipient=ivr,
        recipient_name=ivr.name,
        basis="per_colony",
        scope="type",
        required=True,
        per_colony_cents=100,
    )
    campaign = ColonyReportingYear.objects.create(
        year=FEE_REFERENCE_DAY.year,
        reference_date=FEE_REFERENCE_DAY,
        opens_on=date(2042, 12, 1),
        closes_on=date(2043, 1, 15),
        recorded_by=manager,
    )
    _set_report(member, campaign, manager, 10)
    preview = annual.projection(member, campaign, issue_actor=manager.pk)["issue"]
    issued = annual.issue(
        _request_for(manager.pk, manager_client),
        Member.objects.get(pk=member.pk),
        ColonyReportingYear.objects.get(pk=campaign.pk),
        token=preview["token"],
        confirm_options=True,
    )
    assert issued is True
    assessment = AnnualAssessment.objects.get(member=member, campaign=campaign)
    revised = _set_report(
        member, campaign, manager, 5, reason="Korrigierte Meldung",
    )
    return {
        "adjuster": adjuster,
        "adjuster_client": adjuster_client,
        "member": member,
        "campaign": campaign,
        "assessment": assessment,
        "revised": revised,
    }


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("invalidation", INVALIDATIONS)
def test_fee_correction_rechecks_after_campaign_lock_wait(monkeypatch, invalidation):
    tag = uuid4().hex[:8]
    data = _fee_correction_setup(monkeypatch, tag)
    adjuster = data["adjuster"]
    member = data["member"]
    campaign = data["campaign"]
    assessment = data["assessment"]
    revised = data["revised"]

    def hold_lock():
        list(ColonyReportingYear.objects.select_for_update().filter(pk=campaign.pk))

    def perform(request):
        corrections.apply(
            request,
            Member.objects.get(pk=member.pk),
            ColonyReportingYear.objects.get(pk=campaign.pk),
            expected_revision=revised.pk,
            expected_previous=0,
            reason="Korrigierte Meldung",
        )

    _run_denied_write(
        monkeypatch,
        invalidation,
        (adjuster.pk, data["adjuster_client"], hold_lock, perform),
        PermissionCode.MEMBERS_READ,
    )
    assert not AnnualCorrection.objects.filter(assessment=assessment).exists()
    assert not ReceivableAdjustment.objects.filter(
        receivable=assessment.receivable,
    ).exists()
    assessment.refresh_from_db()
    assert assessment.amount_cents == FEE_TOTAL_10_CENTS
    assert balances.liability(assessment.receivable) == FEE_TOTAL_10_CENTS


def _shortfall_setup(monkeypatch, tag):
    freeze_business_clock(monkeypatch, timezone.localdate())
    manager, client = _account(
        f"lock-shortfall-admin-{tag}",
        PermissionCode.ORDERS_MANAGE,
        PermissionCode.MEMBERS_READ,
        PermissionCode.MEMBERS_MANAGE,
        PermissionCode.PAYMENTS_MANAGE,
    )
    approve_orders("ORDINARY", True, actor=manager)
    member_user, member, member_client = make_member(f"sl-{tag}")
    campaign = make_campaign(
        manager,
        client,
        title=f"Lock shortfall {tag}",
        fixed_price_cents=500,
        max_quantity=50,
        suffix=f"-{tag}",
    )
    row = CampaignProduct.objects.get(campaign=campaign)
    order = order_services.create_own_order(
        _request_for(member_user.pk, member_client),
        campaign.pk,
        {str(row.pk): 4},
        submission_id=uuid4(),
    )
    campaign = advance_to_fulfilling(_request_for(manager.pk, client), campaign)
    order = Order.objects.get(pk=order.pk)
    payment = ledger.record_manual_payment(
        member=member,
        source="lock-shortfall",
        reference=f"pay-{tag}",
        amount_cents=SHORTFALL_PAYMENT_CENTS,
        method="bank",
        reason="Synthetische Teilzahlung",
        actor=manager,
    )
    allocation = ledger.allocate(
        payment=payment,
        receivable=order.payment_receivable,
        source="lock-shortfall",
        reference=f"alloc-{tag}",
        amount_cents=SHORTFALL_PAYMENT_CENTS,
        reason="Synthetische Teilzahlung",
        actor=manager,
    )
    submission = uuid4()
    quantities = {str(row.pk): 2}
    preview = order_services.shortfall_credit_preview(
        _request_for(manager.pk, client),
        order.pk,
        order.revision,
        quantities,
        submission,
        SHORTFALL_REASON,
        short_delivery_reference=SHORTFALL_REFERENCE,
        final_short_delivery_confirmed=True,
    )
    assert preview["release_plan"]
    return {
        "manager": manager,
        "client": client,
        "member": member,
        "campaign": campaign,
        "row": row,
        "order": order,
        "allocation": allocation,
        "submission": submission,
        "quantities": quantities,
        "release_token": preview["release_token"],
    }


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("invalidation", INVALIDATIONS)
def test_shortfall_credit_rechecks_after_allocation_lock_wait(monkeypatch, invalidation):
    tag = uuid4().hex[:8]
    data = _shortfall_setup(monkeypatch, tag)
    manager = data["manager"]
    order = data["order"]
    allocation = data["allocation"]
    order_revision = order.revision

    def hold_lock():
        list(Allocation.objects.select_for_update().filter(pk=allocation.pk))

    def perform(request):
        order_services.credit_shortfall(
            request,
            order.pk,
            order_revision,
            data["quantities"],
            data["submission"],
            SHORTFALL_REASON,
            release_token=data["release_token"],
            short_delivery_reference=SHORTFALL_REFERENCE,
            final_short_delivery_confirmed=True,
        )

    _run_denied_write(
        monkeypatch,
        invalidation,
        (manager.pk, data["client"], hold_lock, perform),
        PermissionCode.ORDERS_MANAGE,
    )
    assert not OrderShortfallCredit.objects.filter(order=order).exists()
    assert not AllocationRelease.objects.filter(source="orders:shortfall").exists()
    assert not ReceivableAdjustment.objects.filter(
        receivable=order.payment_receivable, source="orders:shortfall",
    ).exists()
    assert not OrderAudit.objects.filter(
        order=order, action="order_shortfall_credited",
    ).exists()
    order.refresh_from_db()
    assert order.revision == order_revision
    assert order.status == "confirmed"
    data["campaign"].refresh_from_db()
    assert data["campaign"].status == "fulfilling"
    assert balances.liability(order.payment_receivable) == SHORTFALL_ORDER_TOTAL_CENTS
    assert balances.assigned(order.payment_receivable) == SHORTFALL_PAYMENT_CENTS


def _shortfall_state(order, campaign):
    order.refresh_from_db()
    campaign.refresh_from_db()
    return {
        "credits": list(OrderShortfallCredit.objects.order_by("pk").values_list(
            "pk", "submission_id", "total_cents",
        )),
        "releases": list(AllocationRelease.objects.order_by("pk").values_list(
            "pk", "source", "amount_cents",
        )),
        "adjustments": list(ReceivableAdjustment.objects.order_by("pk").values_list(
            "pk", "source", "delta_cents",
        )),
        "audits": list(OrderAudit.objects.order_by("pk").values_list("pk", "action")),
        "order_revision": order.revision,
        "order_status": order.status,
        "order_total": order.total_cents,
        "campaign_revision": campaign.revision,
        "liability": balances.liability(order.payment_receivable),
        "assigned": balances.assigned(order.payment_receivable),
    }


def _shortfall_replay_setup(monkeypatch, tag):
    data = _shortfall_setup(monkeypatch, tag)
    order = data["order"]
    order_revision = order.revision
    data["existing_credit"] = order_services.credit_shortfall(
        _request_for(data["manager"].pk, data["client"]),
        order.pk,
        order_revision,
        data["quantities"],
        data["submission"],
        SHORTFALL_REASON,
        release_token=data["release_token"],
        short_delivery_reference=SHORTFALL_REFERENCE,
        final_short_delivery_confirmed=True,
    )
    data["order_revision"] = order_revision
    data["baseline"] = _shortfall_state(order, data["campaign"])
    return data


def _lock_shortfall_credit_table():
    table = connection.ops.quote_name(OrderShortfallCredit._meta.db_table)
    with connection.cursor() as cursor:
        cursor.execute(f"LOCK TABLE {table} IN ACCESS EXCLUSIVE MODE")


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("service", REPLAY_SERVICES)
@pytest.mark.parametrize("invalidation", INVALIDATIONS)
def test_shortfall_replay_rechecks_before_return(monkeypatch, service, invalidation):
    tag = uuid4().hex[:8]
    data = _shortfall_replay_setup(monkeypatch, tag)
    order = data["order"]
    baseline = data["baseline"]

    def hold_lock():
        _lock_shortfall_credit_table()

    def perform(request):
        common = (
            order.pk,
            data["order_revision"],
            data["quantities"],
            data["submission"],
            SHORTFALL_REASON,
        )
        if service == "preview":
            order_services.shortfall_credit_preview(
                request,
                *common,
                short_delivery_reference=SHORTFALL_REFERENCE,
                final_short_delivery_confirmed=True,
            )
        else:
            order_services.credit_shortfall(
                request,
                *common,
                release_token=data["release_token"],
                short_delivery_reference=SHORTFALL_REFERENCE,
                final_short_delivery_confirmed=True,
            )

    _run_denied_write(
        monkeypatch,
        invalidation,
        (data["manager"].pk, data["client"], hold_lock, perform),
        PermissionCode.ORDERS_MANAGE,
    )
    assert _shortfall_state(order, data["campaign"]) == baseline
    assert OrderShortfallCredit.objects.filter(pk=data["existing_credit"].pk).exists()


def _finalization_setup(monkeypatch, tag):
    freeze_business_clock(monkeypatch, timezone.localdate())
    manager, client = _account(
        f"lock-finalization-admin-{tag}",
        PermissionCode.ORDERS_MANAGE,
    )
    approve_orders("ORDINARY", True, actor=manager)
    member_user, member, member_client = make_member(f"fn-{tag}")
    _create_grant(
        manager,
        PermissionCode.MEMBERS_READ,
        scope_resource="members",
        scope_id=str(member.pk),
    )
    campaign = make_campaign(
        manager,
        client,
        title=f"Lock finalization {tag}",
        price_mode="variable",
        tiers=((1, 1000), (5, 800)),
        max_quantity=20,
        suffix=f"-{tag}",
    )
    row = CampaignProduct.objects.get(campaign=campaign)
    order = order_services.create_own_order(
        _request_for(member_user.pk, member_client),
        campaign.pk,
        {str(row.pk): 2},
        submission_id=uuid4(),
        preview_token=order_preview_token(campaign, member, {str(row.pk): 2}),
    )
    campaign.refresh_from_db()
    admin_request = _request_for(manager.pk, client)
    order_services.close_campaign(admin_request, campaign.pk, campaign.revision)
    campaign.refresh_from_db()
    token = order_services.finalize_campaign_preview(
        admin_request, campaign.pk, campaign.revision,
    )["preview_token"]
    return {
        "manager": manager,
        "client": client,
        "member": member,
        "campaign": campaign,
        "row": row,
        "order": order,
        "preview_token": token,
    }


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("invalidation", INVALIDATIONS)
def test_finalization_rechecks_after_member_lock_wait(monkeypatch, invalidation):
    tag = uuid4().hex[:8]
    data = _finalization_setup(monkeypatch, tag)
    manager = data["manager"]
    member = data["member"]
    campaign = data["campaign"]
    row = data["row"]
    order = data["order"]
    campaign_revision = campaign.revision

    def hold_lock():
        list(Member.objects.select_for_update().filter(pk=member.pk))

    def perform(request):
        order_services.finalize_campaign_prices(
            request, campaign.pk, campaign_revision, preview_token=data["preview_token"],
        )

    _run_denied_write(
        monkeypatch,
        invalidation,
        (manager.pk, data["client"], hold_lock, perform),
        PermissionCode.MEMBERS_READ,
    )
    campaign.refresh_from_db()
    assert campaign.prices_finalized_at is None
    assert campaign.revision == campaign_revision
    row.refresh_from_db()
    assert row.final_total_quantity is None
    assert row.final_unit_price_cents is None
    order.refresh_from_db()
    assert order.status == "reserved"
    assert order.payment_receivable_id is None
    assert not Receivable.objects.filter(source="orders:order").exists()
    assert not OrderAudit.objects.filter(
        campaign=campaign, action__in={"campaign_prices_finalized", "order_confirmed"},
    ).exists()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("invalidation", INVALIDATIONS)
def test_manual_reminder_rechecks_after_member_lock_wait(monkeypatch, invalidation):
    freeze_business_clock(monkeypatch, timezone.localdate())
    tag = uuid4().hex[:8]
    actor, client = _account(f"lock-reminder-{tag}", MANAGE)
    member = Member.objects.create(
        member_number=f"RM-{tag}", given_names="Lock", family_name="Reminder",
    )
    today = timezone.localdate()
    receipt = ledger.issue_receivable(
        member=member,
        source="annual-fee",
        reference=f"rem-{tag}",
        amount_cents=REMINDER_AMOUNT_CENTS,
        description="Synthetischer Beitrag",
        due_on=today - timedelta(days=8),
        actor=actor,
    )
    FeePaymentPolicy.objects.create(
        valid_from=today, after_days=7, actor=actor, reason=f"Synthetische Regel {tag}",
    )

    def hold_lock():
        list(Member.objects.select_for_update().filter(pk=member.pk))

    def perform(request):
        reminders.record_manual(
            request, receipt.pk, "after", expected=0, reason="Telefonisch nachgehalten",
        )

    _run_denied_write(
        monkeypatch, invalidation, (actor.pk, client, hold_lock, perform), MANAGE,
    )
    assert not FeeReminderEvent.objects.filter(
        receivable=receipt, phase="after",
    ).exists()
    assert balances.outstanding(receipt) == REMINDER_AMOUNT_CENTS
