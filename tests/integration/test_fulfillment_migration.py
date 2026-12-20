"""Rehearse the #64/#65 fulfillment migration on isolated PostgreSQL with data and reverse guard."""
import hashlib
import json
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

import pyotp
import pytest
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, RequestFactory
from django.utils import timezone

from accounts import mfa
from accounts.models import DirectPermissionGrant, MFADevice, RoleControl, User
from accounts.permissions import PermissionCode
from fulfillment import selectors as fulfillment_selectors
from fulfillment.models import (
    FulfillmentAudit,
    FulfillmentExportRun,
    GoodsReceipt,
    GoodsReceiptLine,
    OrderNotice,
    OrderPickup,
    OrderPickupLegacy,
    OrderPickupLine,
    SupplierOrder,
    SupplierOrderLine,
    allow_document_child_inserts,
)
from members.models import Member, Membership, MembershipStatusPeriod, MembershipType
from orders.models import (
    Campaign,
    CampaignProduct,
    Order,
    OrderAudit,
    OrderItem,
    Product,
    ProductCategory,
    Supplier,
    Unit,
)
from payments import ledger

FULFILLMENT_V1 = ("fulfillment", "0001_initial")
FULFILLMENT_V2 = ("fulfillment", "0002_goodsreceiptline_kind_constraints")
FULFILLMENT = (
    "fulfillment", "0003_orderpickuplegacy_ordernotice_close_reason_and_more",
)
FULFILLMENT_TABLES = (
    "fulfillment_fulfillmentexportrun",
    "fulfillment_fulfillmentaudit",
    "fulfillment_ordernotice",
    "fulfillment_orderpickuplegacy",
    "fulfillment_orderpickupline",
    "fulfillment_orderpickup",
    "fulfillment_goodsreceiptline",
    "fulfillment_goodsreceipt",
    "fulfillment_supplierordercorrectionline",
    "fulfillment_supplierordercorrection",
    "fulfillment_supplierorderline",
    "fulfillment_supplierorder",
)
EXISTING_RECEIVABLE_CENTS = 4321
EXPECTED_CONSTRAINTS = {
    "fulfillment_supplier_order_number",
    "fulfillment_supplier_order_supplier",
    "fulfillment_supplier_order_version",
    "fulfillment_supplier_order_campaign_supplier_version",
    "fulfillment_so_version_reason",
    "fulfillment_so_line_ordered_positive",
    "fulfillment_so_line_paid_split",
    "fulfillment_receipt_reason_pair",
    "fulfillment_receipt_line_kind_quantity",
    "fulfillment_pickup_reason_pair",
    "fulfillment_notice_completion_pair",
    "fulfillment_notice_close_reason",
    "fulfillment_legacy_pickup_reason",
    "fulfillment_legacy_pickup_note",
}
V2_CONSTRAINTS = EXPECTED_CONSTRAINTS - {
    "fulfillment_notice_close_reason",
    "fulfillment_legacy_pickup_reason",
    "fulfillment_legacy_pickup_note",
}


def migrate(*targets):
    MigrationExecutor(connection).migrate(list(targets))


def tables():
    return set(connection.introspection.table_names())


def constraint_names():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT conname FROM pg_constraint WHERE conrelid::regclass::text LIKE 'fulfillment_%'",
        )
        return {row[0] for row in cursor.fetchall()}


def column_names(table):
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = %s",
            [table],
        )
        return {row[0] for row in cursor.fetchall()}


