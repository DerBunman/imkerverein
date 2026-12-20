"""PostgreSQL integration tests for goods receipts, corrections and pickup (#65)."""
import re
from http import HTTPStatus
from uuid import uuid4

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from accounts.models import DirectPermissionGrant
from accounts.permissions import PermissionCode
from fulfillment import selectors, services
from fulfillment.models import (
    GoodsReceipt,
    GoodsReceiptLine,
    OrderNotice,
    OrderPickup,
    OrderPickupLegacy,
    OrderPickupLine,
    SupplierOrder,
    SupplierOrderCorrection,
    SupplierOrderCorrectionLine,
    SupplierOrderLine,
    allow_document_child_inserts,
)
from notifications.models import OutboxMessage
from orders import services as order_services
from orders.models import CampaignProduct, Order, OrderItem
from payments.models import Allocation, Payment, ReceivableAdjustment

from .fulfillment_helpers import (
    close_campaign,
    correct_pickup,
    correct_receipt,
    correct_supplier_order,
    create_supplier_order,
    fixed_order_scenario,
    make_supplier_campaign,
    mark_ready,
    new_product,
    place_order,
    record_pickup,
    record_receipt,
    request_for,
    setup_manager,
)
from .helpers import account
from .orders_helpers import (
    MEMBERS_READ,
    ORDERS_MANAGE,
    make_member,
    make_member_for_existing_user,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]

ORDERED_FIVE = 5
ORDERED_TWO = 2
RECEIVED_SIX = 6
RECEIVED_FIVE = 5
RECEIVED_FOUR = 4
RECEIVED_THREE = 3
OVER_ONE = 1
OVER_THREE = 3
CORRECTION_MINUS_TWO = -2
CORRECTION_QUANTITY = 2
TWO_ITEMS = 2
REVISION_AFTER_PARTIAL = 2
REVISION_AFTER_FULL = 3
RECEIPT_COUNT_THREE = 3
RECEIPT_COUNT_FOUR = 4
RECEIPT_COUNT_FIVE = 5
AUDIT_COUNT_FOUR = 4
LINE_QUANTITY_FOUR = 4
LINE_QUANTITY_TWO = 2
PICKED_FIVE = 5
OVER_TOTAL_ONE = 1
CORRECTION_COUNT_TWO = 2


def ids(content):
    return re.findall(r'\bid="([^"]+)"', content)


def _receipt_scenario(local_cms, name):
    manager, client, request = setup_manager(f"{name}-manager")
    _, _, _, product_one = new_product(manager, client, label=f"{name}-futter")
    _, _, _, product_two = new_product(manager, client, label=f"{name}-glas")
    campaign = make_supplier_campaign(
        manager, client, title=f"Abwicklung {name}",
        products=[
            {"product": product_one, "price": 500, "max_quantity": 50},
            {"product": product_two, "price": 700, "max_quantity": 50},
        ],
    )
    row_one = CampaignProduct.objects.get(campaign=campaign, product=product_one)
    row_two = CampaignProduct.objects.get(campaign=campaign, product=product_two)
    user_a, member_a, client_a = make_member(f"{name}-a")
    user_b, member_b, client_b = make_member(f"{name}-b")
    order_a = place_order(
        user_a, client_a, campaign, {str(row_one.pk): LINE_QUANTITY_FOUR, str(row_two.pk): LINE_QUANTITY_TWO},
    )
    place_order(user_b, client_b, campaign, {str(row_one.pk): 1})
    close_campaign(manager, client, campaign)
    supplier_one = create_supplier_order(manager, client, campaign, f"Lieferant {name}-futter")
    supplier_two = create_supplier_order(manager, client, campaign, f"Lieferant {name}-glas")
    return {
        "manager": manager, "client": client, "request": request,
        "campaign": campaign, "row_one": row_one, "row_two": row_two,
        "user_a": user_a, "member_a": member_a, "client_a": client_a,
        "order_a": order_a, "supplier_one": supplier_one, "supplier_two": supplier_two,
        "line_one": supplier_one.lines.get(), "line_two": supplier_two.lines.get(),
    }


def _seed_receipts(manager, client, supplier_one, line_one):
    first_submission = uuid4()
    first = record_receipt(
        manager, client, supplier_one, {str(line_one.pk): LINE_QUANTITY_TWO}, note="Teil 1",
        submission_id=first_submission,
    )
    replay = record_receipt(
        manager, client, supplier_one, {str(line_one.pk): LINE_QUANTITY_TWO}, note="Teil 1",
        submission_id=first_submission,
    )
    assert replay.pk == first.pk and GoodsReceipt.objects.count() == 1
    with pytest.raises(ValidationError, match="anderen Angaben"):
        record_receipt(
            manager, client, supplier_one, {str(line_one.pk): RECEIVED_THREE}, note="Teil 1",
            submission_id=first_submission,
        )
    missing = record_receipt(
        manager, client, supplier_one, {str(line_one.pk): 0}, note="Fehllieferung",
    )
    over = record_receipt(manager, client, supplier_one, {str(line_one.pk): RECEIVED_FOUR})
    return first, missing, over


def test_goods_receipts_partial_missing_overdelivery_aggregation(local_cms):
    ctx = _receipt_scenario(local_cms, "receipt")
    manager, client = ctx["manager"], ctx["client"]
    supplier_one, supplier_two = ctx["supplier_one"], ctx["supplier_two"]
    line_one, line_two = ctx["line_one"], ctx["line_two"]
    assert line_one.ordered_quantity == ORDERED_FIVE
    assert line_two.ordered_quantity == ORDERED_TWO
    first, missing, _over = _seed_receipts(manager, client, supplier_one, line_one)
    assert first.kind == "receipt" and first.note == "Teil 1"
    assert first.lines.get().quantity_delta == LINE_QUANTITY_TWO
    assert missing.lines.get().quantity_delta == 0
    second_supplier_receipt = record_receipt(
        manager, client, supplier_two, {str(line_two.pk): RECEIVED_FIVE}, note="Überlieferung",
    )
    assert second_supplier_receipt.lines.get().quantity_delta == RECEIVED_FIVE
    detail = selectors.supplier_order_detail(
        request_for(manager, client, method="get"), supplier_one.pk,
    )
    one_line = detail["lines"][0]
    assert one_line.ordered_quantity == ORDERED_FIVE
    assert one_line.received_quantity == RECEIVED_SIX
    assert one_line.effective_ordered == ORDERED_FIVE
    assert one_line.open_quantity == 0 and one_line.over_quantity == OVER_ONE
    assert one_line.deviation["key"] == "over" and one_line.deviation["label"] == "Überlieferung"
    assert detail["totals"]["received_quantity"] == RECEIVED_SIX
    assert detail["totals"]["over_quantity"] == OVER_ONE
    detail_two = selectors.supplier_order_detail(
        request_for(manager, client, method="get"), supplier_two.pk,
    )
    assert detail_two["lines"][0].over_quantity == OVER_THREE
    assert detail_two["lines"][0].deviation["key"] == "over"
    assert detail_two["totals"]["over_quantity"] == OVER_THREE
    assert detail["receipts"].count() == RECEIPT_COUNT_THREE
    assert detail_two["receipts"].count() == 1
    assert len(detail["audit_queryset"]) == AUDIT_COUNT_FOUR


