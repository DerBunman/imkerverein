"""Regression tests for the fifth independent review round on B05 collective orders."""
import json
from concurrent.futures import ThreadPoolExecutor
from http import HTTPStatus
from io import StringIO
from threading import Event
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.db import IntegrityError, close_old_connections, connection, connections, transaction
from django.urls import reverse
from django.utils import timezone

from accounts.permissions import PermissionCode
from fulfillment.models import OrderPickup, OrderPickupLine, allow_document_child_inserts
from orders import selectors, services
from orders.models import (
    Order,
    OrderAmendment,
    OrderItemCorrection,
    OrderShortfallCredit,
    allow_pending_amendment,
)
from payments import integrity, ledger
from payments.models import ReceivableAdjustment

from .helpers import account
from .orders_helpers import (
    MEMBERS_MANAGE,
    MEMBERS_READ,
    ORDERS_MANAGE,
    advance_to_fulfilling,
    amendment_preview_token,
    approve_orders,
    make_campaign,
    make_catalog,
    make_member,
    order_preview_token,
    request_for,
    shortfall_preview_token,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]

PAYMENTS_MANAGE = PermissionCode.PAYMENTS_MANAGE


def _admin(name="orders-fifth-admin"):
    manager, client = account(
        name, ORDERS_MANAGE, MEMBERS_READ, MEMBERS_MANAGE, PAYMENTS_MANAGE,
    )
    approve_orders("ORDINARY", True, actor=manager)
    return manager, client, request_for(manager, client)


def _fixed_order(manager, client, name, *, quantity=2, price=500):
    member_user, member, member_client = make_member(name)
    campaign = make_campaign(
        manager, client, title=f"Fifth {name}", fixed_price_cents=price,
        max_quantity=30, suffix=f"-{name}",
    )
    from orders.models import CampaignProduct

    row = CampaignProduct.objects.get(campaign=campaign)
    order = services.create_own_order(
        request_for(member_user, member_client), campaign.pk, {str(row.pk): quantity},
        submission_id=uuid4(),
    )
    return campaign, row, member_user, member, member_client, order


def _two_product_order(manager, client, name, quantities=None):
    from orders.models import CampaignProduct

    member_user, member, member_client = make_member(name)
    catalog_a = make_catalog(manager, client, suffix=f"-{name}-a")
    _, _, _, product_b = make_catalog(manager, client, suffix=f"-{name}-b")
    product_a = catalog_a[3]
    campaign = make_campaign(
        manager, client, title=f"Fifth two {name}", product=product_a, fixed_price_cents=500,
        max_quantity=20, publish=False, suffix=f"-{name}",
    )
    request = request_for(manager, client)
    services.add_campaign_product(request, campaign.pk, campaign.revision, {
        "product": product_b, "fixed_unit_price_cents": 700, "min_quantity": 1,
        "max_quantity": 20, "position": 1, "tiers": [],
    })
    campaign.refresh_from_db()
    services.publish_campaign(request, campaign.pk, campaign.revision)
    campaign.refresh_from_db()
    row_a = CampaignProduct.objects.get(campaign=campaign, product=product_a)
    row_b = CampaignProduct.objects.get(campaign=campaign, product=product_b)
    order = services.create_own_order(
        request_for(member_user, member_client), campaign.pk,
        quantities or {str(row_a.pk): 4, str(row_b.pk): 2}, submission_id=uuid4(),
    )
    return campaign, row_a, row_b, member_user, member, member_client, order


def _variable_campaign_with_order(manager, client, name):
    from orders.models import CampaignProduct

    member_user, member, member_client = make_member(name)
    campaign = make_campaign(
        manager, client, title=f"Fifth var {name}", price_mode="variable",
        tiers=((1, 1000),), max_quantity=20, suffix=f"-{name}",
    )
    row = CampaignProduct.objects.get(campaign=campaign)
    order = services.create_own_order(
        request_for(member_user, member_client), campaign.pk, {str(row.pk): 2},
        submission_id=uuid4(),
        preview_token=order_preview_token(campaign, member, {str(row.pk): 2}),
    )
    campaign.refresh_from_db()
    services.close_campaign(request_for(manager, client), campaign.pk, campaign.revision)
    campaign.refresh_from_db()
    return campaign, row, member_user, member, member_client, order