def _seed_existing(actor):
    today = timezone.localdate()
    kind = MembershipType.objects.get_or_create(
        key="MIGFUL", defaults={"name": "Synthetischer Abwicklungstyp"},
    )[0]
    member = Member.objects.create(member_number="MIG-FUL-1", given_names="Demo", family_name="Biene")
    Membership.objects.create(member=member, membership_type=kind, valid_from=today, recorded_by=actor)
    MembershipStatusPeriod.objects.create(
        member=member, status="active", valid_from=today, recorded_by=actor,
    )
    receivable = ledger.issue_receivable(
        member=member, source="synthetic", reference="fulfillment-migration-existing",
        amount_cents=EXISTING_RECEIVABLE_CENTS, description="Bestehende Forderung",
        due_on=today, actor=actor,
    )
    category = ProductCategory.objects.create(name="Fulfill-Kategorie")
    unit = Unit.objects.create(name="Fulfill-Einheit", abbreviation="FE")
    supplier = Supplier.objects.create(name="Fulfill-Lieferant")
    product = Product.objects.create(
        category=category, unit=unit, supplier=supplier, name="Fulfill-Produkt",
    )
    now = timezone.now()
    campaign = Campaign.objects.create(
        title="Fulfill-Migrationskampagne", visibility="members", status="open", price_mode="fixed",
        order_opens_at=now - timedelta(hours=1), order_closes_at=now + timedelta(days=1),
        payment_due_mode="days_after_confirmation", payment_due_days=7,
        created_by=actor, revision=1,
    )
    row = CampaignProduct.objects.create(
        campaign=campaign, product=product, fixed_unit_price_cents=500,
        min_quantity=1, max_quantity=10, position=0,
    )
    order = Order.objects.create(
        order_number="SB-FUL-MIG-1", member=member, campaign=campaign, status="reserved",
        source="member", submission_id=None, created_by=actor,
    )
    item = OrderItem.objects.create(
        order=order, campaign_product=row, product_name=product.name,
        category_name=category.name, supplier_name=supplier.name,
        unit_name=unit.name, unit_abbreviation=unit.abbreviation, quantity=2,
    )
    OrderAudit.objects.create(
        actor=actor, campaign=campaign, order=order, action="order_created",
        details={"order_number": order.order_number},
    )
    return {
        "member": member, "receivable": receivable, "category": category, "unit": unit,
        "supplier": supplier, "product": product, "campaign": campaign, "row": row,
        "order": order, "item": item,
    }


def _seed_fulfillment(actor, data):
    now = timezone.now()
    supplier_order = SupplierOrder.objects.create(
        campaign=data["campaign"], supplier=data["supplier"],
        supplier_name=data["supplier"].name, order_number="LB-MIG-1", version=1,
        version_reason="", submission_id=uuid4(), submission_digest=b"s" * 32,
        lines_digest=b"l" * 32, confirmed_by=actor, confirmed_at=now,
    )
    with allow_document_child_inserts():
        line = SupplierOrderLine.objects.create(
            supplier_order=supplier_order, campaign_product=data["row"],
            product_name=data["product"].name, category_name=data["category"].name,
            supplier_name=data["supplier"].name, unit_name=data["unit"].name,
            unit_abbreviation=data["unit"].abbreviation, ordered_quantity=2,
            paid_quantity=1, unpaid_quantity=1,
        )
    receipt = GoodsReceipt.objects.create(
        supplier_order=supplier_order, kind="receipt", reason="", note="Migration",
        submission_id=uuid4(), submission_digest=b"r" * 32, actor=actor,
    )
    with allow_document_child_inserts():
        GoodsReceiptLine.objects.create(
            receipt=receipt, kind="receipt", supplier_order_line=line, quantity_delta=1,
        )
    pickup = OrderPickup.objects.create(
        order=data["order"], kind="handover", reason="", note="Migration",
        submission_id=uuid4(), submission_digest=b"p" * 32, actor=actor,
    )
    with allow_document_child_inserts():
        OrderPickupLine.objects.create(
            pickup=pickup, order_item=data["item"], quantity_delta=1,
        )
    notice = OrderNotice.objects.create(
        order=data["order"], kind="pickup_ready", recipient_kind="manager",
    )
    FulfillmentAudit.objects.create(
        actor=actor, campaign=data["campaign"], supplier_order=supplier_order,
        action="supplier_order_created", details={"order_number": supplier_order.order_number},
    )
    FulfillmentExportRun.objects.create(
        actor=actor, kind="supplier_order", supplier_order=supplier_order,
        row_count=1, columns=["Produkt"],
    )
    return supplier_order, line, receipt, pickup, notice


def _delete_fulfillment_rows():
    existing = tables()
    with connection.cursor() as cursor:
        for table in FULFILLMENT_TABLES:
            if table in existing:
                cursor.execute(f"DELETE FROM {table}")