def _assert_receipt_correction(manager, client, supplier_one, line_one, receipts):
    first, missing = receipts
    correction_submission = uuid4()
    correction = correct_receipt(
        manager, client, supplier_one, {str(line_one.pk): CORRECTION_MINUS_TWO},
        reason="Falsch erfasst", submission_id=correction_submission,
    )
    assert correction.kind == "correction" and correction.reason == "Falsch erfasst"
    assert correction.lines.get().quantity_delta == CORRECTION_MINUS_TWO
    replay_correction = correct_receipt(
        manager, client, supplier_one, {str(line_one.pk): CORRECTION_MINUS_TWO},
        reason="Falsch erfasst", submission_id=correction_submission,
    )
    assert replay_correction.pk == correction.pk
    with pytest.raises(ValidationError, match="anderen Angaben"):
        correct_receipt(
            manager, client, supplier_one, {str(line_one.pk): -1},
            reason="Falsch erfasst", submission_id=correction_submission,
        )
    with pytest.raises(ValidationError, match="negativ"):
        correct_receipt(manager, client, supplier_one, {str(line_one.pk): -10}, reason="Zu viel")
    with pytest.raises(ValidationError, match="Grund"):
        correct_receipt(manager, client, supplier_one, {str(line_one.pk): -1}, reason="  ")
    first.refresh_from_db()
    assert first.lines.get().quantity_delta == LINE_QUANTITY_TWO
    assert missing.lines.get().quantity_delta == 0
    return correction


def _assert_receipts_immutable(first, line):
    with pytest.raises(ValueError, match="unveränderlich"):
        GoodsReceipt.objects.filter(pk=first.pk).update(note="geändert")
    with pytest.raises(ValueError, match="unveränderlich"):
        GoodsReceipt.objects.filter(pk=first.pk).delete()
    with pytest.raises(ValueError, match="unveränderlich"):
        first.delete()
    first.note = "geändert"
    with pytest.raises(ValueError, match="unveränderlich"):
        first.save()
    with pytest.raises(ValueError, match="unveränderlich"):
        GoodsReceiptLine.objects.filter(pk=line.pk).update(quantity_delta=99)
    with pytest.raises(ValueError, match="unveränderlich"):
        line.delete()


def test_goods_receipt_corrections_immutability_and_http(local_cms):
    ctx = _receipt_scenario(local_cms, "receipt-correction")
    manager, client = ctx["manager"], ctx["client"]
    supplier_one, line_one = ctx["supplier_one"], ctx["line_one"]
    first, missing, _over = _seed_receipts(manager, client, supplier_one, line_one)
    correction = _assert_receipt_correction(
        manager, client, supplier_one, line_one, (first, missing),
    )
    detail = selectors.supplier_order_detail(
        request_for(manager, client, method="get"), supplier_one.pk,
    )
    corrected = detail["lines"][0]
    assert corrected.received_quantity == RECEIVED_FOUR and corrected.open_quantity == 1
    assert corrected.deviation["key"] == "partial"
    assert detail["receipts"].filter(kind="correction").count() == 1
    assert any(o.action == "goods_receipt_corrected" for o in detail["audit_queryset"])
    _assert_receipts_immutable(first, first.lines.get())
    supplier_correction = correct_supplier_order(
        manager, client, supplier_one, {str(line_one.pk): 1}, reason="Nachbestellung",
    )
    assert supplier_correction.lines.get().quantity_delta == 1
    assert SupplierOrderCorrection.objects.filter(supplier_order=supplier_one).count() == 1
    line_one.refresh_from_db()
    assert line_one.ordered_quantity == ORDERED_FIVE
    detail = selectors.supplier_order_detail(
        request_for(manager, client, method="get"), supplier_one.pk,
    )
    assert detail["lines"][0].effective_ordered == RECEIVED_SIX
    assert detail["lines"][0].received_quantity == RECEIVED_FOUR
    assert detail["lines"][0].open_quantity == ORDERED_TWO
    with pytest.raises(ValidationError, match="negativ"):
        correct_supplier_order(
            manager, client, supplier_one, {str(line_one.pk): -100}, reason="Zu viel",
        )
    with pytest.raises(ValidationError, match="Grund"):
        correct_supplier_order(
            manager, client, supplier_one, {str(line_one.pk): 1}, reason=" ",
        )
    with pytest.raises(ValueError, match="unveränderlich"):
        SupplierOrderCorrection.objects.filter(pk=supplier_correction.pk).delete()
    detail_url = reverse("fulfillment_admin:supplier_order_detail", kwargs={
        "supplier_order_id": supplier_one.pk,
    })
    page = client.get(detail_url)
    assert page.status_code == HTTPStatus.OK
    html = page.content.decode()
    assert len(ids(html)) == len(set(ids(html)))
    assert "Wareneingang" in html and "Falsch erfasst" in html
    strict = Client(enforce_csrf_checks=True)
    strict.force_login(manager)
    assert strict.post(detail_url, {"action": "record_receipt"}).status_code == HTTPStatus.FORBIDDEN
    assert GoodsReceipt.objects.filter(supplier_order=supplier_one).count() == RECEIPT_COUNT_FOUR
    submitted = client.post(detail_url, {
        "action": "record_receipt",
        "submission_id": str(uuid4()),
        f"qty_{line_one.pk.hex}": "1",
        "note": "Über HTTP",
        "confirm": "on",
    })
    assert submitted.status_code == HTTPStatus.FOUND
    assert GoodsReceipt.objects.filter(supplier_order=supplier_one).count() == RECEIPT_COUNT_FIVE
    assert correction.pk