def test_invoice_ledger_values_come_from_one_consistent_snapshot(local_cms):
    manager, client, admin_request = _admin("orders-fifth-invoice-snapshot")
    campaign, row, member_user, member, member_client, order = _fixed_order(
        manager, client, "orders-fifth-invoice-snapshot-member", quantity=2, price=500,
    )
    payment = ledger.record_manual_payment(
        member=member, source="synthetic", reference="fifth-invoice-pay",
        amount_cents=400, method="bank", reason="Teilzahlung", actor=manager,
    )
    ledger.allocate(
        payment=payment, receivable=order.payment_receivable, source="synthetic",
        reference="fifth-invoice-alloc", amount_cents=400, reason="Teilzahlung",
        actor=manager,
    )
    request = request_for(member_user, member_client, method="get")
    with patch(
        "payments.balances.liability",
        side_effect=AssertionError("Liability must not be a separate query"),
    ), patch(
        "payments.balances.assigned",
        side_effect=AssertionError("Assigned must not be a separate query"),
    ), patch(
        "payments.balances.outstanding",
        side_effect=AssertionError("Outstanding must not be a separate query"),
    ):
        projection = selectors.member_invoice_context(request, order.pk)
    assert projection["liability_cents"] == 1000
    assert projection["assigned_cents"] == 400
    assert projection["outstanding_cents"] == 600
    assert projection["outstanding_cents"] == (
        projection["liability_cents"] - projection["assigned_cents"]
    )
    # The single SQL snapshot is also used for the rendered invoice.
    page = member_client.get(reverse("orders:invoice", kwargs={"order_id": order.pk}))
    assert page.status_code == HTTPStatus.OK
    assert page.context["outstanding_cents"] == 600
    assert page.context["status_label"] == "Teilweise bezahlt"
    assert integrity.scan() == {}
    assert campaign and row and member


@pytest.mark.django_db(transaction=True)
def test_invoice_stays_consistent_during_parallel_payment_and_credit(local_cms):
    manager, client, admin_request = _admin("orders-fifth-invoice-race")
    campaign, row, member_user, member, member_client, order = _fixed_order(
        manager, client, "orders-fifth-invoice-race-member", quantity=4, price=500,
    )
    advance_to_fulfilling(admin_request, campaign)
    order.refresh_from_db()
    payment = ledger.record_manual_payment(
        member=member, source="synthetic", reference="fifth-race-pay",
        amount_cents=2000, method="bank", reason="Start", actor=manager,
    )
    ledger.allocate(
        payment=payment, receivable=order.payment_receivable, source="synthetic",
        reference="fifth-race-alloc", amount_cents=2000, reason="Start", actor=manager,
    )
    stop = Event()

    def writer():
        close_old_connections()
        try:
            for _index in range(6):
                if stop.is_set():
                    break
                credit_order = Order.objects.get(pk=order.pk)
                submission = uuid4()
                try:
                    services.credit_shortfall(
                        request_for(manager, client), credit_order.pk, credit_order.revision,
                        {str(row.pk): 1} if credit_order.payment_receivable.amount_cents else {},
                        submission, "Parallel", release_token=shortfall_preview_token(
                            request_for(manager, client), credit_order,
                            {str(row.pk): 1}, submission, "Parallel",
                            reference="Parallel", confirmed=True,
                        ),
                        short_delivery_reference="Parallel",
                        final_short_delivery_confirmed=True,
                    )
                except (ValidationError, PermissionDenied):
                    pass
                try:
                    services.cancel_offline_order(
                        request_for(manager, client), credit_order.pk, credit_order.revision,
                        "Parallel Storno",
                    )
                except (ValidationError, PermissionDenied):
                    pass
                break
            return "written"
        finally:
            connections.close_all()

    def reader():
        close_old_connections()
        try:
            for _index in range(20):
                current = Order.objects.get(pk=order.pk)
                projection = selectors.member_invoice_context(
                    request_for(member_user, member_client, method="get"), current.pk,
                )
                assert projection["outstanding_cents"] == (
                    projection["liability_cents"] - projection["assigned_cents"]
                )
                if projection["status_key"] == "open":
                    assert projection["outstanding_cents"] > 0
                if projection["status_key"] == "paid":
                    assert projection["outstanding_cents"] <= 0
            return "read"
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = sorted(pool.map(lambda fn: fn(), (writer, reader)))
    stop.set()
    assert results == ["read", "written"]
    assert integrity.scan() == {}


