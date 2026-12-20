"""PostgreSQL concurrency tests for fulfillment idempotency and stock/pickup bounds."""
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier, Event
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.core.exceptions import ValidationError
from django.db import close_old_connections, connection, connections
from django.utils import timezone

from fulfillment import notifications as fulfillment_notifications
from fulfillment import selectors, services
from fulfillment.models import (
    GoodsReceipt,
    GoodsReceiptLine,
    OrderNotice,
    OrderPickup,
    SupplierOrder,
)
from notifications import outbox
from notifications.models import OutboxMessage
from orders import services as order_services
from orders.models import CampaignProduct

from .fulfillment_helpers import (
    close_campaign,
    create_supplier_order,
    make_supplier_campaign,
    mark_ready,
    new_product,
    place_order,
    request_for,
    setup_manager,
    supplier_preview,
    verify_email,
)
from .orders_helpers import make_member

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("fast_fixture_passwords")]

PARTIAL_PICKUP_QUANTITY = 2


def _race(operation, workers=2):
    barrier = Barrier(workers, timeout=10)

    def run(index):
        close_old_connections()
        try:
            barrier.wait()
            return operation(index)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(run, range(workers)))


def test_concurrent_supplier_order_replay_is_idempotent_with_one_audit(local_cms):
    manager, client, _request = setup_manager("race-supplier-manager")
    _, _, _, product = new_product(manager, client, label="race-supplier")
    campaign = make_supplier_campaign(
        manager, client, title="Race Lieferantenbestellung",
        products=[{"product": product, "price": 500, "max_quantity": 20}],
    )
    row = CampaignProduct.objects.get(campaign=campaign, product=product)
    user, _, member_client = make_member("race-supplier-member")
    place_order(user, member_client, campaign, {str(row.pk): 2})
    close_campaign(manager, client, campaign)
    preview = supplier_preview(manager, client, campaign, "Lieferant race-supplier")
    submission = uuid4()

    def submit(_index):
        return services.create_supplier_order(
            request_for(manager, client), campaign.pk, "Lieferant race-supplier",
            submission_id=submission, preview_digest=preview["preview_digest"],
            expected_campaign_revision=campaign.revision,
        ).pk

    results = _race(submit)
    assert len(set(results)) == 1
    assert SupplierOrder.objects.count() == 1
    assert SupplierOrder.objects.get().audit_events.count() == 1


def test_concurrent_receipt_corrections_cannot_make_received_negative(local_cms):
    manager, client, _request = setup_manager("race-receipt-manager")
    _, _, _, product = new_product(manager, client, label="race-receipt")
    campaign = make_supplier_campaign(
        manager, client, title="Race Wareneingang",
        products=[{"product": product, "price": 500, "max_quantity": 20}],
    )
    row = CampaignProduct.objects.get(campaign=campaign, product=product)
    user, _, member_client = make_member("race-receipt-member")
    place_order(user, member_client, campaign, {str(row.pk): 5})
    close_campaign(manager, client, campaign)
    supplier_order = create_supplier_order(manager, client, campaign, "Lieferant race-receipt")
    line = supplier_order.lines.get()
    services.record_goods_receipt(
        request_for(manager, client), supplier_order.pk, {str(line.pk): 2},
        submission_id=uuid4(),
    )

    def correct(_index):
        try:
            services.correct_goods_receipt(
                request_for(manager, client), supplier_order.pk, {str(line.pk): -2},
                reason="Rennen", submission_id=uuid4(),
            )
            return "won"
        except ValidationError:
            return "lost"

    results = sorted(_race(correct))
    assert results == ["lost", "won"]
    total = sum(
        GoodsReceiptLine.objects.filter(receipt__supplier_order=supplier_order).values_list(
            "quantity_delta", flat=True,
        ),
    )
    assert total == 0
    assert GoodsReceipt.objects.filter(supplier_order=supplier_order, kind="correction").count() == 1


def test_concurrent_pickups_respect_ordered_quantity_and_revision(local_cms):
    manager, client, _request = setup_manager("race-pickup-manager")
    _, _, _, product = new_product(manager, client, label="race-pickup")
    campaign = make_supplier_campaign(
        manager, client, title="Race Abholung",
        products=[{"product": product, "price": 500, "max_quantity": 20}],
    )
    row = CampaignProduct.objects.get(campaign=campaign, product=product)
    user, _, member_client = make_member("race-pickup-member")
    order = place_order(user, member_client, campaign, {str(row.pk): 3})
    mark_ready(manager, client, order)
    order.refresh_from_db()
    item = order.items.get()
    revision = order.revision

    def pickup(_index):
        try:
            services.record_pickup(
                request_for(manager, client), order.pk, revision,
                {str(item.pk): PARTIAL_PICKUP_QUANTITY}, submission_id=uuid4(),
            )
            return "won"
        except ValidationError:
            return "lost"

    results = sorted(_race(pickup))
    assert results == ["lost", "won"]
    assert OrderPickup.objects.filter(order=order).count() == 1
    order.refresh_from_db()
    assert order.status == "confirmed" and order.pickup_status == "ready"
    assert order.revision == revision + 1
    detail = selectors.decorate_order_items(order, order.items.all())
    assert detail["items"][0].picked_quantity == PARTIAL_PICKUP_QUANTITY
    assert detail["items"][0].open_quantity == 1