@pytest.mark.django_db(transaction=True)
def test_fulfillment_migration_preserves_orders_and_guards_reverse():
    assert connection.vendor == "postgresql"
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    try:
        actor = User.objects.create_user("fulfillment-migration@example.invalid")
        data = _seed_existing(actor)
        # Empty reverse and forward keep unrelated members, orders and ledger intact.
        migrate(("fulfillment", None))
        assert not any(name.startswith("fulfillment_") for name in tables())
        assert Member.objects.filter(pk=data["member"].pk).exists()
        assert Order.objects.filter(pk=data["order"].pk, order_number="SB-FUL-MIG-1").exists()
        assert OrderItem.objects.filter(pk=data["item"].pk, quantity=2).exists()
        assert from_payments_amount(data["receivable"].pk) == EXISTING_RECEIVABLE_CENTS
        migrate(FULFILLMENT)
        assert set(FULFILLMENT_TABLES) <= tables()
        assert constraint_names() >= EXPECTED_CONSTRAINTS
        assert "kind" in column_names("fulfillment_goodsreceiptline")
        assert "close_reason" in column_names("fulfillment_ordernotice")
        assert "fulfillment_orderpickuplegacy" in tables()
        assert Member.objects.filter(pk=data["member"].pk).exists()
        assert Order.objects.filter(pk=data["order"].pk).exists()
        assert from_payments_amount(data["receivable"].pk) == EXISTING_RECEIVABLE_CENTS

        # Fully populated fulfillment data must block rollback and remain intact.
        supplier_order, line, receipt, pickup, notice = _seed_fulfillment(actor, data)
        with pytest.raises(RuntimeError, match="fulfillment data"):
            migrate(("fulfillment", None))
        assert set(FULFILLMENT_TABLES) <= tables()
        assert SupplierOrder.objects.filter(pk=supplier_order.pk, order_number="LB-MIG-1").exists()
        assert SupplierOrderLine.objects.filter(pk=line.pk, ordered_quantity=2).exists()
        assert GoodsReceipt.objects.filter(pk=receipt.pk).exists()
        assert OrderPickup.objects.filter(pk=pickup.pk).exists()
        assert OrderNotice.objects.filter(pk=notice.pk).exists()
        assert FulfillmentAudit.objects.filter(campaign=data["campaign"]).exists()
        assert FulfillmentExportRun.objects.filter(supplier_order=supplier_order).exists()
        assert Order.objects.filter(pk=data["order"].pk).exists()

        _delete_fulfillment_rows()
        migrate(("fulfillment", None))
        assert not any(name.startswith("fulfillment_") for name in tables())
        assert Member.objects.filter(pk=data["member"].pk).exists()
        assert Order.objects.filter(pk=data["order"].pk).exists()
        assert from_payments_amount(data["receivable"].pk) == EXISTING_RECEIVABLE_CENTS
        migrate(FULFILLMENT)
        assert set(FULFILLMENT_TABLES) <= tables()
        assert constraint_names() >= EXPECTED_CONSTRAINTS
        assert "kind" in column_names("fulfillment_goodsreceiptline")
        assert Member.objects.filter(pk=data["member"].pk).exists()
        assert Order.objects.filter(pk=data["order"].pk).exists()
        assert from_payments_amount(data["receivable"].pk) == EXISTING_RECEIVABLE_CENTS
    finally:
        migrate(*latest)