def _ready_pickup_scenario(local_cms, name="pickup"):
    ctx = _receipt_scenario(local_cms, name)
    manager, client = ctx["manager"], ctx["client"]
    order = Order.objects.get(pk=ctx["order_a"].pk)
    items = list(order.items.order_by("pk"))
    mark_ready(manager, client, order)
    order.refresh_from_db()
    return ctx, order, items


def _assert_ready_notification_and_no_ledger(order):
    assert OrderNotice.objects.filter(order=order, kind="pickup_ready").count() == 1
    notice = OrderNotice.objects.get(order=order)
    assert notice.mail_event is None
    assert OutboxMessage.objects.count() == 0
    assert order.payment_receivable.adjustments.count() == 0
    assert Payment.objects.count() == 0 and Allocation.objects.count() == 0
    assert ReceivableAdjustment.objects.count() == 0


def test_pickup_http_partial_stays_open_and_portal_shows_quantities(local_cms):
    ctx, order, items = _ready_pickup_scenario(local_cms)
    manager, client = ctx["manager"], ctx["client"]
    assert len(items) == TWO_ITEMS
    item_one, _item_two = items
    assert order.status == "confirmed" and order.pickup_status == "ready"
    _assert_ready_notification_and_no_ledger(order)
    admin_url = reverse("orders_admin:order_detail", kwargs={"order_id": order.pk})
    member_url = reverse("orders:order_detail", kwargs={"order_id": order.pk})
    admin_page = client.get(admin_url)
    assert admin_page.status_code == HTTPStatus.OK
    admin_html = admin_page.content.decode()
    assert len(ids(admin_html)) == len(set(ids(admin_html)))
    assert "Teilweise abgeholt" not in admin_html
    assert "Teilabholung dokumentiert" not in admin_html
    assert "Zahlungsstatus wird nur angezeigt" in admin_html
    strict = Client(enforce_csrf_checks=True)
    strict.force_login(manager)
    first_submission = uuid4()
    partial_payload = {
        "action": "pickup", "expected": order.revision, "submission_id": str(first_submission),
        f"qty_{item_one.pk}": "2", "note": "Erste Übergabe", "confirm": "on",
    }
    assert strict.post(admin_url, partial_payload).status_code == HTTPStatus.FORBIDDEN
    assert OrderPickup.objects.count() == 0
    client.get(admin_url)
    assert OrderPickup.objects.count() == 0
    partial = client.post(admin_url, partial_payload)
    assert partial.status_code == HTTPStatus.FOUND
    order.refresh_from_db()
    assert order.status == "confirmed" and order.pickup_status == "ready"
    assert order.revision == REVISION_AFTER_PARTIAL
    assert order.fulfilled_at is None and order.fulfilled_by_id is None
    pickup = OrderPickup.objects.get()
    assert pickup.kind == "handover" and pickup.note == "Erste Übergabe"
    assert pickup.lines.get().quantity_delta == LINE_QUANTITY_TWO
    assert order.audit_events.filter(action="order_partial_pickup").count() == 1
    member_page = ctx["client_a"].get(member_url)
    assert member_page.status_code == HTTPStatus.OK
    member_html = member_page.content.decode()
    assert "Teilweise abgeholt" in member_html
    assert len(ids(member_html)) == len(set(ids(member_html)))
    _, _, foreign_client = make_member("pickup-foreign")
    assert foreign_client.get(member_url).status_code == HTTPStatus.FORBIDDEN
    assert order.order_number.encode() not in foreign_client.get(
        reverse("orders:my_orders"),
    ).content


def test_pickup_full_completion_idempotent_replay_and_legacy_path(local_cms):
    ctx, order, items = _ready_pickup_scenario(local_cms, "pickup-full")
    manager, client = ctx["manager"], ctx["client"]
    item_one, item_two = items
    first_submission = uuid4()
    partial = record_pickup(
        manager, client, order, {str(item_one.pk): LINE_QUANTITY_TWO},
        note="Erste Übergabe", submission_id=first_submission,
    )
    order.refresh_from_db()
    assert order.revision == REVISION_AFTER_PARTIAL
    assert OrderPickup.objects.count() == 1
    with pytest.raises(ValidationError, match="überschreitet"):
        services.record_pickup(
            request_for(manager, client), order.pk, order.revision,
            {str(item_one.pk): RECEIVED_THREE}, submission_id=uuid4(),
        )
    assert order.revision == REVISION_AFTER_PARTIAL and OrderPickup.objects.count() == 1
    record_pickup(
        manager, client, order,
        {str(item_one.pk): LINE_QUANTITY_TWO, str(item_two.pk): LINE_QUANTITY_TWO},
        submission_id=uuid4(),
    )
    order.refresh_from_db()
    assert order.status == "fulfilled" and order.pickup_status == "collected"
    assert order.fulfilled_by_id == manager.pk and order.fulfilled_at is not None
    assert order.revision == REVISION_AFTER_FULL
    assert OrderPickup.objects.count() == TWO_ITEMS
    assert order.audit_events.filter(action="order_collected").count() == 1
    assert OrderItem.objects.filter(order=order).count() == TWO_ITEMS
    assert list(OrderItem.objects.filter(order=order).values_list("quantity", flat=True)) == [
        LINE_QUANTITY_FOUR, LINE_QUANTITY_TWO,
    ]
    replay = record_pickup(
        manager, client, order, {str(item_one.pk): LINE_QUANTITY_TWO},
        note="Erste Übergabe", submission_id=first_submission, expected=order.revision,
    )
    assert replay.pk == partial.pk and OrderPickup.objects.count() == TWO_ITEMS
    with pytest.raises(ValidationError, match="anderen Angaben"):
        services.record_pickup(
            request_for(manager, client), order.pk, order.revision,
            {str(item_one.pk): 1}, submission_id=first_submission,
        )
    member_html = ctx["client_a"].get(
        reverse("orders:order_detail", kwargs={"order_id": order.pk}),
    ).content.decode()
    assert "Vollständig abgeholt" in member_html
    assert "Abgeholt 6 von 6" in member_html
    other = fixed_order_scenario(manager, client, title="Altpfad Abholung", label="altpfad")
    other_order = other["order"]
    mark_ready(manager, client, other_order)
    other_order.refresh_from_db()
    collected = order_services.mark_collected(
        request_for(manager, client), other_order.pk, other_order.revision,
        note="Alte Abholung",
    )
    assert collected.status == "fulfilled" and collected.pickup_status == "collected"
    legacy_pickup = OrderPickup.objects.get(order=collected)
    assert legacy_pickup.kind == "handover"
    assert legacy_pickup.lines.get().quantity_delta == 1
    assert OrderNotice.objects.filter(order=collected).count() == 1