@pytest.mark.django_db(transaction=True)
def test_audit_order_invariants_command_is_clean_for_valid_service_records(local_cms):
    manager, client, admin_request = _admin("orders-fifth-audit-invariants")
    campaign, row, _u, _m, _mc, order = _fixed_order(
        manager, client, "orders-fifth-audit-invariants-member", quantity=4, price=500,
    )
    quantities = {str(row.pk): 5}
    services.update_offline_order(
        admin_request, order.pk, order.revision, quantities, reason="Gültige Korrektur",
        preview_token=amendment_preview_token(
            admin_request, order, quantities, admin=True,
        ),
    )
    campaign = advance_to_fulfilling(admin_request, campaign)
    order.refresh_from_db()
    submission = uuid4()
    services.credit_shortfall(
        admin_request, order.pk, order.revision, {str(row.pk): 1}, submission,
        "Gültige Fehlmenge", release_token=shortfall_preview_token(
            admin_request, order, {str(row.pk): 1}, submission, "Gültige Fehlmenge",
            reference="LS-AUDIT", confirmed=True,
        ),
        short_delivery_reference="LS-AUDIT", final_short_delivery_confirmed=True,
    )
    out = StringIO()
    call_command("audit_order_invariants", stdout=out)
    assert json.loads(out.getvalue()) == {"ok": True, "findings": {}}


def test_amendment_adjustment_delta_and_shortfall_links_are_enforced(local_cms):
    manager, client, _admin_request = _admin("orders-fifth-links")
    _c, row, _u, _m, _mc, order = _fixed_order(
        manager, client, "orders-fifth-links-member", quantity=4, price=500,
    )
    item = order.items.get()
    wrong_adjustment = ReceivableAdjustment.objects.create(
        receivable=order.payment_receivable, source="fifth-links", reference="wrong-amend-delta",
        delta_cents=400, reason="Falscher Delta", actor=manager,
    )
    with pytest.raises(ValueError, match="Amendment-Delta"):
        with transaction.atomic():
            OrderAmendment.objects.create(
                order=order, actor=manager, source="verwaltung", reason="Falscher Delta",
                total_before_cents=order.total_cents,
                total_after_cents=order.total_cents + 500, delta_cents=500,
                adjustment=wrong_adjustment,
            )
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            OrderAmendment.objects.bulk_create([OrderAmendment(
                order=order, actor=manager, source="verwaltung", reason="Falscher Delta",
                total_before_cents=order.total_cents,
                total_after_cents=order.total_cents + 500, delta_cents=500,
                adjustment=wrong_adjustment,
            )])
    # DB deferred trigger also rejects the mismatched adjustment delta directly.
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            amendment_id = uuid4()
            with connection.cursor() as cursor:
                cursor.execute(
                    "INSERT INTO orders_orderamendment "
                    "(id, order_id, actor_id, source, reason, total_before_cents, "
                    " total_after_cents, delta_cents, adjustment_id, created_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    [amendment_id, order.pk, manager.pk, "verwaltung", "Trigger falsch",
                     order.total_cents, order.total_cents + 500, 500,
                     wrong_adjustment.pk, timezone.now()],
                )
            with allow_pending_amendment(amendment_id):
                OrderItemCorrection.objects.create(
                    amendment_id=amendment_id, order_item=item, quantity_delta=1,
                    before_quantity=4, after_quantity=5, unit_price_cents=500,
                    amount_delta_cents=500,
                )
            with connection.cursor() as cursor:
                cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    # Shortfall credit adjustment delta/link is enforced on model and DB paths.
    wrong_shortfall_adjustment = ReceivableAdjustment.objects.create(
        receivable=order.payment_receivable, source="fifth-links",
        reference="wrong-credit-delta", delta_cents=-50, reason="Falsche Gutschrift",
        actor=manager,
    )
    with pytest.raises(ValueError, match="Gutschrift"):
        OrderShortfallCredit(
            order=order, submission_id=uuid4(), reason="Falsch", actor=manager,
            positions=[], total_cents=100, short_delivery_reference="LS",
            final_short_delivery_confirmed=True, legacy_without_evidence=False,
            payment_receivable=order.payment_receivable,
            adjustment=wrong_shortfall_adjustment,
        ).save()
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            OrderShortfallCredit.objects.bulk_create([OrderShortfallCredit(
                order=order, submission_id=uuid4(), reason="Falsch", actor=manager,
                positions=[], total_cents=100, short_delivery_reference="LS",
                final_short_delivery_confirmed=True, legacy_without_evidence=False,
                payment_receivable=order.payment_receivable,
                adjustment=wrong_shortfall_adjustment,
            )])
    assert row and integrity.scan() == {}