@pytest.mark.django_db(transaction=True)
def test_fulfillment_0002_upgrade_backfills_kind_and_enforces_constraints():
    assert connection.vendor == "postgresql"
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    try:
        migrate(("fulfillment", None))
        migrate(FULFILLMENT_V1)
        assert "kind" not in column_names("fulfillment_goodsreceiptline")
        actor = User.objects.create_user("fulfillment-upgrade@example.invalid")
        data = _seed_existing(actor)
        old_apps = MigrationExecutor(connection).loader.project_state(FULFILLMENT_V1).apps
        OldOrder = old_apps.get_model("fulfillment", "SupplierOrder")
        OldLine = old_apps.get_model("fulfillment", "SupplierOrderLine")
        OldReceipt = old_apps.get_model("fulfillment", "GoodsReceipt")
        OldReceiptLine = old_apps.get_model("fulfillment", "GoodsReceiptLine")
        now = timezone.now()
        old_order = OldOrder.objects.create(
            campaign_id=data["campaign"].pk, supplier_id=data["supplier"].pk,
            supplier_name=data["supplier"].name, order_number="LB-MIG-UP-1", version=1,
            version_reason="", submission_id=uuid4(), submission_digest=b"s" * 32,
            lines_digest=b"l" * 32, confirmed_by_id=actor.pk, confirmed_at=now,
        )
        old_line = OldLine.objects.create(
            supplier_order_id=old_order.pk, campaign_product_id=data["row"].pk,
            product_name=data["product"].name, category_name=data["category"].name,
            supplier_name=data["supplier"].name, unit_name=data["unit"].name,
            unit_abbreviation=data["unit"].abbreviation, ordered_quantity=2,
            paid_quantity=1, unpaid_quantity=1,
        )
        old_receipt = OldReceipt.objects.create(
            supplier_order_id=old_order.pk, kind="correction", reason="Altkorrektur",
            note="", submission_id=uuid4(), submission_digest=b"r" * 32, actor_id=actor.pk,
        )
        old_receipt_line = OldReceiptLine.objects.create(
            receipt_id=old_receipt.pk, supplier_order_line_id=old_line.pk, quantity_delta=-1,
        )
        migrate(FULFILLMENT_V2)
        assert "kind" in column_names("fulfillment_goodsreceiptline")
        assert constraint_names() >= V2_CONSTRAINTS
        from fulfillment.models import GoodsReceipt, GoodsReceiptLine, SupplierOrder

        upgraded_line = GoodsReceiptLine.objects.get(pk=old_receipt_line.pk)
        assert upgraded_line.kind == "correction"
        assert upgraded_line.quantity_delta == -1
        correction_receipt = GoodsReceipt.objects.create(
            supplier_order_id=old_order.pk, kind="correction", reason="Ungültige Nullkorrektur",
            note="", submission_id=uuid4(), submission_digest=b"x" * 32, actor=actor,
        )
        with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO fulfillment_goodsreceiptline "
                "(id, receipt_id, kind, supplier_order_line_id, quantity_delta) "
                "VALUES (%s, %s, %s, %s, %s)",
                [uuid4(), correction_receipt.pk, "correction", old_line.pk, 0],
            )
        with pytest.raises(IntegrityError), transaction.atomic():
            SupplierOrder.objects.create(
                campaign=data["campaign"], supplier=data["supplier"],
                supplier_name=data["supplier"].name, order_number="LB-MIG-UP-2",
                version=2, version_reason="", submission_id=uuid4(),
                submission_digest=b"v" * 32, lines_digest=b"w" * 32,
                confirmed_by=actor, confirmed_at=now,
            )
        with pytest.raises(RuntimeError, match="fulfillment data"):
            migrate(FULFILLMENT_V1)
        assert constraint_names() >= V2_CONSTRAINTS
        assert "kind" in column_names("fulfillment_goodsreceiptline")
        GoodsReceiptLine.objects.get(pk=old_receipt_line.pk)

        _delete_fulfillment_rows()
        migrate(FULFILLMENT_V1)
        assert "kind" not in column_names("fulfillment_goodsreceiptline")
        assert "fulfillment_so_version_reason" not in constraint_names()
        assert "fulfillment_receipt_line_kind_quantity" not in constraint_names()
        migrate(FULFILLMENT_V2)
        assert "kind" in column_names("fulfillment_goodsreceiptline")
        assert constraint_names() >= V2_CONSTRAINTS
    finally:
        migrate(*latest)