def test_pickup_correction_reopens_and_explicit_overpickup(local_cms):
    ctx, order, items = _ready_pickup_scenario(local_cms, "pickup-correct")
    manager, client = ctx["manager"], ctx["client"]
    item_one, item_two = items
    record_pickup(
        manager, client, order,
        {str(item_one.pk): LINE_QUANTITY_FOUR, str(item_two.pk): LINE_QUANTITY_TWO},
        submission_id=uuid4(),
    )
    order.refresh_from_db()
    assert order.status == "fulfilled" and order.pickup_status == "collected"
    member_url = reverse("orders:order_detail", kwargs={"order_id": order.pk})
    correction_submission = uuid4()
    correction = correct_pickup(
        manager, client, order, {str(item_one.pk): -1}, reason="Falsch gezählt",
        submission_id=correction_submission,
    )
    assert correction.kind == "correction" and correction.reason == "Falsch gezählt"
    order.refresh_from_db()
    assert order.status == "confirmed" and order.pickup_status == "ready"
    assert order.fulfilled_by_id is None and order.fulfilled_at is None
    correction_audit = order.audit_events.get(action="order_pickup_corrected")
    assert correction_audit.details["reopened"] is True
    assert "Teilweise abgeholt" in ctx["client_a"].get(member_url).content.decode()
    replay_correction = correct_pickup(
        manager, client, order, {str(item_one.pk): -1}, reason="Falsch gezählt",
        submission_id=correction_submission,
    )
    assert replay_correction.pk == correction.pk
    with pytest.raises(ValidationError, match="Grund"):
        correct_pickup(
            manager, client, order, {str(item_one.pk): 1}, reason=" ", submission_id=uuid4(),
        )
    with pytest.raises(ValidationError, match="negativ"):
        correct_pickup(
            manager, client, order, {str(item_one.pk): -10}, reason="Zu viel",
            submission_id=uuid4(),
        )
    over = correct_pickup(
        manager, client, order, {str(item_one.pk): CORRECTION_QUANTITY},
        reason="Zusätzliche Kiste", submission_id=uuid4(),
    )
    assert over.lines.get().quantity_delta == CORRECTION_QUANTITY
    order.refresh_from_db()
    assert order.status == "fulfilled" and order.pickup_status == "collected"
    assert order.audit_events.filter(action="order_pickup_corrected").count() == CORRECTION_COUNT_TWO
    detail = selectors.decorate_order_items(order, order.items.order_by("pk"))
    picked = {item.pk: item.picked_quantity for item in detail["items"]}
    assert picked[item_one.pk] == PICKED_FIVE and picked[item_two.pk] == LINE_QUANTITY_TWO
    assert detail["total_over"] == OVER_TOTAL_ONE
    assert "Überabholung 1" in ctx["client_a"].get(member_url).content.decode()
    order.refresh_from_db()
    with pytest.raises(ValidationError, match="inzwischen geändert"):
        services.correct_pickup(
            request_for(manager, client), order.pk, order.revision - 1,
            {str(item_one.pk): -1}, reason="Alt", submission_id=uuid4(),
        )


def test_pickup_csrf_and_immutable_records(local_cms):
    ctx, order, items = _ready_pickup_scenario(local_cms, "pickup-immutable")
    manager, client = ctx["manager"], ctx["client"]
    item_one, _item_two = items
    admin_url = reverse("orders_admin:order_detail", kwargs={"order_id": order.pk})
    pickup = record_pickup(
        manager, client, order, {str(item_one.pk): 1}, submission_id=uuid4(),
    )
    order.refresh_from_db()
    strict = Client(enforce_csrf_checks=True)
    strict.force_login(manager)
    assert strict.post(admin_url, {
        "action": "pickup_correct", "expected": order.revision,
        "submission_id": str(uuid4()), f"qty_{item_one.pk}": "-1",
        "reason": "CSRF Test", "confirm": "on",
    }).status_code == HTTPStatus.FORBIDDEN
    with pytest.raises(ValueError, match="unveränderlich"):
        OrderPickup.objects.filter(pk=pickup.pk).update(note="anders")
    with pytest.raises(ValueError, match="unveränderlich"):
        OrderPickup.objects.filter(pk=pickup.pk).delete()
    with pytest.raises(ValueError, match="unveränderlich"):
        pickup.delete()
    pickup_line = pickup.lines.get()
    with pytest.raises(ValueError, match="unveränderlich"):
        OrderPickupLine.objects.filter(pk=pickup_line.pk).update(quantity_delta=99)
    with pytest.raises(ValueError, match="unveränderlich"):
        pickup_line.delete()


def _pickup_scope_setup(local_cms, name):
    manager, client, _request = setup_manager(f"{name}-manager")
    _, _, _, product = new_product(manager, client, label=f"{name}-futter")
    campaign = make_supplier_campaign(
        manager, client, title=f"Scope {name}",
        products=[{"product": product, "price": 500, "max_quantity": 20}],
    )
    row = CampaignProduct.objects.get(campaign=campaign, product=product)
    user, member, member_client = make_member(f"{name}-member")
    order = place_order(user, member_client, campaign, {str(row.pk): ORDERED_TWO})
    close_campaign(manager, client, campaign)
    mark_ready(manager, client, order)
    order.refresh_from_db()
    return manager, client, campaign, member, order