def test_concurrent_manual_notice_completion_has_one_winner_and_audit(local_cms):
    manager, client, _request = setup_manager("race-notice-manager")
    _, _, _, product = new_product(manager, client, label="race-notice")
    campaign = make_supplier_campaign(
        manager, client, title="Race Mitteilung",
        products=[{"product": product, "price": 500, "max_quantity": 20}],
    )
    row = CampaignProduct.objects.get(campaign=campaign, product=product)
    user, _, member_client = make_member("race-notice-member")
    order = place_order(user, member_client, campaign, {str(row.pk): 1})
    mark_ready(manager, client, order)
    notice = OrderNotice.objects.get(order=order)
    assert notice.mail_event is None

    def complete(_index):
        try:
            services.complete_manual_notice(
                request_for(manager, client), notice.pk, notice.revision, "Rennen dokumentiert",
            )
            return "won"
        except ValidationError:
            return "lost"

    results = sorted(_race(complete))
    assert results == ["lost", "won"]
    notice.refresh_from_db()
    assert notice.state == "done" and notice.revision == 1
    assert order.audit_events.filter(action="order_pickup_notice_handled").count() == 1
    assert OutboxMessage.objects.count() == 0

def _wait_for_lock_wait(pid, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with connection.cursor() as cursor:
            cursor.execute("SELECT wait_event_type FROM pg_stat_activity WHERE pid = %s", [pid])
            row = cursor.fetchone()
        if row and row[0] == "Lock":
            return
        time.sleep(0.02)
    raise AssertionError("Zweite Verbindung wartet nicht auf einen Datenbank-Lock.")


def _prepare_deadlock_race(local_cms):
    manager, client, _request = setup_manager("deadlock-manager")
    _, _, _, product = new_product(manager, client, label="deadlock")
    campaign = make_supplier_campaign(
        manager, client, title="Deadlock-Vermeidung",
        products=[{"product": product, "price": 500, "max_quantity": 20}],
    )
    row = CampaignProduct.objects.get(campaign=campaign, product=product)
    user, _member, member_client = make_member("deadlock-member")
    verify_email(user)
    order = place_order(user, member_client, campaign, {str(row.pk): 1})
    mark_ready(manager, client, order)
    order.refresh_from_db()
    notice = OrderNotice.objects.get(order=order)
    job = OutboxMessage.objects.get(pk=notice.mail_event)
    OutboxMessage.objects.filter(pk=job.pk).update(
        state="uncertain", error_code="send_unknown", encrypted_payload="",
        updated_at=timezone.now() - timedelta(days=31), lease_until=None, lease_token=None,
    )
    return manager, client, order, notice, job


def _deadlock_maintenance_worker(results):
    close_old_connections()
    try:
        outbox.maintain()
        results["maintenance"] = "ok"
    except Exception as error:
        results["maintenance"] = error
    finally:
        connections.close_all()


def _deadlock_pickup_worker(race, pid_ready):
    close_old_connections()
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_backend_pid()")
            race["pid"][0] = cursor.fetchone()[0]
        pid_ready.set()
        order = race["order"]
        current = order.__class__.objects.get(pk=order.pk)
        order_services.mark_collected(
            request_for(race["manager"], race["client"]), order.pk, current.revision,
            note="Vollabholung",
        )
        race["results"]["pickup"] = "ok"
    except Exception as error:
        race["results"]["pickup"] = error
    finally:
        connections.close_all()


def test_full_pickup_and_outbox_retention_use_same_lock_order_without_deadlock(local_cms):
    manager, client, order, notice, job = _prepare_deadlock_race(local_cms)
    a_locked = Event()
    release_a = Event()
    b_pid_ready = Event()
    race = {"manager": manager, "client": client, "order": order, "pid": [None], "results": {}}
    original_retain = fulfillment_notifications.retain_terminal_history

    def blocking_retain(job_ids):
        if job.pk in list(job_ids):
            a_locked.set()
            assert release_a.wait(10), "Retention wurde nicht freigegeben."
        return original_retain(job_ids)

    with patch.object(
        fulfillment_notifications, "retain_terminal_history", side_effect=blocking_retain,
    ), ThreadPoolExecutor(max_workers=2) as pool:
        maintenance_future = pool.submit(_deadlock_maintenance_worker, race["results"])
        assert a_locked.wait(10), "Retention hat den Outbox-Lock nicht erreicht."
        pickup_future = pool.submit(_deadlock_pickup_worker, race, b_pid_ready)
        assert b_pid_ready.wait(10), "Abholverbindung wurde nicht gestartet."
        _wait_for_lock_wait(race["pid"][0])
        release_a.set()
        maintenance_future.result(timeout=15)
        pickup_future.result(timeout=15)
    assert race["results"] == {"maintenance": "ok", "pickup": "ok"}, race["results"]
    order.refresh_from_db()
    notice.refresh_from_db()
    assert order.status == "fulfilled" and order.pickup_status == "collected"
    assert notice.state == "done" and notice.close_reason == "pickup_completed"
    assert OrderPickup.objects.filter(order=order).count() == 1
    assert not OutboxMessage.objects.filter(pk=job.pk).exists()