def test_direct_pickup_lines_respect_effective_quantities_after_amendments_and_credits(local_cms):
    manager, client, admin_request = _admin("orders-fifth-pickup")
    campaign, row_a, row_b, _u, _m, _mc, order = _two_product_order(
        manager, client, "orders-fifth-pickup-member",
    )
    quantities = {str(row_a.pk): 2, str(row_b.pk): 2}
    services.update_offline_order(
        admin_request, order.pk, order.revision, quantities, reason="A reduziert",
        preview_token=amendment_preview_token(
            admin_request, order, quantities, admin=True,
        ),
    )
    order.refresh_from_db()
    item_a = order.items.get(campaign_product=row_a)
    pickup = OrderPickup.objects.create(
        order=order, kind="handover", reason="", note="Direkt",
        submission_id=uuid4(), submission_digest=b"h" * 32, actor=manager,
    )
    with allow_document_child_inserts(), pytest.raises(ValueError, match="wirksame"):
        OrderPickupLine.objects.create(
            pickup=pickup, order_item=item_a, quantity_delta=3,
        )
    with pytest.raises(IntegrityError):
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO fulfillment_orderpickupline "
                "(id, pickup_id, order_item_id, quantity_delta) VALUES (%s, %s, %s, %s)",
                [uuid4(), pickup.pk, item_a.pk, 3],
            )
    # Removing a position entirely blocks direct over-pickup as well.
    _campaign2, row_a2, row_b2, _u2, _m2, _mc2, order2 = _two_product_order(
        manager, client, "orders-fifth-pickup-removed",
    )
    removed = {str(row_a2.pk): 0, str(row_b2.pk): 2}
    services.update_offline_order(
        admin_request, order2.pk, order2.revision, removed, reason="A entfernt",
        preview_token=amendment_preview_token(
            admin_request, order2, removed, admin=True,
        ),
    )
    order2.refresh_from_db()
    item_a2 = order2.items.get(campaign_product=row_a2)
    pickup2 = OrderPickup.objects.create(
        order=order2, kind="handover", reason="", note="Direkt entfernt",
        submission_id=uuid4(), submission_digest=b"r" * 32, actor=manager,
    )
    with allow_document_child_inserts(), pytest.raises(ValueError, match="entfernte"):
        OrderPickupLine.objects.create(
            pickup=pickup2, order_item=item_a2, quantity_delta=1,
        )
    with pytest.raises(IntegrityError):
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO fulfillment_orderpickupline "
                "(id, pickup_id, order_item_id, quantity_delta) VALUES (%s, %s, %s, %s)",
                [uuid4(), pickup2.pk, item_a2.pk, 1],
            )
    # Credits reduce the effective allowed pickup quantity.
    credit_campaign, credit_row, _cu, _cm, _cmc, credit_order = _fixed_order(
        manager, client, "orders-fifth-pickup-credit", quantity=4, price=500,
    )
    advance_to_fulfilling(admin_request, credit_campaign)
    credit_order.refresh_from_db()
    submission = uuid4()
    services.credit_shortfall(
        admin_request, credit_order.pk, credit_order.revision, {str(credit_row.pk): 2},
        submission, "Teilgutschrift", release_token=shortfall_preview_token(
            admin_request, credit_order, {str(credit_row.pk): 2}, submission,
            "Teilgutschrift", reference="LS", confirmed=True,
        ), short_delivery_reference="LS", final_short_delivery_confirmed=True,
    )
    credit_order.refresh_from_db()
    credit_item = credit_order.items.get()
    pickup3 = OrderPickup.objects.create(
        order=credit_order, kind="handover", reason="", note="Nach Gutschrift",
        submission_id=uuid4(), submission_digest=b"c" * 32, actor=manager,
    )
    with allow_document_child_inserts(), pytest.raises(ValueError, match="wirksame"):
        OrderPickupLine.objects.create(
            pickup=pickup3, order_item=credit_item, quantity_delta=3,
        )
    with pytest.raises(IntegrityError):
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO fulfillment_orderpickupline "
                "(id, pickup_id, order_item_id, quantity_delta) VALUES (%s, %s, %s, %s)",
                [uuid4(), pickup3.pk, credit_item.pk, 3],
            )
    assert campaign and row_b and integrity.scan() == {}