def test_pickup_permission_boundary_campaign_vs_member_scope(local_cms):
    _manager, _client, campaign, member, order = _pickup_scope_setup(local_cms, "pickup-scope")
    item = order.items.get()
    admin_url = reverse("orders_admin:order_detail", kwargs={"order_id": order.pk})
    campaign_only, campaign_client = account(
        "pickup-scope-campaign-only", ORDERS_MANAGE, scope=("orders", str(campaign.pk)),
    )
    assert campaign_client.get(admin_url).status_code == HTTPStatus.FORBIDDEN
    assert campaign_client.post(admin_url, {"action": "pickup"}).status_code == HTTPStatus.FORBIDDEN
    with pytest.raises(PermissionDenied):
        services.record_pickup(
            request_for(campaign_only, campaign_client), order.pk, order.revision,
            {str(item.pk): 1}, submission_id=uuid4(),
        )
    assert campaign_client.get(reverse("fulfillment_admin:notice_list")).status_code == HTTPStatus.FORBIDDEN
    assert campaign_client.get(reverse("fulfillment_admin:index")).status_code == HTTPStatus.OK
    member_only, member_only_client = account(
        "pickup-scope-member-only", MEMBERS_READ, scope=("members", str(member.pk)),
    )
    with pytest.raises(PermissionDenied):
        services.record_pickup(
            request_for(member_only, member_only_client), order.pk, order.revision,
            {str(item.pk): 1}, submission_id=uuid4(),
        )
    assert member_only_client.get(admin_url).status_code == HTTPStatus.FORBIDDEN
    assert member_only_client.get(reverse("fulfillment_admin:notice_list")).status_code == HTTPStatus.FORBIDDEN
    _, finance_client = account("pickup-scope-finance", PermissionCode.PAYMENTS_MANAGE)
    assert finance_client.get(admin_url).status_code == HTTPStatus.FORBIDDEN
    assert finance_client.post(admin_url, {"action": "pickup"}).status_code == HTTPStatus.FORBIDDEN
    assert finance_client.get(reverse("fulfillment_admin:notice_list")).status_code == HTTPStatus.FORBIDDEN
    finance_user, finance_service_client = account(
        "pickup-scope-finance-service", PermissionCode.PAYMENTS_MANAGE,
    )
    with pytest.raises(PermissionDenied):
        services.record_pickup(
            request_for(finance_user, finance_service_client), order.pk, order.revision,
            {str(item.pk): 1}, submission_id=uuid4(),
        )


def test_pickup_allowed_unpaid_ledger_unchanged_and_fresh_revocation(local_cms):
    manager, client, campaign, member, order = _pickup_scope_setup(local_cms, "pickup-allowed")
    item = order.items.get()
    scoped, scoped_client = account(
        "pickup-scope-allowed", ORDERS_MANAGE, scope=("orders", str(campaign.pk)),
    )
    grant = DirectPermissionGrant.objects.create(
        user=scoped, permission=MEMBERS_READ, scope_resource="members", scope_id=str(member.pk),
    )
    partial = services.record_pickup(
        request_for(scoped, scoped_client), order.pk, order.revision, {str(item.pk): 1},
        submission_id=uuid4(),
    )
    assert partial.order_id == order.pk
    order.refresh_from_db()
    assert order.status == "confirmed" and order.pickup_status == "ready"
    assert order.payment_receivable.adjustments.count() == 0
    assert Allocation.objects.count() == 0 and Payment.objects.count() == 0
    assert ReceivableAdjustment.objects.count() == 0
    other = fixed_order_scenario(manager, client, title="Scope Fremd", label="scopefremd")
    other_order = other["order"]
    mark_ready(manager, client, other_order)
    other_order.refresh_from_db()
    assert scoped_client.get(reverse("orders_admin:order_detail", kwargs={
        "order_id": other_order.pk,
    })).status_code == HTTPStatus.FORBIDDEN
    with pytest.raises(PermissionDenied):
        services.record_pickup(
            request_for(scoped, scoped_client), other_order.pk, other_order.revision,
            {str(other_order.items.get().pk): 1}, submission_id=uuid4(),
        )
    admin_url = reverse("orders_admin:order_detail", kwargs={"order_id": order.pk})
    member_grant = DirectPermissionGrant.objects.get(user=scoped, permission=MEMBERS_READ)
    member_grant.revoked_at = timezone.now()
    member_grant.save(update_fields=["revoked_at"])
    assert scoped_client.get(admin_url).status_code == HTTPStatus.FORBIDDEN
    with pytest.raises(PermissionDenied):
        services.record_pickup(
            request_for(scoped, scoped_client), order.pk, order.revision,
            {str(item.pk): 1}, submission_id=uuid4(),
        )
    member_grant.revoked_at = None
    member_grant.save(update_fields=["revoked_at"])
    assert scoped_client.get(admin_url).status_code == HTTPStatus.OK
    assert Client().get(admin_url).status_code == HTTPStatus.FORBIDDEN
    assert Client().get(reverse("fulfillment_admin:index")).status_code == HTTPStatus.FORBIDDEN
    manager.mfa_device.delete()
    assert client.get(reverse("fulfillment_admin:index")).status_code == HTTPStatus.FORBIDDEN
    assert grant.pk

def test_positive_goods_receipt_correction_is_visible_and_idempotent(local_cms):
    ctx = _receipt_scenario(local_cms, "receipt-positive")
    manager, client = ctx["manager"], ctx["client"]
    supplier_one, line_one = ctx["supplier_one"], ctx["line_one"]
    record_receipt(
        manager, client, supplier_one, {str(line_one.pk): LINE_QUANTITY_TWO}, note="Start",
        submission_id=uuid4(),
    )
    submission = uuid4()
    correction = correct_receipt(
        manager, client, supplier_one, {str(line_one.pk): 1}, reason="Nachlieferung ergänzt",
        submission_id=submission,
    )
    assert correction.kind == "correction"
    assert correction.lines.get().kind == "correction"
    assert correction.lines.get().quantity_delta == 1
    replay = correct_receipt(
        manager, client, supplier_one, {str(line_one.pk): 1}, reason="Nachlieferung ergänzt",
        submission_id=submission,
    )
    assert replay.pk == correction.pk
    detail = selectors.supplier_order_detail(
        request_for(manager, client, method="get"), supplier_one.pk,
    )
    line = detail["lines"][0]
    assert line.received_quantity == RECEIVED_THREE
    assert line.open_quantity == ORDERED_TWO
    assert line.deviation["key"] == "partial"
    audit = detail["audit_queryset"].filter(action="goods_receipt_corrected").first()
    assert audit.details["lines"][0]["quantity_delta"] == 1
    assert audit.details["lines"][0]["received_after"] == RECEIVED_THREE


