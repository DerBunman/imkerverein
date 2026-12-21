"""PostgreSQL integration tests for #54/#55 cart, snapshots, ledger and races."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from http import HTTPStatus
from threading import Barrier
from uuid import uuid4

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import close_old_connections, connections
from django.urls import reverse
from django.utils import timezone

from accounts.models import DirectPermissionGrant
from members.models import MembershipStatusPeriod
from orders import selectors, services
from orders.models import Campaign, CampaignProduct, Order, OrderAudit, OrderItem, Product
from payments import balances, ledger
from payments.models import Allocation, Payment, Receivable, ReceivableAdjustment

from .helpers import account
from .orders_helpers import (
    MEMBERS_MANAGE,
    MEMBERS_READ,
    ORDERS_MANAGE,
    approve_orders,
    make_campaign,
    make_catalog,
    make_member,
    request_for,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]

FIXED_ORDER_TOTAL_CENTS = 4416
DAYS_ORDER_TOTAL_CENTS = 500
PARTIAL_PAYMENT_CENTS = 1000
SECOND_TIER_PRICE_CENTS = 1000
FINALIZED_TOTAL_QUANTITY = 13
CONFIRMED_VARIABLE_TOTAL_CENTS = 6000
OFFLINE_CONFIRMED_TOTAL_CENTS = 5000
CONFIRMED_RECEIVABLE_COUNT = 2
EDITED_ITEM_COUNT = 2
SECOND_REVISION = 2
ADMIN_CORRECTED_QUANTITY = 5
THIRD_REVISION = 3
RACE_ORDER_TOTAL_CENTS = 2000
FINALIZED_RACE_QUANTITY = 2


def _assert_offline_variable_confirmation(campaign, orders, members):
    # Offline confirmation by authorized management (campaign scope + member scope) is equivalent.
    offline_admin, offline_browser, offline_request = setup_admin("orders-variable-offline")
    DirectPermissionGrant.objects.filter(user=offline_admin).delete()
    DirectPermissionGrant.objects.create(
        user=offline_admin, permission=ORDERS_MANAGE, scope_resource="orders", scope_id=str(campaign.pk),
    )
    DirectPermissionGrant.objects.create(
        user=offline_admin, permission=MEMBERS_READ, scope_resource="members",
        scope_id=str(members[1][1].pk),
    )
    offline_request = request_for(offline_admin, offline_browser)
    offline = services.confirm_offline_order(offline_request, orders[1].pk, 0, reason="Papierbestätigung")
    assert offline.status == "confirmed"
    assert offline.total_cents == OFFLINE_CONFIRMED_TOTAL_CENTS
    assert offline.confirmed_by_id == offline_admin.pk
    assert OrderAudit.objects.get(order=offline, action="order_confirmed").details["source"] == "offline"


def _submit_concurrently(member_user, member_client, campaign, row, submission):
    barrier = Barrier(2, timeout=10)

    def place_order(_index):
        close_old_connections()
        try:
            barrier.wait()
            order = services.create_own_order(
                request_for(member_user, member_client), campaign.pk, {str(row.pk): FINALIZED_RACE_QUANTITY},
                submission_id=submission,
            )
            return order.pk
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        return list(pool.map(place_order, range(2)))


def _race_outcome(operation):
    barrier = Barrier(2, timeout=10)

    def worker(_index):
        close_old_connections()
        try:
            barrier.wait()
            try:
                operation()
                return "won"
            except ValidationError:
                return "lost"
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        return sorted(pool.map(worker, range(2)))


def setup_admin(name="orders-checkout-admin"):
    manager, client = account(name, ORDERS_MANAGE, MEMBERS_READ, MEMBERS_MANAGE)
    approve_orders("ORDINARY", True, actor=manager)
    return manager, client, request_for(manager, client)


@pytest.fixture
def context(local_cms):
    manager, client, request = setup_admin()
    member_user, member, member_client = make_member("orders-checkout-member")
    return manager, client, request, member_user, member, member_client


def multi_product_campaign(manager, client, *, title="Mehrartikel", price_mode="fixed", products=()):
    _, _, _, product_a = make_catalog(manager, client, suffix=f"-multi-a-{uuid4().hex[:4]}")
    _, _, _, product_b = make_catalog(manager, client, suffix=f"-multi-b-{uuid4().hex[:4]}")
    now = timezone.now()
    campaign = services.create_campaign(request_for(manager, client), {
        "title": title, "description": "Synthetisch", "visibility": "members", "price_mode": price_mode,
        "order_opens_at": now - timedelta(hours=1), "order_closes_at": now + timedelta(days=5),
        "payment_due_mode": "fixed_date", "payment_due_on": timezone.localdate() + timedelta(days=12),
        "payment_due_days": None,
    })
    campaign.refresh_from_db()
    first = services.add_campaign_product(request_for(manager, client), campaign.pk, campaign.revision, {
        "product": product_a,
        "fixed_unit_price_cents": 1250 if price_mode == "fixed" else None,
        "min_quantity": 1, "max_quantity": 10, "position": 0,
        "tiers": [] if price_mode == "fixed" else list(products or [(1, 1250)]),
    })
    campaign.refresh_from_db()
    second = services.add_campaign_product(request_for(manager, client), campaign.pk, campaign.revision, {
        "product": product_b,
        "fixed_unit_price_cents": 333 if price_mode == "fixed" else None,
        "min_quantity": 1, "max_quantity": 10, "position": 1,
        "tiers": [] if price_mode == "fixed" else list(products or [(1, 1250)]),
    })
    campaign.refresh_from_db()
    services.publish_campaign(request_for(manager, client), campaign.pk, campaign.revision)
    campaign.refresh_from_db()
    return campaign, first, second, product_a, product_b


def test_fixed_multi_item_exact_cents_snapshot_ledger_and_idempotency(context):
    manager, client, request, member_user, member, member_client = context
    campaign, first, second, product_a, product_b = multi_product_campaign(manager, client)
    submission = uuid4()
    order = services.create_own_order(
        request_for(member_user, member_client), campaign.pk,
        {str(first.pk): "3", str(second.pk): "2"}, submission_id=submission,
    )
    assert order.status == "confirmed" and order.order_number.startswith("SB-")
    assert order.total_cents == 3 * 1250 + 2 * 333 == FIXED_ORDER_TOTAL_CENTS
    assert order.due_on == campaign.payment_due_on
    assert order.confirmed_by_id == member_user.pk and order.confirmed_at is not None
    assert order.payment_receivable is not None
    receivable = order.payment_receivable
    assert (receivable.source, receivable.reference) == ("orders:order", order.order_number)
    assert receivable.amount_cents == FIXED_ORDER_TOTAL_CENTS and receivable.currency == "EUR"
    assert receivable.due_on == campaign.payment_due_on and receivable.member_id == member.pk
    assert balances.outstanding(receivable) == FIXED_ORDER_TOTAL_CENTS
    items = list(order.items.order_by("campaign_product_id"))
    assert {(item.product_name, item.quantity, item.unit_price_cents, item.line_total_cents) for item in items} == {
        (product_a.name, 3, 1250, 3750), (product_b.name, 2, 333, 666),
    }
    assert all(item.supplier_name and item.unit_name and item.category_name for item in items)
    assert OrderAudit.objects.filter(order=order, action="order_created").count() == 1
    # Idempotent replay of the same submission returns the same order without double ledger booking.
    replay = services.create_own_order(
        request_for(member_user, member_client), campaign.pk,
        {str(first.pk): 3, str(second.pk): 2}, submission_id=submission,
    )
    assert replay.pk == order.pk
    assert Order.objects.count() == 1 and Receivable.objects.count() == 1
    assert OrderAudit.objects.filter(action="order_created").count() == 1
    with pytest.raises(ValidationError, match="anderen Angaben"):
        services.create_own_order(
            request_for(member_user, member_client), campaign.pk,
            {str(first.pk): 4}, submission_id=submission,
        )
    # A second member gets a unique order number and own receivable; the same member
    # cannot place a second active self-service order for the same campaign.
    second_user, _second_member, second_client = make_member("orders-checkout-second-member")
    second_order = services.create_own_order(
        request_for(second_user, second_client), campaign.pk,
        {str(first.pk): 1}, submission_id=uuid4(),
    )
    assert second_order.order_number != order.order_number
    assert second_order.payment_receivable_id != order.payment_receivable_id
    assert balances.outstanding(order.payment_receivable) == FIXED_ORDER_TOTAL_CENTS
    # Renaming the catalog product later never changes confirmed order snapshots.
    original_name = product_a.name
    Product.objects.filter(pk=product_a.pk).update(name="Umbenannt")
    assert OrderItem.objects.get(order=order, campaign_product=first).product_name == original_name
    # Confirmed fixed orders may be amended within the open window (tested separately),
    # while confirmed orders remain protected against member cancellation.
    with pytest.raises(ValidationError, match="unbestätigte Reservierungen"):
        services.cancel_own_order(request_for(member_user, member_client), order.pk, 0, reason="Test")


def test_fixed_validation_limits_deadline_due_and_member_denials(context):
    manager, client, request, member_user, member, member_client = context
    campaign, first, second, _, _ = multi_product_campaign(manager, client, title="Limits")
    # Bounds: min 1, max 10, positive integer, unknown product, empty selection.
    for bad in ({}, {str(first.pk): 0}, {str(first.pk): -1}, {str(first.pk): 11},
                {str(first.pk): "abc"}, {str(uuid4()): 1}):
        with pytest.raises(ValidationError):
            services.create_own_order(request_for(member_user, member_client), campaign.pk, bad,
                                      submission_id=uuid4())
    assert Order.objects.count() == 0
    # Hidden/manipulated min/max and prices are server-side.
    first.max_quantity = 2
    first.save(update_fields=["max_quantity", "updated_at"])
    with pytest.raises(ValidationError, match="Höchstmenge"):
        services.create_own_order(request_for(member_user, member_client), campaign.pk,
                                  {str(first.pk): 3}, submission_id=uuid4())
    first.max_quantity = 10
    first.save(update_fields=["max_quantity", "updated_at"])

    # Future and expired windows, closed/cancelled campaign, member eligibility/status changes.
    future = make_campaign(manager, client, title="Zukunft", opens_at=timezone.now() + timedelta(hours=1),
                           closes_at=timezone.now() + timedelta(days=1), publish=True)
    with pytest.raises(ValidationError, match="Bestellfrist"):
        services.create_own_order(request_for(member_user, member_client), future.pk,
                                  {str(CampaignProduct.objects.get(campaign=future).pk): 1},
                                  submission_id=uuid4())
    expired = Campaign.objects.create(
        title="Abgelaufen", visibility="members", status="open", price_mode="fixed",
        order_opens_at=timezone.now() - timedelta(days=2),
        order_closes_at=timezone.now() - timedelta(days=1),
        payment_due_mode="days_after_confirmation", payment_due_days=10,
        created_by=manager, revision=1,
    )
    expired_row = CampaignProduct.objects.create(
        campaign=expired, product=first.product, fixed_unit_price_cents=100,
        min_quantity=1, max_quantity=None, position=0,
    )
    with pytest.raises(ValidationError, match="Bestellfrist"):
        services.create_own_order(request_for(member_user, member_client), expired.pk,
                                  {str(expired_row.pk): 1}, submission_id=uuid4())
    Campaign.objects.filter(pk=expired.pk).update(status="closed")
    with pytest.raises(ValidationError, match="nicht mehr bestellbar"):
        services.create_own_order(request_for(member_user, member_client), expired.pk,
                                  {str(expired_row.pk): 1}, submission_id=uuid4())
    # Due date mode days_after_confirmation.
    _, _, _, product = make_catalog(manager, client, suffix="-days")
    days_campaign = make_campaign(
        manager, client, title="Frist", product=product, due_mode="days_after_confirmation",
        due_days=9, fixed_price_cents=250,
    )
    row = CampaignProduct.objects.get(campaign=days_campaign)
    order = services.create_own_order(request_for(member_user, member_client), days_campaign.pk,
                                      {str(row.pk): 2}, submission_id=uuid4())
    assert order.due_on == timezone.localdate() + timedelta(days=9)
    assert order.total_cents == DAYS_ORDER_TOTAL_CENTS
    # Member eligibility/status and board visibility deny ordering.
    approve_orders("ORDINARY", False, actor=manager)
    with pytest.raises(ValidationError, match="nicht für Sammelbestellungen"):
        services.create_own_order(request_for(member_user, member_client), campaign.pk,
                                  {str(first.pk): 1}, submission_id=uuid4())
    approve_orders("ORDINARY", True, actor=manager)
    MembershipStatusPeriod.objects.filter(member=member).update(status="ended")
    with pytest.raises(PermissionDenied):
        services.create_own_order(request_for(member_user, member_client), campaign.pk,
                                  {str(first.pk): 1}, submission_id=uuid4())
    MembershipStatusPeriod.objects.filter(member=member).update(status="active")
    Campaign.objects.filter(pk=campaign.pk).update(visibility="board")
    with pytest.raises(PermissionDenied):
        services.create_own_order(request_for(member_user, member_client), campaign.pk,
                                  {str(first.pk): 1}, submission_id=uuid4())
    Campaign.objects.filter(pk=campaign.pk).update(visibility="members")
    # Anonymous/foreign member direct services are denied.
    outsider_user, outsider_member, outsider_client = make_member("orders-checkout-outsider")
    with pytest.raises(PermissionDenied):
        services.cancel_own_order(
            request_for(outsider_user, outsider_client), order.pk, 0, reason="Fremd",
        )
    # Campaign configuration validation is server-side and DB backed.
    with pytest.raises(ValidationError, match="Fälligkeitsdatum"):
        services.create_campaign(request, {
            "title": "Ohne Datum", "description": "", "visibility": "members", "price_mode": "fixed",
            "order_opens_at": timezone.now(), "order_closes_at": timezone.now() + timedelta(days=1),
            "payment_due_mode": "fixed_date", "payment_due_on": None, "payment_due_days": None,
        })
    with pytest.raises(ValidationError, match="Zahlungsfrist"):
        services.create_campaign(request, {
            "title": "Frist null", "description": "", "visibility": "members", "price_mode": "fixed",
            "order_opens_at": timezone.now(), "order_closes_at": timezone.now() + timedelta(days=1),
            "payment_due_mode": "days_after_confirmation", "payment_due_on": None, "payment_due_days": 0,
        })


def test_admin_cancel_confirmed_reduces_receivable_atomically_and_paid_blocks(context):
    manager, client, admin_request, member_user, member, member_client = context
    campaign, first, second, _, _ = multi_product_campaign(manager, client, title="Storno")
    order = services.create_own_order(
        request_for(member_user, member_client), campaign.pk,
        {str(first.pk): 2, str(second.pk): 1}, submission_id=uuid4(),
    )
    original_total = order.total_cents
    receivable = order.payment_receivable
    assert balances.outstanding(receivable) == original_total
    cancelled = services.cancel_offline_order(
        admin_request, order.pk, 0, "Kunde storniert",
    )
    assert cancelled.status == "cancelled" and cancelled.revision == 1
    assert cancelled.cancellation_reason == "Kunde storniert" and cancelled.cancelled_by_id == manager.pk
    adjustment = ReceivableAdjustment.objects.get(receivable=receivable)
    assert (adjustment.source, adjustment.reference) == ("orders:cancel", order.order_number)
    assert adjustment.delta_cents == -original_total
    assert receivable.amount_cents == original_total  # immutable original liability
    assert balances.liability(receivable) == 0 and balances.outstanding(receivable) == 0
    assert cancelled.total_cents == original_total  # immutable snapshot
    assert OrderAudit.objects.filter(order=order, action="order_cancelled").count() == 1
    # Duplicate/stale cancellations never create another adjustment or audit.
    with pytest.raises(ValidationError, match="bereits storniert"):
        services.cancel_offline_order(admin_request, order.pk, 1, "Nochmal")
    assert ReceivableAdjustment.objects.count() == 1
    assert OrderAudit.objects.filter(order=order, action="order_cancelled").count() == 1

    # A paid/assigned receivable blocks cancellation atomically; explicit finance handling remains.
    second_order = services.create_own_order(
        request_for(member_user, member_client), campaign.pk,
        {str(first.pk): 2}, submission_id=uuid4(),
    )
    claim = second_order.payment_receivable
    payment = ledger.record_manual_payment(
        member=member, source="synthetic", reference="orders-payment", amount_cents=PARTIAL_PAYMENT_CENTS,
        method="bank", reason="Synthetische Überweisung", actor=manager,
    )
    allocation = ledger.allocate(
        payment=payment, receivable=claim, source="synthetic", reference="orders-allocation",
        amount_cents=PARTIAL_PAYMENT_CENTS, reason="Teilzahlung", actor=manager,
    )
    with pytest.raises(ValidationError, match="Storno nicht möglich"):
        services.cancel_offline_order(admin_request, second_order.pk, 0, "Storno trotz Zahlung")
    second_order.refresh_from_db()
    assert second_order.status == "confirmed" and second_order.revision == 0
    assert not ReceivableAdjustment.objects.filter(receivable=claim).exists()
    assert balances.outstanding(claim) == second_order.total_cents - PARTIAL_PAYMENT_CENTS
    assert balances.credit(payment) == 0 and Payment.objects.count() == 1
    # Existing error path leaves everything untouched; releasing allocation allows cancellation.
    assert Allocation.objects.filter(pk=allocation.pk).exists()
    ledger.release(allocation=allocation, source="synthetic", reference="orders-release",
                   amount_cents=PARTIAL_PAYMENT_CENTS, reason="Zuordnung aufgelöst", actor=manager)
    cancelled_second = services.cancel_offline_order(admin_request, second_order.pk, 0, "Nach Rücknahme")
    assert cancelled_second.status == "cancelled"
    assert balances.outstanding(claim) == 0
    assert Payment.objects.count() == 1 and balances.credit(payment) == PARTIAL_PAYMENT_CENTS
    # Scoped admin without member scope cannot cancel, nor can a foreign campaign scope.
    campaign_scoped, campaign_scoped_client = account(
        "orders-cancel-campaign-only", ORDERS_MANAGE, scope=("orders", str(campaign.pk)),
    )
    third = services.create_own_order(
        request_for(member_user, member_client), campaign.pk,
        {str(first.pk): 1}, submission_id=uuid4(),
    )
    with pytest.raises(PermissionDenied):
        services.cancel_offline_order(
            request_for(campaign_scoped, campaign_scoped_client), third.pk, 0, "Ohne Mitgliedsscope",
        )
    wrong_member, wrong_client = account("orders-cancel-wrong-member", ORDERS_MANAGE)
    DirectPermissionGrant.objects.create(
        user=wrong_member, permission=MEMBERS_READ, scope_resource="members",
        scope_id=str(uuid4()),
    )
    with pytest.raises(PermissionDenied):
        services.cancel_offline_order(request_for(wrong_member, wrong_client), third.pk, 0, "Falscher Scope")
    third.refresh_from_db()
    assert third.status == "confirmed"


def test_variable_tiers_finalization_confirmation_and_snapshots(local_cms):
    manager, client, admin_request = setup_admin("orders-variable-admin")
    members = [make_member(f"orders-variable-{index}") for index in range(4)]
    _, _, _, product = make_catalog(manager, client, suffix="-varlife")
    campaign = make_campaign(
        manager, client, title="Staffel", product=product, price_mode="variable",
        tiers=((1, 1200), (10, SECOND_TIER_PRICE_CENTS), (20, 800)), max_quantity=20,
        due_mode="days_after_confirmation", due_days=14,
    )
    row = CampaignProduct.objects.get(campaign=campaign)
    orders = [
        services.create_own_order(request_for(user, browser), campaign.pk, {str(row.pk): quantity},
                                  submission_id=uuid4())
        for (user, _member, browser), quantity in zip(
            members, (6, 5, 2, 10), strict=True,
        )
    ]
    assert all(order.status == "reserved" and order.total_cents is None and order.payment_receivable is None
               for order in orders)
    assert all(item.unit_price_cents is None and item.line_total_cents is None
               for order in orders for item in order.items.all())
    assert not ReceivableAdjustment.objects.exists() and not Receivable.objects.exists()
    # Cancelled reservation is excluded from the campaign total; 6 + 5 + 2 = 13 -> tier 10 at 10,00 EUR.
    services.cancel_own_order(request_for(members[3][0], members[3][2]), orders[3].pk, 0, reason="Doch nicht")
    campaign.refresh_from_db()
    closed = services.close_campaign(admin_request, campaign.pk, campaign.revision)
    assert closed.status == "closed"
    with pytest.raises(ValidationError, match="Endpreise"):
        services.confirm_own_order(request_for(members[0][0], members[0][2]), orders[0].pk, 0)
    campaign.refresh_from_db()
    finalized = services.finalize_campaign_prices(admin_request, campaign.pk, campaign.revision)
    row.refresh_from_db()
    assert row.final_total_quantity == FINALIZED_TOTAL_QUANTITY
    assert row.final_unit_price_cents == SECOND_TIER_PRICE_CENTS
    assert finalized.prices_finalized_at is not None
    # Preview on the member order computes the exact final total without writing a receivable.
    projection = selectors.member_order_projection(
        request_for(members[0][0], members[0][2], method="get"), orders[0].pk,
    )
    assert projection["can_confirm"] is True
    assert projection["confirmation_preview"]["total_cents"] == CONFIRMED_VARIABLE_TOTAL_CENTS
    assert Receivable.objects.count() == 0
    # Explicit member confirmation creates the binding snapshot and receivable.
    confirmed = services.confirm_own_order(
        request_for(members[0][0], members[0][2]), orders[0].pk, 0,
    )
    assert confirmed.status == "confirmed" and confirmed.total_cents == CONFIRMED_VARIABLE_TOTAL_CENTS
    assert confirmed.due_on == timezone.localdate() + timedelta(days=14)
    assert confirmed.payment_receivable.amount_cents == CONFIRMED_VARIABLE_TOTAL_CENTS
    assert confirmed.payment_receivable.reference == confirmed.order_number
    item = confirmed.items.get()
    assert item.unit_price_cents == SECOND_TIER_PRICE_CENTS
    assert item.line_total_cents == CONFIRMED_VARIABLE_TOTAL_CENTS
    assert OrderAudit.objects.filter(order=confirmed, action="order_confirmed").count() == 1
    _assert_offline_variable_confirmation(campaign, orders, members)
    # Member cannot confirm/cancel a confirmed order again; after close only admin cancels reservations.
    with pytest.raises(ValidationError):
        services.confirm_own_order(request_for(members[0][0], members[0][2]), orders[0].pk, 1)
    with pytest.raises(ValidationError, match="unbestätigte Reservierungen"):
        services.cancel_own_order(request_for(members[0][0], members[0][2]), orders[0].pk, 1, reason="Zu spät")
    with pytest.raises(ValidationError, match="offenen Bestellphase"):
        services.cancel_own_order(
            request_for(members[2][0], members[2][2]), orders[2].pk, 0, reason="Nach Schluss",
        )
    later = services.cancel_offline_order(admin_request, orders[2].pk, 0, "Verwaltung nach Schluss")
    assert later.status == "cancelled" and later.cancellation_reason == "Verwaltung nach Schluss"
    assert OrderAudit.objects.filter(order=later, action="order_cancelled").count() == 1
    assert Receivable.objects.count() == CONFIRMED_RECEIVABLE_COUNT
    # Finalized prices are immutable; updates are rejected after publication.
    campaign.refresh_from_db()
    with pytest.raises(ValidationError, match="nur einmal"):
        services.finalize_campaign_prices(admin_request, campaign.pk, campaign.revision)
    with pytest.raises(ValidationError, match="Entwurf"):
        services.update_campaign_product(admin_request, campaign.pk, row.pk, campaign.revision, {
            "product": product, "fixed_unit_price_cents": None, "min_quantity": 1,
            "max_quantity": 20, "position": 0, "tiers": [(1, 1)],
        })


def test_fixed_confirmed_member_edit_before_deadline_adjusts_receivable(context):
    manager, client, admin_request, member_user, member, member_client = context
    campaign, first, second, _, _ = multi_product_campaign(
        manager, client, title="Fixpreis ändern", price_mode="fixed",
    )
    order = services.create_own_order(
        request_for(member_user, member_client), campaign.pk,
        {str(first.pk): "3", str(second.pk): "2"}, submission_id=uuid4(),
    )
    assert order.status == "confirmed" and order.total_cents == FIXED_ORDER_TOTAL_CENTS
    receivable = order.payment_receivable
    detail_url = reverse("orders:order_detail", kwargs={"order_id": order.pk})
    edit_url = reverse("orders:order_edit", kwargs={"order_id": order.pk})
    detail = member_client.get(detail_url)
    assert detail.status_code == HTTPStatus.OK
    assert "Bestellung ändern" in detail.content.decode()
    editor = member_client.get(edit_url)
    assert editor.status_code == HTTPStatus.OK
    assert "Bestellung ändern" in editor.content.decode()
    # Reducing quantities updates the immutable snapshot through the controlled amendment path
    # and adjusts the linked receivable with a stable ledger source/reference.
    reduced = member_client.post(edit_url, {
        "expected": 0, f"qty_{first.pk.hex}": "1", f"qty_{second.pk.hex}": "1",
        "reason": "Weniger bestellt",
    })
    assert reduced.status_code == HTTPStatus.FOUND and reduced.url == detail_url
    order.refresh_from_db()
    receivable.refresh_from_db()
    new_total = 1250 + 333
    assert order.status == "confirmed" and order.revision == 1
    assert order.total_cents == new_total
    assert order.payment_receivable_id == receivable.pk
    assert balances.liability(receivable) == new_total
    assert balances.outstanding(receivable) == new_total
    adjustment = ReceivableAdjustment.objects.get(receivable=receivable)
    assert (adjustment.source, adjustment.reference, adjustment.delta_cents) == (
        "orders:amend", f"{order.order_number}:1", new_total - FIXED_ORDER_TOTAL_CENTS,
    )
    audit = OrderAudit.objects.get(order=order, action="order_amended")
    assert audit.details["total_before"] == FIXED_ORDER_TOTAL_CENTS
    assert audit.details["total_after"] == new_total
    assert audit.details["adjustment_cents"] == new_total - FIXED_ORDER_TOTAL_CENTS
    assert {(item.quantity, item.unit_price_cents) for item in order.items.all()} == {
        (1, 1250), (1, 333),
    }
    assert OrderAudit.objects.filter(order=order, action="order_updated").count() == 0
    # Normal model/queryset protection remains active outside the controlled amendment path.
    with pytest.raises(ValueError, match="unveränderlich"):
        order.total_cents = 1
        order.save()
    with pytest.raises(ValueError, match="unveränderlich"):
        order.items.first().delete()
    with pytest.raises(ValueError, match="unveränderlich"):
        OrderItem.objects.filter(order=order).delete()
    # Increasing quantities works as well and appends another adjustment.
    increased = member_client.post(edit_url, {
        "expected": 1, f"qty_{first.pk.hex}": "4", f"qty_{second.pk.hex}": "2",
        "reason": "Mehr bestellt",
    })
    assert increased.status_code == HTTPStatus.FOUND
    order.refresh_from_db()
    larger_total = 4 * 1250 + 2 * 333
    assert order.revision == 2 and order.total_cents == larger_total
    adjustments = list(ReceivableAdjustment.objects.filter(receivable=receivable).order_by("pk"))
    assert [(row.reference, row.delta_cents) for row in adjustments] == [
        (f"{order.order_number}:1", new_total - FIXED_ORDER_TOTAL_CENTS),
        (f"{order.order_number}:2", larger_total - new_total),
    ]
    assert balances.liability(receivable) == larger_total
    # A partially assigned receivable blocks reductions without partial booking.
    payment = ledger.record_manual_payment(
        member=member, source="synthetic", reference="fixed-amend-payment",
        amount_cents=2000, method="bank", reason="Synthetische Teilzahlung", actor=manager,
    )
    ledger.allocate(
        payment=payment, receivable=receivable, source="synthetic", reference="fixed-amend-alloc",
        amount_cents=2000, reason="Teilzahlung", actor=manager,
    )
    with pytest.raises(ValidationError, match="Änderung nicht möglich"):
        services.update_own_order(
            request_for(member_user, member_client), order.pk, 2,
            {str(first.pk): 1, str(second.pk): 1}, reason="Zu klein nach Zahlung",
        )
    order.refresh_from_db()
    receivable.refresh_from_db()
    assert order.total_cents == larger_total and order.revision == 2
    assert balances.liability(receivable) == larger_total
    assert ReceivableAdjustment.objects.filter(receivable=receivable).count() == 2
    # Deadline still closes member editing; admin cancellation remains available.
    Campaign.objects.filter(pk=campaign.pk).update(order_closes_at=timezone.now() - timedelta(minutes=1))
    with pytest.raises(ValidationError, match="derzeit nicht geändert"):
        services.update_own_order(
            request_for(member_user, member_client), order.pk, 2,
            {str(first.pk): 3, str(second.pk): 2}, reason="Nach Frist",
        )
    assert member_client.get(edit_url).status_code == HTTPStatus.FORBIDDEN


def test_fixed_confirmed_edit_blocked_after_pickup(local_cms):
    manager, client, admin_request = setup_admin("orders-fixed-pickup-admin")
    member_user, member, member_client = make_member("orders-fixed-pickup-member")
    campaign, first, _, _, _ = multi_product_campaign(
        manager, client, title="Fixpreis Abholung", price_mode="fixed",
    )
    order = services.create_own_order(
        request_for(member_user, member_client), campaign.pk, {str(first.pk): "2"},
        submission_id=uuid4(),
    )
    services.mark_pickup_ready(admin_request, order.pk, order.revision)
    order.refresh_from_db()
    assert order.pickup_status == "ready"
    edit_url = reverse("orders:order_edit", kwargs={"order_id": order.pk})
    assert member_client.get(edit_url).status_code == HTTPStatus.FORBIDDEN
    with pytest.raises(ValidationError, match="Abholung"):
        services.update_own_order(
            request_for(member_user, member_client), order.pk, order.revision,
            {str(first.pk): "1"}, reason="Nach Abholbereit",
        )
    order.refresh_from_db()
    assert order.total_cents == 2 * 1250 and order.revision == 1


def test_campaign_list_and_detail_offer_existing_order_edit_instead_of_duplicate(context):
    manager, client, admin_request, member_user, member, member_client = context
    campaign, first, second, _, _ = multi_product_campaign(
        manager, client, title="Einmal bestellen", price_mode="fixed",
    )
    order = services.create_own_order(
        request_for(member_user, member_client), campaign.pk,
        {str(first.pk): "2", str(second.pk): "1"}, submission_id=uuid4(),
    )
    edit_url = reverse("orders:order_edit", kwargs={"order_id": order.pk})
    campaign_url = reverse("orders:campaign_detail", kwargs={"campaign_id": campaign.pk})
    listing = member_client.get(reverse("orders:index"))
    assert listing.status_code == HTTPStatus.OK
    listing_html = listing.content.decode()
    assert "Bestellung ändern" in listing_html
    assert edit_url in listing_html
    assert "Ansehen und bestellen" not in listing_html
    detail = member_client.get(campaign_url)
    assert detail.status_code == HTTPStatus.OK
    detail_html = detail.content.decode()
    assert "Bestehende Bestellung" in detail_html
    assert order.order_number in detail_html
    assert edit_url in detail_html
    assert 'data-order-preview-form' not in detail_html
    assert "Bestellung verbindlich abschließen" not in detail_html
    # Even a stale/manipulated new-order POST is redirected to the existing order, not duplicated.
    submitted = member_client.post(campaign_url, {
        "action": "order", "submission_id": str(uuid4()),
        f"qty_{first.pk.hex}": "3", f"qty_{second.pk.hex}": "2",
    })
    assert submitted.status_code == HTTPStatus.FOUND
    assert submitted.url == edit_url
    assert Order.objects.count() == 1
    assert OrderItem.objects.get(order=order, campaign_product=first).quantity == 2
    assert ReceivableAdjustment.objects.count() == 0
    with pytest.raises(ValidationError, match="besteht bereits eine Bestellung"):
        services.create_own_order(
            request_for(member_user, member_client), campaign.pk,
            {str(first.pk): 1}, submission_id=uuid4(),
        )
    assert Order.objects.count() == 1
    # Another eligible member without an own order can still open the normal cart form.
    other_user, _other_member, other_client = make_member("orders-second-member")
    other_detail = other_client.get(campaign_url)
    assert other_detail.status_code == HTTPStatus.OK
    assert 'data-order-preview-form' in other_detail.content.decode()
    assert "Bestellung verbindlich abschließen" in other_detail.content.decode()
    # A cancelled order no longer blocks a new self-service order.
    services.cancel_offline_order(admin_request, order.pk, 0, "Doch nicht")
    again = member_client.get(campaign_url)
    assert again.status_code == HTTPStatus.OK
    assert 'data-order-preview-form' in again.content.decode()
    assert "Bestehende Bestellung" not in again.content.decode()
    listing_again = member_client.get(reverse("orders:index"))
    assert "Ansehen und bestellen" in listing_again.content.decode()
    assert edit_url not in listing_again.content.decode()


def test_campaign_list_offers_reservation_edit_for_variable_order(context):
    manager, client, admin_request, member_user, member, member_client = context
    campaign, first, _, _, _ = multi_product_campaign(
        manager, client, title="Variable ändern", price_mode="variable", products=[(1, 1000)],
    )
    order = services.create_own_order(
        request_for(member_user, member_client), campaign.pk, {str(first.pk): "2"},
        submission_id=uuid4(),
    )
    assert order.status == "reserved"
    edit_url = reverse("orders:order_edit", kwargs={"order_id": order.pk})
    listing = member_client.get(reverse("orders:index"))
    assert listing.status_code == HTTPStatus.OK
    assert "Reservierung ändern" in listing.content.decode()
    assert edit_url in listing.content.decode()
    assert "Ansehen und bestellen" not in listing.content.decode()


def test_variable_edit_cancel_admin_correction_and_scope(context):
    manager, client, admin_request, member_user, member, member_client = context
    campaign, first, second, _, _ = multi_product_campaign(
        manager, client, title="Reservierung", price_mode="variable", products=[(1, 1000), (5, 900)],
    )
    order = services.create_own_order(
        request_for(member_user, member_client), campaign.pk, {str(first.pk): 3}, submission_id=uuid4(),
    )
    assert order.status == "reserved" and order.total_cents is None
    edited = services.update_own_order(
        request_for(member_user, member_client), order.pk, 0, {str(first.pk): "4", str(second.pk): "1"},
        reason="Menge korrigiert",
    )
    assert edited.revision == 1 and edited.items.count() == EDITED_ITEM_COUNT
    audit = OrderAudit.objects.get(order=order, action="order_updated")
    assert audit.details["reason"] == "Menge korrigiert" and len(audit.details["before"]) == 1
    with pytest.raises(ValidationError, match="inzwischen geändert"):
        services.update_own_order(
            request_for(member_user, member_client), order.pk, 0, {str(first.pk): 2},
        )
    # Admin correction before preisfinalization requires reason and member scope.
    admin_edit = services.update_offline_order(
        admin_request, order.pk, 1, {str(first.pk): 5}, reason="Telefonische Korrektur",
    )
    assert admin_edit.revision == SECOND_REVISION
    assert admin_edit.items.get().quantity == ADMIN_CORRECTED_QUANTITY
    with pytest.raises(ValidationError, match="Grund"):
        services.update_offline_order(admin_request, order.pk, 2, {str(first.pk): 1}, reason=" ")
    with pytest.raises(ValidationError, match="inzwischen geändert"):
        services.update_offline_order(admin_request, order.pk, 1, {str(first.pk): 1}, reason="Alt")
    # Member cannot edit foreign order; admin without member scope cannot edit.
    other_user, _other_member, other_client = make_member("orders-edit-foreign")
    with pytest.raises(PermissionDenied):
        services.update_own_order(
            request_for(other_user, other_client), order.pk, 2, {str(first.pk): 1},
        )
    campaign_scoped, campaign_scoped_client = account(
        "orders-edit-campaign-only", ORDERS_MANAGE, scope=("orders", str(campaign.pk)),
    )
    with pytest.raises(PermissionDenied):
        services.update_offline_order(
            request_for(campaign_scoped, campaign_scoped_client), order.pk, 2, {str(first.pk): 1},
            reason="Ohne Mitgliedsscope",
        )
    # After close member edit/cancel are denied; admin correction remains allowed until finalization.
    campaign.refresh_from_db()
    services.close_campaign(admin_request, campaign.pk, campaign.revision)
    with pytest.raises(ValidationError, match="derzeit nicht geändert"):
        services.update_own_order(
            request_for(member_user, member_client), order.pk, 2, {str(first.pk): 1},
        )
    with pytest.raises(ValidationError, match="offenen Bestellphase"):
        services.cancel_own_order(
            request_for(member_user, member_client), order.pk, 2, reason="Nach Schluss",
        )
    campaign.refresh_from_db()
    corrected = services.update_offline_order(
        admin_request, order.pk, 2, {str(first.pk): 6}, reason="Korrektur nach Schluss",
    )
    assert corrected.revision == THIRD_REVISION
    campaign.refresh_from_db()
    services.finalize_campaign_prices(admin_request, campaign.pk, campaign.revision)
    campaign.refresh_from_db()
    with pytest.raises(ValidationError, match="Korrektur"):
        services.update_offline_order(
            admin_request, order.pk, 3, {str(first.pk): 1}, reason="Nach Preisfeststellung",
        )
    with pytest.raises(ValidationError, match="offenen Bestellphase"):
        services.cancel_own_order(
            request_for(member_user, member_client), order.pk, 3, reason="Nach Preisfeststellung",
        )
    cancelled = services.cancel_offline_order(admin_request, order.pk, 3, "Verwaltung nach Pflicht")
    assert cancelled.status == "cancelled" and cancelled.cancellation_reason == "Verwaltung nach Pflicht"
    assert OrderAudit.objects.filter(order=order, action="order_cancelled").count() == 1


@pytest.mark.django_db(transaction=True)
def test_parallel_submission_and_finalization_with_separate_connections(local_cms):
    manager, client, admin_request = setup_admin("orders-race-admin")
    member_user, member, member_client = make_member("orders-race-member")
    _, _, _, product = make_catalog(manager, client, suffix="-race")
    campaign = make_campaign(
        manager, client, title="Race", product=product, price_mode="variable",
        tiers=((1, 1000), (5, 900)),
    )
    row = CampaignProduct.objects.get(campaign=campaign)
    submission = uuid4()
    ids = _submit_concurrently(member_user, member_client, campaign, row, submission)
    assert len(set(ids)) == 1
    assert Order.objects.count() == 1 and OrderAudit.objects.filter(action="order_created").count() == 1
    order = Order.objects.get()

    # Concurrent finalization calls under the shared lock: exactly one succeeds, no duplicate audit.
    campaign.refresh_from_db()
    services.close_campaign(admin_request, campaign.pk, campaign.revision)
    campaign.refresh_from_db()
    results = _race_outcome(
        lambda: services.finalize_campaign_prices(
            request_for(manager, client), campaign.pk, campaign.revision,
        ),
    )
    assert results == ["lost", "won"]
    row.refresh_from_db()
    assert row.final_total_quantity == FINALIZED_RACE_QUANTITY
    assert row.final_unit_price_cents == SECOND_TIER_PRICE_CENTS
    assert OrderAudit.objects.filter(campaign=campaign, action="campaign_prices_finalized").count() == 1

    # Concurrent confirmation of the same reservation: one binding snapshot/receivable, one loser.
    results = _race_outcome(
        lambda: services.confirm_own_order(request_for(member_user, member_client), order.pk, 0),
    )
    assert results == ["lost", "won"]
    order.refresh_from_db()
    assert order.status == "confirmed" and order.total_cents == RACE_ORDER_TOTAL_CENTS
    assert Receivable.objects.count() == 1
    assert OrderAudit.objects.filter(order=order, action="order_confirmed").count() == 1

    # Concurrent cancellation of the same binding order: exactly one adjustment and audit.
    results = _race_outcome(
        lambda: services.cancel_offline_order(request_for(manager, client), order.pk, 1, "Race-Storno"),
    )
    assert results == ["lost", "won"]
    order.refresh_from_db()
    assert order.status == "cancelled" and order.total_cents == RACE_ORDER_TOTAL_CENTS
    assert ReceivableAdjustment.objects.filter(receivable=order.payment_receivable).count() == 1
    assert balances.outstanding(order.payment_receivable) == 0
    assert OrderAudit.objects.filter(order=order, action="order_cancelled").count() == 1