@pytest.mark.django_db(transaction=True)
def test_finalization_preview_and_csv_share_one_stable_snapshot(local_cms):
    manager, client, admin_request = _admin("orders-fifth-preview-snapshot")
    campaign, row, _u, _m, _mc, order = _variable_campaign_with_order(
        manager, client, "orders-fifth-preview-snapshot-a",
    )
    baseline = services.finalization_preview_page(
        admin_request, campaign.pk, campaign.revision, page=1,
    )
    baseline_digest = baseline["snapshot"]["orders_digest"]
    item_pk = order.items.get().pk
    product_done = Event()
    update_done = Event()
    original_products = services._finalization_products

    def paused_products(target, *, lock=False):
        result = original_products(target, lock=lock)
        product_done.set()
        assert update_done.wait(timeout=10)
        return result

    def update_in_own_connection():
        close_old_connections()
        try:
            assert product_done.wait(timeout=10)
            with transaction.atomic():
                from orders.models import OrderItem

                OrderItem.objects.filter(pk=item_pk).update(quantity=4)
            update_done.set()
            return "updated"
        finally:
            connections.close_all()

    with patch.object(services, "_finalization_products", side_effect=paused_products):
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(update_in_own_connection)
            csv_data = services.finalization_preview_csv(
                admin_request, campaign.pk, campaign.revision,
            )
            assert future.result() == "updated"
    assert csv_data["snapshot"]["orders_digest"] == baseline_digest
    assert csv_data["row_count"] == 1
    csv_text = csv_data["csv_content"].decode("utf-8-sig")
    assert order.order_number in csv_text
    assert "20,00 €" in csv_text and "40,00 €" not in csv_text
    assert csv_data["preview_token"]
    # The old token is stale against the committed order change, while the CSV
    # itself and its digest/token describe the same consistent snapshot.
    with pytest.raises(ValidationError, match="veraltet|inzwischen geändert"):
        services.finalize_campaign_prices(
            admin_request, campaign.pk, campaign.revision,
            preview_token=csv_data["preview_token"],
        )
    # Same snapshot consistency for the paginated GET preview.
    campaign2, row2, _u2, _m2, _mc2, order2 = _variable_campaign_with_order(
        manager, client, "orders-fifth-preview-snapshot-b",
    )
    baseline2 = services.finalization_preview_page(
        admin_request, campaign2.pk, campaign2.revision, page=1,
    )
    product_done.clear()
    update_done.clear()
    item2_pk = order2.items.get().pk

    def update_second():
        close_old_connections()
        try:
            assert product_done.wait(timeout=10)
            with transaction.atomic():
                from orders.models import OrderItem

                OrderItem.objects.filter(pk=item2_pk).update(quantity=4)
            update_done.set()
            return "updated"
        finally:
            connections.close_all()

    with patch.object(services, "_finalization_products", side_effect=paused_products):
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(update_second)
            preview = services.finalization_preview_page(
                admin_request, campaign2.pk, campaign2.revision, page=1,
            )
            assert future.result() == "updated"
    assert preview["snapshot"]["orders_digest"] == baseline2["snapshot"]["orders_digest"]
    assert preview["orders"][0]["total_cents"] == baseline2["orders"][0]["total_cents"]
    assert preview["orders"][0]["total_label"] == "20,00 €"
    assert campaign and row and row2 and integrity.scan() == {}