def test_pickup_services_require_explicit_submission_id(local_cms):
    ctx, order, items = _ready_pickup_scenario(local_cms, "pickup-submission")
    manager, client = ctx["manager"], ctx["client"]
    item = items[0]
    request = request_for(manager, client)
    for missing in (None, ""):
        with pytest.raises(ValidationError, match="Vorgangskennung"):
            services.record_pickup(
                request, order.pk, order.revision, {str(item.pk): 1}, submission_id=missing,
            )
    with pytest.raises(ValidationError, match="Vorgangskennung"):
        services.record_pickup(request, order.pk, order.revision, {str(item.pk): 1})
    assert OrderPickup.objects.filter(order=order).count() == 0
    admin_url = reverse("orders_admin:order_detail", kwargs={"order_id": order.pk})
    missing_http = client.post(admin_url, {
        "action": "pickup", "expected": order.revision, f"qty_{item.pk}": "1", "confirm": "on",
    })
    assert missing_http.status_code == HTTPStatus.BAD_REQUEST
    assert OrderPickup.objects.filter(order=order).count() == 0
    partial = record_pickup(
        manager, client, order, {str(item.pk): 1}, submission_id=uuid4(),
    )
    order.refresh_from_db()
    with pytest.raises(ValidationError, match="Vorgangskennung"):
        services.correct_pickup(
            request, order.pk, order.revision, {str(item.pk): -1}, reason="Ohne Kennung",
        )
    missing_correct_http = client.post(admin_url, {
        "action": "pickup_correct", "expected": order.revision,
        f"qty_{item.pk}": "-1", "reason": "Ohne Kennung", "confirm": "on",
    })
    assert missing_correct_http.status_code == HTTPStatus.BAD_REQUEST
    assert OrderPickup.objects.filter(order=order).count() == 1
    assert partial.kind == "handover"


def test_legacy_mark_collected_after_partial_pickup_records_remaining_and_closes_notice(local_cms):
    ctx, order, items = _ready_pickup_scenario(local_cms, "pickup-legacy-partial")
    manager, client = ctx["manager"], ctx["client"]
    item_one, item_two = items
    notice = OrderNotice.objects.get(order=order)
    assert notice.mail_event is None and notice.state == "pending"
    record_pickup(
        manager, client, order, {str(item_one.pk): LINE_QUANTITY_TWO},
        note="Erste Teilübergabe", submission_id=uuid4(),
    )
    order.refresh_from_db()
    assert order.status == "confirmed" and order.pickup_status == "ready"
    collected = order_services.mark_collected(
        request_for(manager, client), order.pk, order.revision, note="Restliche Übergabe",
    )
    assert collected.status == "fulfilled" and collected.pickup_status == "collected"
    assert OrderPickup.objects.filter(order=order).count() == TWO_ITEMS
    legacy = OrderPickup.objects.get(order=order, note="Restliche Übergabe")
    remaining = {line.order_item_id: line.quantity_delta for line in legacy.lines.all()}
    assert remaining == {
        item_one.pk: item_one.quantity - LINE_QUANTITY_TWO,
        item_two.pk: item_two.quantity,
    }
    detail = selectors.decorate_order_items(order, order.items.order_by("pk"))
    assert detail["total_picked"] == detail["total_ordered"]
    assert detail["total_open"] == 0
    notice.refresh_from_db()
    assert notice.state == "done" and notice.note == "Abholung abgeschlossen"
    assert notice.completed_by_id == manager.pk
    assert order.audit_events.filter(action="order_pickup_notice_closed").exists()
    assert not selectors.manual_order_notices().filter(order=order).exists()
    page = client.get(reverse("orders_admin:order_detail", kwargs={"order_id": order.pk}))
    assert page.status_code == HTTPStatus.OK
    html = page.content.decode()
    assert "Abholbelege (2)" in html and "Restliche Übergabe" in html
    assert "Abholung erfolgt – Mitteilung beendet" in html
    assert "Zur Abholmitteilung" not in html
    collected_audit = order.audit_events.get(action="order_collected")
    assert collected_audit.details["items"]
    assert collected_audit.details["open_total"] == 0
    assert any(
        row["picked_after"] == row["ordered_quantity"]
        for row in collected_audit.details["items"]
    )
    assert "abgeholt 4/4" in html


def test_cancel_after_partial_pickup_is_blocked_and_keeps_receivable_and_history(local_cms):
    ctx, order, items = _ready_pickup_scenario(local_cms, "cancel-history")
    manager, client = ctx["manager"], ctx["client"]
    item_one, _item_two = items
    notice = OrderNotice.objects.get(order=order)
    record_pickup(
        manager, client, order, {str(item_one.pk): LINE_QUANTITY_TWO},
        note="Erste Übergabe vor Storno", submission_id=uuid4(),
    )
    order.refresh_from_db()
    revision = order.revision
    receivable = order.payment_receivable
    original_amount = receivable.amount_cents
    admin_url = reverse("orders_admin:order_detail", kwargs={"order_id": order.pk})
    admin_page = client.get(admin_url)
    assert admin_page.status_code == HTTPStatus.OK
    admin_html = admin_page.content.decode()
    assert "Storno nicht verfügbar" in admin_html
    assert "Storno gesperrt" in admin_html
    assert b'name="action" value="cancel"' not in admin_page.content
    assert "Abholbelege (1)" in admin_html and "Erste Übergabe vor Storno" in admin_html
    with pytest.raises(ValidationError, match="Storno gesperrt"):
        order_services.cancel_offline_order(
            request_for(manager, client), order.pk, order.revision, "Nicht abgeholt",
        )
    http_cancel = client.post(admin_url, {
        "action": "cancel", "expected": order.revision, "reason": "Nicht abgeholt",
        "confirm": "on",
    })
    assert http_cancel.status_code == HTTPStatus.BAD_REQUEST
    assert "Storno gesperrt" in http_cancel.content.decode()
    order.refresh_from_db()
    receivable.refresh_from_db()
    notice.refresh_from_db()
    assert order.status == "confirmed" and order.pickup_status == "ready"
    assert order.revision == revision
    assert order.cancelled_at is None and order.cancelled_by_id is None
    assert receivable.amount_cents == original_amount
    assert receivable.adjustments.count() == 0
    assert notice.state == "pending"
    assert selectors.manual_order_notices().filter(order=order).exists()
    assert OrderPickup.objects.filter(order=order).count() == 1
    corrected = correct_pickup(
        manager, client, order, {str(item_one.pk): -1}, reason="Zählfehler",
        submission_id=uuid4(),
    )
    assert corrected.kind == "correction"
    order.refresh_from_db()
    assert order.status == "confirmed" and order.pickup_status == "ready"
    detail = selectors.decorate_order_items(order, order.items.order_by("pk"))
    assert detail["items"][0].picked_quantity == 1
    assert detail["total_open"] == order.items.first().quantity - 1 + order.items.last().quantity
    assert receivable.adjustments.count() == 0