def _seed_0003_legacy_data(actor, data, old_apps):
    OldOrder = old_apps.get_model("orders", "Order")
    OldItem = old_apps.get_model("orders", "OrderItem")
    OldAudit = old_apps.get_model("orders", "OrderAudit")
    OldNotice = old_apps.get_model("fulfillment", "OrderNotice")
    OldPickup = old_apps.get_model("fulfillment", "OrderPickup")
    OldSupplierOrder = old_apps.get_model("fulfillment", "SupplierOrder")
    OldSupplierOrderLine = old_apps.get_model("fulfillment", "SupplierOrderLine")
    now = timezone.now()
    legacy_order = OldOrder.objects.create(
        order_number="SB-LEGACY-MIG-1", member_id=data["member"].pk,
        campaign_id=data["campaign"].pk, status="fulfilled", pickup_status="collected",
        source="offline", submission_id=uuid4(), total_cents=1000,
        due_on=timezone.localdate(), payment_receivable_id=data["receivable"].pk,
        created_by_id=actor.pk, confirmed_by_id=actor.pk, confirmed_at=now,
        fulfilled_by_id=actor.pk, fulfilled_at=now, revision=3,
    )
    quantity = data["item"].quantity
    OldItem.objects.create(
        order_id=legacy_order.pk, campaign_product_id=data["row"].pk,
        product_name=data["product"].name, category_name=data["category"].name,
        supplier_name=data["supplier"].name, unit_name=data["unit"].name,
        unit_abbreviation=data["unit"].abbreviation, quantity=quantity,
        unit_price_cents=500, line_total_cents=500 * quantity,
    )
    notice = OldNotice.objects.create(
        order_id=legacy_order.pk, kind="pickup_ready", recipient_kind="manager",
        state="done", revision=1, completed_by_id=actor.pk, completed_at=now,
        note="Abholung abgeschlossen",
    )
    OldAudit.objects.create(
        campaign_id=data["campaign"].pk, order_id=legacy_order.pk, actor_id=actor.pk,
        action="order_pickup_notice_closed",
        details={"notice_id": str(notice.pk), "reason": "pickup_completed"},
    )
    second_receivable = ledger.issue_receivable(
        member=data["member"], source="synthetic", reference="fulfillment-legacy-picked",
        amount_cents=1000, description="Zweite Legacy-Forderung",
        due_on=timezone.localdate(), actor=actor,
    )
    with_pickup_order = OldOrder.objects.create(
        order_number="SB-LEGACY-MIG-2", member_id=data["member"].pk,
        campaign_id=data["campaign"].pk, status="fulfilled", pickup_status="collected",
        source="offline", submission_id=uuid4(), total_cents=1000,
        due_on=timezone.localdate(), payment_receivable_id=second_receivable.pk,
        created_by_id=actor.pk, confirmed_by_id=actor.pk, confirmed_at=now,
        fulfilled_by_id=actor.pk, fulfilled_at=now, revision=3,
    )
    OldPickup.objects.create(
        order_id=with_pickup_order.pk, kind="handover", reason="", note="Altbeleg",
        submission_id=uuid4(), submission_digest=b"p" * 32, actor_id=actor.pk,
    )
    old_supplier_order = OldSupplierOrder.objects.create(
        campaign_id=data["campaign"].pk, supplier_id=data["supplier"].pk,
        supplier_name="Umbenannter Altlieferant", order_number="LB-LEGACY-DIGEST",
        version=1, version_reason="", submission_id=uuid4(),
        submission_digest=b"s" * 32, lines_digest=b"o" * 32,
        confirmed_by_id=actor.pk, confirmed_at=now,
    )
    OldSupplierOrderLine.objects.create(
        supplier_order_id=old_supplier_order.pk, campaign_product_id=data["row"].pk,
        product_name=data["product"].name, category_name=data["category"].name,
        supplier_name="Umbenannter Altlieferant", unit_name=data["unit"].name,
        unit_abbreviation=data["unit"].abbreviation, ordered_quantity=quantity,
        paid_quantity=1, unpaid_quantity=quantity - 1,
    )
    return {
        "legacy_order": legacy_order, "with_pickup_order": with_pickup_order,
        "notice": notice, "supplier_order": old_supplier_order,
    }


def _assert_0003_backfill(seed, data):
    marker = OrderPickupLegacy.objects.get(order_id=seed["legacy_order"].pk)
    assert marker.reason == "pre_65_fulfilled"
    assert "Abholung vor #65 dokumentiert" in marker.note
    assert not OrderPickup.objects.filter(order_id=seed["legacy_order"].pk).exists()
    assert not OrderPickupLegacy.objects.filter(order_id=seed["with_pickup_order"].pk).exists()
    upgraded_notice = OrderNotice.objects.get(pk=seed["notice"].pk)
    assert upgraded_notice.close_reason == "pickup_completed"
    upgraded_supplier_order = SupplierOrder.objects.get(pk=seed["supplier_order"].pk)
    assert upgraded_supplier_order.supplier_id is None
    expected_payload = [{
        "campaign_product_id": str(data["row"].pk),
        "product_name": data["product"].name,
        "category_name": data["category"].name,
        "supplier_name": "Umbenannter Altlieferant",
        "unit_name": data["unit"].name,
        "unit_abbreviation": data["unit"].abbreviation,
        "ordered_quantity": data["item"].quantity,
    }]
    expected_digest = hashlib.sha256(
        json.dumps(
            expected_payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        ).encode("utf-8"),
    ).digest()
    assert bytes(upgraded_supplier_order.lines_digest) == expected_digest