def test_finalization_csv_limit_and_preview_growth_are_bounded(local_cms):
    manager, client, admin_request = _admin("orders-fifth-csv-limit")
    _, _, _, product = make_catalog(manager, client, suffix="-fifth-csv")
    campaign = make_campaign(
        manager, client, title="CSV Grenze", product=product, price_mode="variable",
        tiers=((1, 1000),), max_quantity=10, suffix="-fifth-csv",
    )
    from orders.models import CampaignProduct

    row = CampaignProduct.objects.get(campaign=campaign)
    orders = []
    for index in range(3):
        user, member, member_client = make_member(f"orders-fifth-csv-{index}")
        orders.append(services.create_own_order(
            request_for(user, member_client), campaign.pk, {str(row.pk): 1},
            submission_id=uuid4(),
            preview_token=order_preview_token(campaign, member, {str(row.pk): 1}),
        ))
    campaign.refresh_from_db()
    services.close_campaign(admin_request, campaign.pk, campaign.revision)
    campaign.refresh_from_db()
    url = reverse(
        "orders_admin:campaign_finalization_preview", kwargs={"campaign_id": campaign.pk},
    )
    with patch.object(services, "FINALIZATION_CSV_MAX_ROWS", 2):
        with pytest.raises(ValidationError, match="Zeilenzahl"):
            services.finalization_preview_csv(
                admin_request, campaign.pk, campaign.revision,
            )
        response = client.get(url, {"expected": campaign.revision, "format": "csv"})
        assert response.status_code == HTTPStatus.BAD_REQUEST
        assert b"Zeilenzahl" in response.content
    success = client.get(url, {"expected": campaign.revision, "format": "csv"})
    assert success.status_code == HTTPStatus.OK
    text = success.content.decode("utf-8-sig")
    assert all(order.order_number in text for order in orders)
    assert success["X-Finalization-Digest"]
    assert success["X-Finalization-Preview-Token"]
    # Full preview page remains bounded per page.
    with patch.object(services, "FINALIZATION_PREVIEW_ORDER_LIMIT", 2):
        first = client.get(url, {"expected": campaign.revision, "page": 1})
        second = client.get(url, {"expected": campaign.revision, "page": 2})
    assert first.status_code == HTTPStatus.OK and second.status_code == HTTPStatus.OK
    assert first.context["orders_page_count"] == 2
    seen = {
        row["order_number"]
        for page in (first.context["orders"], second.context["orders"])
        for row in page
    }
    assert seen == {order.order_number for order in orders}
    assert integrity.scan() == {}