def test_order_detail_actor_labels_authorized_and_scoped_foreign_hidden(local_cms):
    ctx, order, items = _ready_pickup_scenario(local_cms, "actor-labels")
    manager, client = ctx["manager"], ctx["client"]
    visible_manager_member = make_member_for_existing_user(
        manager, "sichtbarer-verwaltungsname",
    )
    record_pickup(
        manager, client, order, {str(items[0].pk): 1}, submission_id=uuid4(),
    )
    order.refresh_from_db()
    admin_url = reverse("orders_admin:order_detail", kwargs={"order_id": order.pk})
    page = client.get(admin_url)
    assert page.status_code == HTTPStatus.OK
    html = page.content.decode()
    assert visible_manager_member.display_name in html
    assert f"Konto #{manager.pk}" not in html
    scoped, scoped_client = account(
        "actor-labels-scoped", ORDERS_MANAGE, scope=("orders", str(ctx["campaign"].pk)),
    )
    DirectPermissionGrant.objects.create(
        user=scoped, permission=MEMBERS_READ, scope_resource="members",
        scope_id=str(ctx["order_a"].member_id),
    )
    scoped_page = scoped_client.get(admin_url)
    assert scoped_page.status_code == HTTPStatus.OK
    scoped_html = scoped_page.content.decode()
    assert f"Konto #{manager.pk}" in scoped_html
    assert visible_manager_member.display_name not in scoped_html


def test_fulfillment_db_constraints_reject_zero_correction_and_missing_version_reason(local_cms):
    ctx = _receipt_scenario(local_cms, "db-constraints")
    manager = ctx["manager"]
    supplier_one, line_one = ctx["supplier_one"], ctx["line_one"]
    zero_receipt = GoodsReceipt.objects.create(
        supplier_order=supplier_one, kind="correction", reason="Nullkorrektur",
        note="", submission_id=uuid4(), submission_digest=b"z" * 32, actor=manager,
    )
    with allow_document_child_inserts(), pytest.raises(IntegrityError), transaction.atomic():
        GoodsReceiptLine.objects.create(
            receipt=zero_receipt, kind="correction",
            supplier_order_line=line_one, quantity_delta=0,
        )
    negative_receipt = GoodsReceipt.objects.create(
        supplier_order=supplier_one, kind="receipt", reason="", note="",
        submission_id=uuid4(), submission_digest=b"n" * 32, actor=manager,
    )
    with allow_document_child_inserts(), pytest.raises(ValueError, match="nicht negativ"):
        GoodsReceiptLine.objects.create(
            receipt=negative_receipt, kind="receipt",
            supplier_order_line=line_one, quantity_delta=-1,
        )
    positive_receipt = GoodsReceipt.objects.create(
        supplier_order=supplier_one, kind="correction", reason="Positive Korrektur",
        note="", submission_id=uuid4(), submission_digest=b"p" * 32, actor=manager,
    )
    with allow_document_child_inserts():
        positive_line = GoodsReceiptLine.objects.create(
            receipt=positive_receipt, kind="correction",
            supplier_order_line=line_one, quantity_delta=1,
        )
    assert positive_line.quantity_delta == 1
    with pytest.raises(IntegrityError), transaction.atomic():
        SupplierOrder.objects.create(
            campaign=ctx["campaign"], supplier=None,
            supplier_name=f"Lieferant {ctx['campaign'].title}-db-bad",
            order_number="LB-DB-BAD", version=2, version_reason="",
            submission_id=uuid4(), submission_digest=b"a" * 32,
            lines_digest=b"b" * 32, confirmed_by=manager, confirmed_at=timezone.now(),
        )
    allowed = SupplierOrder.objects.create(
        campaign=ctx["campaign"], supplier=None,
        supplier_name=f"Lieferant {ctx['campaign'].title}-db-ok",
        order_number="LB-DB-OK", version=1, version_reason="",
        submission_id=uuid4(), submission_digest=b"c" * 32,
        lines_digest=b"d" * 32, confirmed_by=manager, confirmed_at=timezone.now(),
    )
    assert allowed.version == 1 and allowed.version_reason == ""

def test_goods_receipt_orm_bypass_and_db_trigger_guards(local_cms):
    ctx = _receipt_scenario(local_cms, "receipt-bypass")
    manager = ctx["manager"]
    supplier_one, line_one = ctx["supplier_one"], ctx["line_one"]
    extra_line = {
        "supplier_order": supplier_one, "campaign_product": ctx["row_one"],
        "product_name": "Bypass", "category_name": "Kategorie", "supplier_name": "Lieferant",
        "unit_name": "Einheit", "unit_abbreviation": "E", "ordered_quantity": 1,
        "paid_quantity": 0, "unpaid_quantity": 1,
    }
    with pytest.raises(ValueError, match="Belegpfad"):
        SupplierOrderLine.objects.create(**extra_line)
    with pytest.raises(ValueError, match="Belegpfad"):
        SupplierOrderLine.objects.bulk_create([SupplierOrderLine(**extra_line)])
    assert SupplierOrderLine.objects.filter(supplier_order=supplier_one).count() == 1
    receipt = GoodsReceipt.objects.create(
        supplier_order=supplier_one, kind="receipt", reason="", note="",
        submission_id=uuid4(), submission_digest=b"r" * 32, actor=manager,
    )
    line_args = {
        "receipt": receipt, "supplier_order_line": line_one, "quantity_delta": 1,
    }
    with pytest.raises(ValueError, match="Belegpfad"):
        GoodsReceiptLine.objects.create(**line_args, kind="receipt")
    with pytest.raises(ValueError, match="Belegpfad"):
        GoodsReceiptLine.objects.bulk_create([
            GoodsReceiptLine(**line_args, kind="receipt"),
        ])
    with pytest.raises(ValueError, match="Belegart"), allow_document_child_inserts():
        GoodsReceiptLine.objects.create(**line_args, kind="correction")
    correction_receipt = GoodsReceipt.objects.create(
        supplier_order=supplier_one, kind="correction", reason="Bypass negativ",
        note="", submission_id=uuid4(), submission_digest=b"c" * 32, actor=manager,
    )
    with pytest.raises(ValueError, match="nicht negativ"), allow_document_child_inserts():
        GoodsReceiptLine.objects.create(
            receipt=correction_receipt, kind="correction",
            supplier_order_line=line_one, quantity_delta=-1,
        )
    correction_doc = SupplierOrderCorrection.objects.create(
        supplier_order=supplier_one, reason="Bypass", submission_id=uuid4(),
        submission_digest=b"s" * 32, actor=manager,
    )
    with pytest.raises(ValueError, match="Belegpfad"):
        SupplierOrderCorrectionLine.objects.create(
            correction=correction_doc, supplier_order_line=line_one, quantity_delta=1,
        )
    pickup = OrderPickup.objects.create(
        order=ctx["order_a"], kind="handover", reason="", note="Bypass",
        submission_id=uuid4(), submission_digest=b"u" * 32, actor=manager,
    )
    with pytest.raises(ValueError, match="Belegpfad"):
        OrderPickupLine.objects.create(
            pickup=pickup, order_item=ctx["order_a"].items.first(), quantity_delta=1,
        )
    with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO fulfillment_goodsreceiptline "
            "(id, receipt_id, kind, supplier_order_line_id, quantity_delta) "
            "VALUES (%s, %s, %s, %s, %s)",
            [uuid4(), receipt.pk, "correction", line_one.pk, 1],
        )
    with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO fulfillment_goodsreceiptline "
            "(id, receipt_id, kind, supplier_order_line_id, quantity_delta) "
            "VALUES (%s, %s, %s, %s, %s)",
            [uuid4(), correction_receipt.pk, "correction", line_one.pk, -1],
        )
    with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO fulfillment_supplierordercorrectionline "
            "(id, correction_id, supplier_order_line_id, quantity_delta) "
            "VALUES (%s, %s, %s, %s)",
            [uuid4(), correction_doc.pk, line_one.pk, -6],
        )
    with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO fulfillment_orderpickupline "
            "(id, pickup_id, order_item_id, quantity_delta) VALUES (%s, %s, %s, %s)",
            [uuid4(), pickup.pk, ctx["order_a"].items.first().pk, -1],
        )
    assert not GoodsReceiptLine.objects.filter(receipt=receipt).exists()
    assert not GoodsReceiptLine.objects.filter(receipt=correction_receipt).exists()
    assert not SupplierOrderCorrectionLine.objects.filter(correction=correction_doc).exists()
    assert not OrderPickupLine.objects.filter(pickup=pickup).exists()