def _assert_0003_projection_and_correction(actor, data, seed):
    order = Order.objects.select_related("legacy_pickup").get(pk=seed["legacy_order"].pk)
    items = list(OrderItem.objects.filter(order=order).order_by("pk"))
    quantity = data["item"].quantity
    projection = fulfillment_selectors.decorate_order_items(order, items)
    assert projection["legacy_pickup"] is True
    assert projection["pickup_label"] == "Abholung vor #65 dokumentiert"
    assert projection["total_picked"] == quantity and projection["total_open"] == 0
    assert projection["items"][0].picked_quantity == quantity
    assert projection["items"][0].open_quantity == 0
    manager = User.objects.create_user(
        "fulfillment-legacy-manager@example.invalid",
        password="Synthetic migration passphrase 39!",
    )
    DirectPermissionGrant.objects.create(user=manager, permission=PermissionCode.ORDERS_MANAGE)
    DirectPermissionGrant.objects.create(user=manager, permission=PermissionCode.MEMBERS_READ)
    MFADevice.objects.create(
        user=manager, encrypted_seed=mfa.encrypt_seed(manager, pyotp.random_base32()),
    )
    RoleControl.objects.get_or_create(pk=1)
    client = Client()
    client.force_login(manager)
    session = client.session
    session[mfa.MARKER] = {
        "user": manager.pk, "epoch": manager.mfa_epoch,
        "at": int(timezone.now().timestamp()),
    }
    session.save()
    request = RequestFactory().post("/")
    request.user = manager
    request.session = client.session
    from fulfillment import services as fulfillment_services

    with patch("accounts.role_admin.local_enabled", return_value=True):
        correction = fulfillment_services.correct_pickup(
            request, order.pk, order.revision, {str(items[0].pk): -1},
            reason="Altbestand korrigiert", submission_id=uuid4(),
        )
    assert correction.kind == "correction"
    order.refresh_from_db()
    assert order.status == "confirmed" and order.pickup_status == "ready"
    corrected_projection = fulfillment_selectors.decorate_order_items(
        order, OrderItem.objects.filter(order=order).order_by("pk"),
    )
    assert corrected_projection["legacy_pickup"] is True
    assert corrected_projection["items"][0].picked_quantity == quantity - 1
    assert corrected_projection["items"][0].open_quantity == 1


@pytest.mark.django_db(transaction=True)
def test_fulfillment_0003_backfills_legacy_pickup_and_close_reason():
    assert connection.vendor == "postgresql"
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    try:
        migrate(("fulfillment", None))
        migrate(FULFILLMENT_V2)
        actor = User.objects.create_user("fulfillment-legacy@example.invalid")
        data = _seed_existing(actor)
        old_apps = MigrationExecutor(connection).loader.project_state(FULFILLMENT_V2).apps
        seed = _seed_0003_legacy_data(actor, data, old_apps)
        migrate(FULFILLMENT)
        _assert_0003_backfill(seed, data)
        _assert_0003_projection_and_correction(actor, data, seed)
        with pytest.raises(RuntimeError, match="fulfillment data"):
            migrate(FULFILLMENT_V2)
        assert "fulfillment_orderpickuplegacy" in tables()
        _delete_fulfillment_rows()
        migrate(FULFILLMENT_V2)
        assert "fulfillment_orderpickuplegacy" not in tables()
        assert "close_reason" not in column_names("fulfillment_ordernotice")
        assert "fulfillment_notice_close_reason" not in constraint_names()
        migrate(FULFILLMENT)
        assert "fulfillment_orderpickuplegacy" in tables()
        assert "close_reason" in column_names("fulfillment_ordernotice")
        assert constraint_names() >= EXPECTED_CONSTRAINTS
    finally:
        migrate(*latest)

def from_payments_amount(receivable_id):
    from payments.models import Receivable

    return Receivable.objects.get(pk=receivable_id).amount_cents