def test_legacy_fulfilled_projection_and_correction(local_cms):
    ctx, order, items = _ready_pickup_scenario(local_cms, "legacy-pickup")
    manager, client = ctx["manager"], ctx["client"]
    order_services.mark_collected(
        request_for(manager, client), order.pk, order.revision, note="Vor #65 abgeholt",
    )
    order.refresh_from_db()
    with connection.cursor() as cursor:
        cursor.execute(
            "DELETE FROM fulfillment_orderpickupline WHERE pickup_id IN "
            "(SELECT id FROM fulfillment_orderpickup WHERE order_id = %s)", [order.pk],
        )
        cursor.execute("DELETE FROM fulfillment_orderpickup WHERE order_id = %s", [order.pk])
    marker = OrderPickupLegacy.objects.create(order=order)
    assert "Abholung vor #65 dokumentiert" in marker.note
    order = order.__class__.objects.select_related("legacy_pickup").get(pk=order.pk)
    projection = selectors.decorate_order_items(order, order.items.order_by("pk"))
    assert projection["legacy_pickup"] is True
    assert projection["pickup_label"] == "Abholung vor #65 dokumentiert"
    assert projection["total_picked"] == projection["total_ordered"]
    assert projection["total_open"] == 0
    assert all(item.picked_quantity == item.quantity for item in projection["items"])
    assert all(item.open_quantity == 0 for item in projection["items"])
    admin_url = reverse("orders_admin:order_detail", kwargs={"order_id": order.pk})
    admin_html = client.get(admin_url).content.decode()
    assert "Abholung vor #65 dokumentiert" in admin_html
    assert "keine Einzelbelege vorhanden" in admin_html
    member_html = ctx["client_a"].get(
        reverse("orders:order_detail", kwargs={"order_id": order.pk}),
    ).content.decode()
    assert "Abholung vor #65 dokumentiert" in member_html
    item_one = items[0]
    correction = correct_pickup(
        manager, client, order, {str(item_one.pk): -1}, reason="Altbestand korrigiert",
        submission_id=uuid4(),
    )
    assert correction.kind == "correction"
    order.refresh_from_db()
    assert order.status == "confirmed" and order.pickup_status == "ready"
    projection = selectors.decorate_order_items(order, order.items.order_by("pk"))
    assert projection["legacy_pickup"] is True
    assert projection["items"][0].picked_quantity == item_one.quantity - 1
    assert projection["items"][0].open_quantity == 1
    notice = OrderNotice.objects.get(order=order)
    status = selectors.notice_status(notice, order)
    assert status["key"] == "reopened" and status["actionable"] is False
    assert status["label"] != "Manuell dokumentiert"
    assert "wieder geöffnet" in status["label"]
    assert not selectors.manual_order_notices().filter(order=order).exists()
    detail_html = client.get(admin_url).content.decode()
    assert "wieder geöffnet" in detail_html
    assert "Manuell dokumentiert" not in detail_html


def test_correction_cannot_reopen_completed_campaign(local_cms):
    ctx, order, items = _ready_pickup_scenario(local_cms, "completed-reopen")
    manager, client = ctx["manager"], ctx["client"]
    campaign = ctx["campaign"]
    campaign.refresh_from_db()
    if campaign.status == "closed":
        order_services.start_fulfilling(
            request_for(manager, client), campaign.pk, campaign.revision,
        )
        campaign.refresh_from_db()
    order_services.mark_collected(
        request_for(manager, client), order.pk, order.revision, note="Vollständig",
    )
    for other in Order.objects.filter(campaign=campaign, status="confirmed").exclude(pk=order.pk):
        other.refresh_from_db()
        order_services.cancel_offline_order(
            request_for(manager, client), other.pk, other.revision, "Nicht abgeholt",
        )
    campaign.refresh_from_db()
    order_services.complete_campaign(
        request_for(manager, client), campaign.pk, campaign.revision,
    )
    campaign.refresh_from_db()
    order.refresh_from_db()
    assert campaign.status == "completed" and order.status == "fulfilled"
    with pytest.raises(ValidationError, match="abgeschlossen"):
        services.correct_pickup(
            request_for(manager, client), order.pk, order.revision,
            {str(items[0].pk): -1}, reason="Wieder öffnen", submission_id=uuid4(),
        )
    order.refresh_from_db()
    assert order.status == "fulfilled" and order.pickup_status == "collected"
    assert OrderPickup.objects.filter(order=order).count() == 1
    assert not order.audit_events.filter(action="order_pickup_corrected").exists()
    allowed = services.correct_pickup(
        request_for(manager, client), order.pk, order.revision,
        {str(items[0].pk): 1}, reason="Überlieferung dokumentiert", submission_id=uuid4(),
    )
    assert allowed.kind == "correction"
    order.refresh_from_db()
    assert order.status == "fulfilled" and order.pickup_status == "collected"
