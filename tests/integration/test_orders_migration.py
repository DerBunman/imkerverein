"""Rehearse the #53-#57 orders migration on isolated PostgreSQL with data and reverse guard."""
import json
from datetime import timedelta
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from website_cms.helpers import account
from website_cms.orders_helpers import (
    MEMBERS_MANAGE,
    MEMBERS_READ,
    ORDERS_MANAGE,
    approve_orders,
    finalization_preview_token,
    make_member,
    request_for,
)

from accounts.models import RoleControl, User
from members.models import Member, Membership, MembershipStatusPeriod, MembershipType
from notifications.models import RestoreQuarantine
from orders import invariants, services
from orders.models import (
    Campaign,
    CampaignProduct,
    Order,
    OrderAmendment,
    OrderAudit,
    OrderExportRun,
    OrderItem,
    OrderItemCorrection,
    OrderShortfallCredit,
    Product,
    ProductCategory,
    Supplier,
    Unit,
)
from payments import ledger
from payments.models import Receivable, ReceivableAdjustment

ORDERS_V1 = ("orders", "0001_initial")
ORDERS_0007 = ("orders", "0007_b05_third_review")
ORDERS_0008 = ("orders", "0008_order_amendment_consistency")
ORDERS = ("orders", "0009_ledger_and_pickup_invariants")
ORDERS_BINDING = ("orders", "0004_order_binding_policy")
FULFILLMENT = (
    "fulfillment", "0003_orderpickuplegacy_ordernotice_close_reason_and_more",
)
EXISTING_RECEIVABLE_CENTS = 1234
EXPECTED_CONSTRAINTS = {
    "orders_order_confirmation_pair",
    "orders_order_cancellation_pair",
    "orders_campaign_due_config",
    "orders_campaign_finalized_state",
    "orders_item_price_pair",
    "orders_tier_unique_threshold",
}


def migrate(*targets):
    MigrationExecutor(connection).migrate(list(targets))


def tables():
    return set(connection.introspection.table_names())


def constraint_names():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT conname FROM pg_constraint WHERE conrelid::regclass::text LIKE 'orders_%' "
            "UNION SELECT indexname FROM pg_indexes WHERE schemaname='public' AND tablename LIKE 'orders_%'",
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


def constraint_definitions():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conrelid::regclass::text LIKE 'orders_%'",
        )
        return {row[0]: row[1] for row in cursor.fetchall()}


def seed_unrelated_data():
    today = timezone.localdate()
    actor = User.objects.create_user("orders-migration@example.invalid")
    kind = MembershipType.objects.get_or_create(
        key="MIGTYPE", defaults={"name": "Synthetischer Migrationstyp"},
    )[0]
    member = Member.objects.create(member_number="MIG-ORD-1", given_names="Demo", family_name="Biene")
    Membership.objects.create(member=member, membership_type=kind, valid_from=today, recorded_by=actor)
    MembershipStatusPeriod.objects.create(member=member, status="active", valid_from=today, recorded_by=actor)
    receivable = ledger.issue_receivable(
        member=member, source="synthetic", reference="migration-existing",
        amount_cents=EXISTING_RECEIVABLE_CENTS, description="Bestehende Forderung",
        due_on=today, actor=actor,
    )
    return actor, member, kind, receivable


def seed_order_data(actor, member):
    category = ProductCategory.objects.create(name="Migrationskategorie")
    unit = Unit.objects.create(name="Migrationseinheit", abbreviation="ME")
    supplier = Supplier.objects.create(name="Migrationslieferant")
    product = Product.objects.create(category=category, unit=unit, supplier=supplier, name="Migrationsprodukt")
    now = timezone.now()
    campaign = Campaign.objects.create(
        title="Migrationskampagne", visibility="members", status="open", price_mode="fixed",
        order_opens_at=now - timedelta(hours=1), order_closes_at=now + timedelta(days=1),
        payment_due_mode="days_after_confirmation", payment_due_days=7,
        created_by=actor, revision=1,
    )
    row = CampaignProduct.objects.create(
        campaign=campaign, product=product, fixed_unit_price_cents=500,
        min_quantity=1, max_quantity=10, position=0,
    )
    order = Order.objects.create(
        order_number="SB-MIG-1", member=member, campaign=campaign, status="reserved",
        source="member", submission_id=None, created_by=actor,
    )
    OrderItem.objects.create(
        order=order, campaign_product=row, product_name=product.name,
        category_name=category.name, supplier_name=supplier.name,
        unit_name=unit.name, unit_abbreviation=unit.abbreviation, quantity=2,
    )
    OrderAudit.objects.create(
        actor=actor, campaign=campaign, order=order, action="order_created",
        details={"order_number": order.order_number},
    )
    OrderExportRun.objects.create(
        actor=actor, kind="aggregation", row_count=1, columns=["Produkt"],
        campaign=campaign, filtered=True,
    )
    return [order, OrderAudit.objects.get(pk=OrderAudit.objects.first().pk), campaign, row, product,
            category, unit, supplier]


def _remove_order_data(records):
    order, audit, campaign, row, product, category, unit, supplier = records
    OrderExportRun.objects.all().delete()
    with connection.cursor() as cursor:
        cursor.execute("DELETE FROM orders_orderaudit WHERE id = %s", [audit.pk])
    OrderItem.objects.filter(order=order).delete()
    Order.objects.filter(pk=order.pk).delete()
    CampaignProduct.objects.filter(pk=row.pk).delete()
    Campaign.objects.filter(pk=campaign.pk).delete()
    Product.objects.filter(pk=product.pk).delete()
    ProductCategory.objects.filter(pk=category.pk).delete()
    Unit.objects.filter(pk=unit.pk).delete()
    Supplier.objects.filter(pk=supplier.pk).delete()


def seed_old_0001_order(actor, member):
    old_apps = MigrationExecutor(connection).loader.project_state(ORDERS_V1).apps
    OldCampaign = old_apps.get_model("orders", "Campaign")
    OldOrder = old_apps.get_model("orders", "Order")
    now = timezone.now()
    campaign = OldCampaign.objects.create(
        title="Upgrade Kampagne", description="", visibility="members", status="open",
        price_mode="fixed", order_opens_at=now - timedelta(hours=1),
        order_closes_at=now + timedelta(days=1), payment_due_mode="fixed_date",
        payment_due_on=timezone.localdate(), payment_due_days=None, prices_finalized_at=None,
        cancellation_reason="", revision=1, created_by_id=actor.pk,
    )
    submission = uuid4()
    order = OldOrder.objects.create(
        order_number="SB-OLD-1", member_id=member.pk, campaign_id=campaign.pk,
        status="reserved", pickup_status="not_ready", source="member",
        submission_id=submission, total_cents=None, due_on=None,
        created_by_id=actor.pk, revision=0,
    )
    return order, submission


@pytest.mark.django_db(transaction=True)
def test_orders_migration_preserves_data_and_guards_reverse():
    assert connection.vendor == "postgresql"
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    try:
        actor, member, kind, receivable = seed_unrelated_data()
        # Empty schema reverse and forward migration keep unrelated records intact.
        migrate(("orders", None))
        assert not any(name.startswith("orders_") for name in tables())
        assert Member.objects.filter(pk=member.pk).exists()
        assert Membership.objects.filter(member=member).exists()
        assert MembershipStatusPeriod.objects.filter(member=member).exists()
        assert MembershipType.objects.filter(pk=kind.pk).exists()
        migrate(ORDERS, FULFILLMENT)
        assert "orders_order" in tables()
        assert "submission_digest" in column_names("orders_order")
        assert constraint_names() >= EXPECTED_CONSTRAINTS
        assert Member.objects.filter(pk=member.pk).exists()
        assert receivable.amount_cents == EXISTING_RECEIVABLE_CENTS
        from payments.models import Receivable
        assert Receivable.objects.filter(pk=receivable.pk, amount_cents=EXISTING_RECEIVABLE_CENTS).exists()

        # Populate every order table; reverse guard must refuse and preserve data.
        order, audit, campaign, row, product, category, unit, supplier = seed_order_data(actor, member)
        with pytest.raises(RuntimeError, match="collective order data"):
            migrate(("orders", None))
        # The dependent fulfillment app rolls back first when empty; restore it before
        # continuing to exercise the preserved order data.
        migrate(FULFILLMENT)
        assert "orders_order" in tables()
        assert Order.objects.filter(pk=order.pk, order_number="SB-MIG-1").exists()
        assert OrderAudit.objects.filter(pk=audit.pk).exists()
        assert OrderItem.objects.filter(order=order, quantity=2).exists()
        assert Campaign.objects.filter(pk=campaign.pk, status="open").exists()
        assert CampaignProduct.objects.filter(pk=row.pk, fixed_unit_price_cents=500).exists()
        assert Product.objects.filter(pk=product.pk).exists()
        assert ProductCategory.objects.filter(pk=category.pk).exists()
        assert Unit.objects.filter(pk=unit.pk).exists()
        assert Supplier.objects.filter(pk=supplier.pk).exists()
        assert OrderExportRun.objects.filter(campaign=campaign).exists()

        # Removing the guarded business data allows an explicit empty reverse and re-upgrade.
        _remove_order_data((order, audit, campaign, row, product, category, unit, supplier))
        migrate(("orders", None))
        assert not any(name.startswith("orders_") for name in tables())
        migrate(ORDERS, FULFILLMENT)
        assert "orders_order" in tables()
        assert "submission_digest" in column_names("orders_order")
        assert "binding" in column_names("orders_order")
        assert constraint_names() >= EXPECTED_CONSTRAINTS
        assert Member.objects.filter(pk=member.pk).exists()
        assert Receivable.objects.filter(pk=receivable.pk, amount_cents=EXISTING_RECEIVABLE_CENTS).exists()
    finally:
        migrate(*latest)


def _seed_legacy_variable_order(actor, member, *, number, finalized):
    old_apps = MigrationExecutor(connection).loader.project_state(
        ("orders", "0003_binding_order_labels"),
    ).apps
    OldUnit = old_apps.get_model("orders", "Unit")
    OldCategory = old_apps.get_model("orders", "ProductCategory")
    OldSupplier = old_apps.get_model("orders", "Supplier")
    OldProduct = old_apps.get_model("orders", "Product")
    OldCampaign = old_apps.get_model("orders", "Campaign")
    OldCampaignProduct = old_apps.get_model("orders", "CampaignProduct")
    OldTier = old_apps.get_model("orders", "CampaignProductTier")
    OldOrder = old_apps.get_model("orders", "Order")
    OldOrderItem = old_apps.get_model("orders", "OrderItem")
    now = timezone.now()
    suffix = number.lower()
    unit = OldUnit.objects.create(name=f"Alt-Einheit {suffix}", abbreviation="AE")
    category = OldCategory.objects.create(name=f"Alt-Kategorie {suffix}")
    supplier = OldSupplier.objects.create(name=f"Alt-Lieferant {suffix}")
    product = OldProduct.objects.create(
        category=category, unit=unit, supplier=supplier, name=f"Alt-Produkt {suffix}",
    )
    campaign = OldCampaign.objects.create(
        title=f"Altkampagne {suffix}", description="", visibility="members",
        status="closed" if finalized else "open", price_mode="variable",
        order_opens_at=now - timedelta(hours=2), order_closes_at=now + timedelta(hours=2),
        payment_due_mode="days_after_confirmation", payment_due_on=None, payment_due_days=7,
        prices_finalized_at=now if finalized else None, cancellation_reason="", revision=0,
        created_by_id=actor.pk,
    )
    row = OldCampaignProduct.objects.create(
        campaign=campaign, product=product, fixed_unit_price_cents=None,
        final_unit_price_cents=900 if finalized else None,
        final_total_quantity=3 if finalized else None,
        min_quantity=1, max_quantity=10, position=0,
    )
    OldTier.objects.create(campaign_product=row, min_quantity=1, unit_price_cents=1000)
    OldTier.objects.create(campaign_product=row, min_quantity=5, unit_price_cents=800)
    order = OldOrder.objects.create(
        order_number=number, member_id=member.pk, campaign_id=campaign.pk,
        status="reserved", pickup_status="not_ready", source="member",
        submission_id=uuid4(), total_cents=None, due_on=None,
        created_by_id=actor.pk, revision=0,
    )
    OldOrderItem.objects.create(
        order=order, campaign_product=row, product_name=product.name,
        category_name=category.name, supplier_name=supplier.name,
        unit_name=unit.name, unit_abbreviation=unit.abbreviation, quantity=3 if finalized else 2,
    )
    return campaign.pk, order.pk


@pytest.mark.django_db(transaction=True)
def test_orders_legacy_reservation_upgrade_stays_unbound_until_old_confirmation():
    assert connection.vendor == "postgresql"
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    try:
        migrate(("orders", None))
        migrate(("orders", "0003_binding_order_labels"), FULFILLMENT)
        RoleControl.objects.get_or_create(pk=1)
        RestoreQuarantine.objects.get_or_create(pk=1, defaults={"active": False})
        with patch("accounts.role_admin.local_enabled", return_value=True):
            admin, admin_client = account(
                "legacy-a-admin", ORDERS_MANAGE, MEMBERS_READ, MEMBERS_MANAGE,
            )
            approve_orders("ORDINARY", True, actor=admin)
            member_user, member, member_client = make_member("legacy-a-member")
            campaign_id, order_id = _seed_legacy_variable_order(
                admin, member, number="SB-LEG-A", finalized=False,
            )
            migrate(ORDERS, FULFILLMENT)
            assert "binding" in column_names("orders_order")
            order = Order.objects.get(pk=order_id)
            assert order.binding is False and order.status == "reserved"
            campaign = Campaign.objects.get(pk=campaign_id)
            admin_request = request_for(admin, admin_client)
            services.close_campaign(admin_request, campaign.pk, campaign.revision)
            campaign.refresh_from_db()
            services.finalize_campaign_prices(
                admin_request, campaign.pk, campaign.revision,
                preview_token=finalization_preview_token(admin_request, campaign),
            )
            campaign.refresh_from_db()
            row = CampaignProduct.objects.get(campaign=campaign)
            order.refresh_from_db()
            assert campaign.prices_finalized_at is not None
            assert row.final_total_quantity == 2 and row.final_unit_price_cents == 1000
            assert order.binding is False and order.status == "reserved"
            assert order.payment_receivable_id is None
            assert not Receivable.objects.filter(reference=order.order_number).exists()
            assert not OrderAudit.objects.filter(order=order, action="order_confirmed").exists()
            confirmed = services.confirm_own_order(
                request_for(member_user, member_client), order.pk, order.revision,
            )
            assert confirmed.status == "confirmed" and confirmed.total_cents == 2000
            assert Receivable.objects.filter(reference=order.order_number).count() == 1
            assert OrderAudit.objects.filter(order=order, action="order_confirmed").count() == 1
            with pytest.raises(ValidationError, match="bereits bestätigt"):
                services.confirm_own_order(
                    request_for(member_user, member_client), order.pk, order.revision,
                )
            assert Receivable.objects.filter(reference=order.order_number).count() == 1
            # Reverse guard preserves order data and shortfall table while orders exist.
            with pytest.raises(RuntimeError, match="collective order data"):
                migrate(ORDERS_BINDING)
            assert "orders_ordershortfallcredit" in tables()
            assert "binding" in column_names("orders_order")
            assert Order.objects.filter(pk=order.pk, binding=False).exists()
    finally:
        migrate(*latest)


@pytest.mark.django_db(transaction=True)
def test_orders_finalized_legacy_reservation_upgrade_can_still_confirm_with_scope():
    assert connection.vendor == "postgresql"
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    try:
        migrate(("orders", None))
        migrate(("orders", "0003_binding_order_labels"), FULFILLMENT)
        RoleControl.objects.get_or_create(pk=1)
        RestoreQuarantine.objects.get_or_create(pk=1, defaults={"active": False})
        with patch("accounts.role_admin.local_enabled", return_value=True):
            admin, admin_client = account(
                "legacy-b-admin", ORDERS_MANAGE, MEMBERS_READ, MEMBERS_MANAGE,
            )
            approve_orders("ORDINARY", True, actor=admin)
            _member_user, member, _member_client = make_member("legacy-b-member")
            campaign_id, order_id = _seed_legacy_variable_order(
                admin, member, number="SB-LEG-B", finalized=True,
            )
            migrate(ORDERS, FULFILLMENT)
            order = Order.objects.get(pk=order_id)
            campaign = Campaign.objects.get(pk=campaign_id)
            assert order.binding is False and order.status == "reserved"
            assert campaign.prices_finalized_at is not None
            campaign_scoped, campaign_scoped_client = account(
                "legacy-b-campaign-only", ORDERS_MANAGE, scope=("orders", str(campaign.pk)),
            )
            with pytest.raises(PermissionDenied):
                services.confirm_offline_order(
                    request_for(campaign_scoped, campaign_scoped_client),
                    order.pk, order.revision, reason="Altbestätigung ohne Mitgliedsscope",
                )
            order.refresh_from_db()
            assert order.status == "reserved" and not Receivable.objects.filter(
                reference=order.order_number,
            ).exists()
            admin_request = request_for(admin, admin_client)
            confirmed = services.confirm_offline_order(
                admin_request, order.pk, order.revision, reason="Altbestätigung Verwaltung",
            )
            assert confirmed.status == "confirmed" and confirmed.total_cents == 2700
            assert Receivable.objects.filter(reference=order.order_number).count() == 1
            audit = OrderAudit.objects.get(order=order, action="order_confirmed")
            assert audit.details["source"] == "offline"
            assert audit.details["reason"] == "Altbestätigung Verwaltung"
            with pytest.raises(ValidationError, match="bereits bestätigt"):
                services.confirm_offline_order(
                    admin_request, order.pk, order.revision, reason="Nochmal",
                )
            assert Receivable.objects.filter(reference=order.order_number).count() == 1
            assert OrderAudit.objects.filter(order=order, action="order_confirmed").count() == 1
    finally:
        migrate(*latest)


@pytest.mark.django_db(transaction=True)
def test_orders_0002_upgrade_from_old_0001_preserves_data_and_guards_reverse():
    assert connection.vendor == "postgresql"
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    try:
        migrate(("orders", None))
        migrate(ORDERS_V1)
        assert "orders_order" in tables()
        assert "submission_digest" not in column_names("orders_order")
        actor, member, kind, receivable = seed_unrelated_data()
        old_order, submission = seed_old_0001_order(actor, member)
        migrate(ORDERS, FULFILLMENT)
        assert "submission_digest" in column_names("orders_order")
        assert "binding" in column_names("orders_order")
        assert constraint_names() >= EXPECTED_CONSTRAINTS
        definitions = constraint_definitions()
        assert "payment_due_days IS NOT NULL" in definitions["orders_campaign_due_config"]
        assert "final_unit_price_cents IS NOT NULL" in definitions["orders_campaign_product_final_price"]
        assert "unit_price_cents IS NOT NULL" in definitions["orders_item_price_pair"]
        assert "line_total_cents IS NOT NULL" in definitions["orders_item_price_pair"]
        upgraded = Order.objects.get(pk=old_order.pk)
        assert upgraded.submission_digest is None
        assert upgraded.binding is False
        assert upgraded.order_number == "SB-OLD-1" and upgraded.submission_id == submission
        draft = SimpleNamespace(
            member=upgraded.member, campaign=upgraded.campaign, source=upgraded.source, quantities={},
        )
        with pytest.raises(ValidationError, match="anderen Angaben"):
            services._replayed_order(submission, draft)
        now = timezone.now()
        with pytest.raises(IntegrityError), transaction.atomic():
            Campaign.objects.create(
                title="Ungültige Frist", description="", visibility="members", status="draft",
                price_mode="fixed", order_opens_at=now, order_closes_at=now + timedelta(days=1),
                payment_due_mode="days_after_confirmation", payment_due_on=None, payment_due_days=None,
                created_by=actor, revision=0,
            )
        with pytest.raises(RuntimeError, match="collective order data"):
            migrate(ORDERS_V1)
        migrate(FULFILLMENT)
        assert "submission_digest" in column_names("orders_order")
        Order.objects.filter(pk=upgraded.pk).delete()
        Campaign.objects.filter(pk=upgraded.campaign_id).delete()
        migrate(ORDERS_V1)
        assert "submission_digest" not in column_names("orders_order")
        old_definitions = constraint_definitions()
        assert "payment_due_days IS NOT NULL" not in old_definitions["orders_campaign_due_config"]
        assert "final_unit_price_cents IS NOT NULL" not in old_definitions["orders_campaign_product_final_price"]
        assert "unit_price_cents IS NOT NULL" not in old_definitions["orders_item_price_pair"]
        assert Member.objects.filter(pk=member.pk).exists()
        assert receivable.amount_cents == EXISTING_RECEIVABLE_CENTS
    finally:
        migrate(*latest)


@pytest.mark.django_db(transaction=True)
def test_orders_0007_upgrade_marks_legacy_shortfall_without_invented_evidence():
    assert connection.vendor == "postgresql"
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    try:
        migrate(("orders", None))
        migrate(("orders", "0006_order_item_corrections"), FULFILLMENT)
        actor, member, kind, receivable = seed_unrelated_data()
        old_apps = MigrationExecutor(connection).loader.project_state(
            ("orders", "0006_order_item_corrections"),
        ).apps
        OldCampaign = old_apps.get_model("orders", "Campaign")
        OldCampaignProduct = old_apps.get_model("orders", "CampaignProduct")
        OldOrder = old_apps.get_model("orders", "Order")
        OldOrderItem = old_apps.get_model("orders", "OrderItem")
        OldProduct = old_apps.get_model("orders", "Product")
        OldCategory = old_apps.get_model("orders", "ProductCategory")
        OldUnit = old_apps.get_model("orders", "Unit")
        OldSupplier = old_apps.get_model("orders", "Supplier")
        OldCredit = old_apps.get_model("orders", "OrderShortfallCredit")
        now = timezone.now()
        today = timezone.localdate(now)
        category = OldCategory.objects.create(name="Altgutschrift-Kategorie")
        unit = OldUnit.objects.create(name="Altgutschrift-Einheit", abbreviation="AE")
        supplier = OldSupplier.objects.create(name="Altgutschrift-Lieferant")
        product = OldProduct.objects.create(
            category=category, unit=unit, supplier=supplier, name="Altgutschrift-Produkt",
        )
        campaign = OldCampaign.objects.create(
            title="Altgutschrift-Kampagne", description="", visibility="members",
            status="closed", price_mode="fixed", order_opens_at=now - timedelta(days=2),
            order_closes_at=now - timedelta(days=1), payment_due_mode="fixed_date",
            payment_due_on=today, payment_due_days=None, prices_finalized_at=None,
            cancellation_reason="", revision=0, created_by_id=actor.pk,
        )
        row = OldCampaignProduct.objects.create(
            campaign=campaign, product=product, fixed_unit_price_cents=100,
            min_quantity=1, max_quantity=10, position=0,
        )
        order = OldOrder.objects.create(
            order_number="SB-LEGACY-CREDIT", member_id=member.pk, campaign=campaign,
            status="confirmed", pickup_status="not_ready", source="member", binding=True,
            submission_id=uuid4(), total_cents=1234, due_on=today,
            payment_receivable_id=receivable.pk, created_by_id=actor.pk,
            confirmed_by_id=actor.pk, confirmed_at=now, revision=0,
        )
        OldOrderItem.objects.create(
            order=order, campaign_product=row, product_name=product.name,
            category_name=category.name, supplier_name=supplier.name,
            unit_name=unit.name, unit_abbreviation=unit.abbreviation,
            quantity=2, unit_price_cents=100, line_total_cents=200,
        )
        adjustment = ReceivableAdjustment.objects.create(
            receivable=receivable, source="legacy-shortfall", reference="legacy-shortfall-1",
            delta_cents=-100, reason="Altgutschrift", actor=actor,
        )
        legacy_credit = OldCredit.objects.create(
            order_id=order.id, submission_id=uuid4(), reason="Altgutschrift ohne Nachweis",
            actor_id=actor.pk, positions=[{"campaign_product_id": str(row.id), "quantity": 1}],
            total_cents=100, payment_receivable_id=receivable.pk, adjustment_id=adjustment.id,
        )
        migrate(ORDERS, FULFILLMENT)
        upgrade = OrderShortfallCredit.objects.get(pk=legacy_credit.pk)
        assert upgrade.legacy_without_evidence is True
        assert upgrade.final_short_delivery_confirmed is False
        assert upgrade.short_delivery_reference == ""
        assert Order.objects.filter(pk=order.id, status="confirmed").exists()
        # New proof constraints reject a new credit without evidence.
        with pytest.raises(ValueError, match="bestätigt"):
            OrderShortfallCredit(
                order=Order.objects.get(pk=order.id), submission_id=uuid4(),
                reason="Neu ohne Nachweis", actor=actor, positions=[], total_cents=100,
                short_delivery_reference="", final_short_delivery_confirmed=False,
                legacy_without_evidence=False, payment_receivable=receivable,
                adjustment=adjustment,
            ).save()
        assert kind and receivable.amount_cents == EXISTING_RECEIVABLE_CENTS
    finally:
        migrate(*latest)


def _synthetic_order_receivable(actor, member, reference, amount_cents):
    return ledger.issue_receivable(
        member=member, source="synthetic-order-audit", reference=reference,
        amount_cents=amount_cents, description="Synthetische Audit-Forderung",
        due_on=timezone.localdate(), actor=actor,
    )


def _seed_confirmed_audit_order(
    old_apps, actor, member, campaign, row, product, category, unit, supplier, *,
    number, quantity=4, price=500,
):
    OldOrder = old_apps.get_model("orders", "Order")
    OldOrderItem = old_apps.get_model("orders", "OrderItem")
    total_cents = quantity * price
    receivable = _synthetic_order_receivable(
        actor, member, f"receivable-{number}", total_cents,
    )
    now = timezone.now()
    order = OldOrder.objects.create(
        order_number=number, member_id=member.pk, campaign_id=campaign.pk,
        status="confirmed", pickup_status="not_ready", source="member", binding=True,
        submission_id=uuid4(), total_cents=total_cents, due_on=timezone.localdate(),
        payment_receivable_id=receivable.pk, created_by_id=actor.pk,
        confirmed_by_id=actor.pk, confirmed_at=now, revision=1,
    )
    item = OldOrderItem.objects.create(
        order_id=order.pk, campaign_product_id=row.pk, product_name=product.name,
        category_name=category.name, supplier_name=supplier.name,
        unit_name=unit.name, unit_abbreviation=unit.abbreviation,
        quantity=quantity, unit_price_cents=price, line_total_cents=total_cents,
    )
    return order, item, receivable


def _seed_audit_adjustment(actor, receivable, reference, delta_cents):
    return ReceivableAdjustment.objects.create(
        receivable_id=receivable.pk, source="synthetic-order-audit",
        reference=reference, delta_cents=delta_cents,
        reason="Synthetische Forderungskorrektur", actor=actor,
    )


def _seed_legacy_amendment(
    old_apps, actor, order, item, *, reason, total_before_cents,
    total_after_cents, delta_cents, adjustment,
):
    OldAmendment = old_apps.get_model("orders", "OrderAmendment")
    OldCorrection = old_apps.get_model("orders", "OrderItemCorrection")
    with transaction.atomic():
        amendment = OldAmendment.objects.create(
            order_id=order.pk, actor_id=actor.pk, source="verwaltung", reason=reason,
            total_before_cents=total_before_cents,
            total_after_cents=total_after_cents, delta_cents=delta_cents,
            adjustment_id=adjustment.pk if adjustment is not None else None,
        )
        OldCorrection.objects.create(
            amendment_id=amendment.pk, order_item_id=item.pk,
            quantity_delta=1, before_quantity=item.quantity,
            after_quantity=item.quantity + 1,
            unit_price_cents=item.unit_price_cents,
            amount_delta_cents=item.unit_price_cents,
        )
    return amendment


def _seed_legacy_shortfall(
    old_apps, actor, order, payment_receivable, adjustment_receivable,
    *, total_cents, adjustment_delta_cents, reference,
):
    OldCredit = old_apps.get_model("orders", "OrderShortfallCredit")
    adjustment = _seed_audit_adjustment(
        actor, adjustment_receivable, f"shortfall-{reference}",
        adjustment_delta_cents,
    )
    credit = OldCredit.objects.create(
        order_id=order.pk, submission_id=uuid4(), reason="Synthetische Altgutschrift",
        actor_id=actor.pk, positions=[], total_cents=total_cents,
        short_delivery_reference=f"LS-{reference}",
        final_short_delivery_confirmed=True, legacy_without_evidence=False,
        payment_receivable_id=payment_receivable.pk, adjustment_id=adjustment.pk,
    )
    return credit, adjustment


@pytest.mark.django_db(transaction=True)
def test_audit_order_invariants_command_is_clean_without_findings():
    assert connection.vendor == "postgresql"
    out = StringIO()
    call_command("audit_order_invariants", stdout=out)
    assert json.loads(out.getvalue()) == {"ok": True, "findings": {}}


@pytest.mark.django_db(transaction=True)
def test_orders_0009_upgrade_preserves_legacy_rows_and_audit_detects_violations():
    assert connection.vendor == "postgresql"
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    marker = "SYNTHETIC-RAW-DETAIL-MUST-NOT-LEAK"
    try:
        migrate(("orders", None))
        migrate(ORDERS_0007, FULFILLMENT)
        actor, member, _kind, unrelated_receivable = seed_unrelated_data()
        (
            _order, _audit, campaign, row, product, category, unit, supplier,
        ) = seed_order_data(actor, member)
        apps_0007 = MigrationExecutor(connection).loader.project_state(ORDERS_0007).apps

        a1_order, a1_item, a1_receivable = _seed_confirmed_audit_order(
            apps_0007, actor, member, campaign, row, product, category, unit, supplier,
            number="SB-LEG-A1",
        )
        a1_adjustment = _seed_audit_adjustment(
            actor, a1_receivable, "amend-total-mismatch", 1000,
        )
        a1 = _seed_legacy_amendment(
            apps_0007, actor, a1_order, a1_item, reason=marker,
            total_before_cents=2000, total_after_cents=3000, delta_cents=1000,
            adjustment=a1_adjustment,
        )
        a2_order, a2_item, _a2_receivable = _seed_confirmed_audit_order(
            apps_0007, actor, member, campaign, row, product, category, unit, supplier,
            number="SB-LEG-A2",
        )
        a2_adjustment = _seed_audit_adjustment(
            actor, unrelated_receivable, "amend-receivable-mismatch", 500,
        )
        a2 = _seed_legacy_amendment(
            apps_0007, actor, a2_order, a2_item, reason=marker,
            total_before_cents=2000, total_after_cents=2500, delta_cents=500,
            adjustment=a2_adjustment,
        )

        migrate(ORDERS_0008)
        apps_0008 = MigrationExecutor(connection).loader.project_state(ORDERS_0008).apps

        a0_order, a0_item, a0_receivable = _seed_confirmed_audit_order(
            apps_0008, actor, member, campaign, row, product, category, unit, supplier,
            number="SB-LEG-A0",
        )
        a0_adjustment = _seed_audit_adjustment(
            actor, a0_receivable, "amend-valid", 500,
        )
        a0 = _seed_legacy_amendment(
            apps_0008, actor, a0_order, a0_item, reason="Gültige Altkorrektur",
            total_before_cents=2000, total_after_cents=2500, delta_cents=500,
            adjustment=a0_adjustment,
        )
        a3_order, a3_item, _a3_receivable = _seed_confirmed_audit_order(
            apps_0008, actor, member, campaign, row, product, category, unit, supplier,
            number="SB-LEG-A3",
        )
        a3 = _seed_legacy_amendment(
            apps_0008, actor, a3_order, a3_item, reason=marker,
            total_before_cents=2000, total_after_cents=2500, delta_cents=500,
            adjustment=None,
        )
        a4_order, a4_item, a4_receivable = _seed_confirmed_audit_order(
            apps_0008, actor, member, campaign, row, product, category, unit, supplier,
            number="SB-LEG-A4",
        )
        a4_adjustment = _seed_audit_adjustment(
            actor, a4_receivable, "amend-delta-mismatch", 100,
        )
        a4 = _seed_legacy_amendment(
            apps_0008, actor, a4_order, a4_item, reason=marker,
            total_before_cents=2000, total_after_cents=2500, delta_cents=500,
            adjustment=a4_adjustment,
        )

        s0_order, _s0_item, s0_receivable = _seed_confirmed_audit_order(
            apps_0008, actor, member, campaign, row, product, category, unit, supplier,
            number="SB-LEG-S0",
        )
        s0, s0_adjustment = _seed_legacy_shortfall(
            apps_0008, actor, s0_order, s0_receivable, s0_receivable,
            total_cents=300, adjustment_delta_cents=-300, reference="valid",
        )
        s1_order, _s1_item, _s1_receivable = _seed_confirmed_audit_order(
            apps_0008, actor, member, campaign, row, product, category, unit, supplier,
            number="SB-LEG-S1",
        )
        s1_other = _synthetic_order_receivable(
            actor, member, "shortfall-other-1", 300,
        )
        s1, _s1_adjustment = _seed_legacy_shortfall(
            apps_0008, actor, s1_order, s1_other, s1_other,
            total_cents=300, adjustment_delta_cents=-300,
            reference="order-mismatch",
        )
        s2_order, _s2_item, s2_receivable = _seed_confirmed_audit_order(
            apps_0008, actor, member, campaign, row, product, category, unit, supplier,
            number="SB-LEG-S2",
        )
        s2_other = _synthetic_order_receivable(
            actor, member, "shortfall-other-2", 300,
        )
        s2, s2_adjustment = _seed_legacy_shortfall(
            apps_0008, actor, s2_order, s2_receivable, s2_other,
            total_cents=300, adjustment_delta_cents=-300,
            reference="adjustment-mismatch",
        )
        s3_order, _s3_item, s3_receivable = _seed_confirmed_audit_order(
            apps_0008, actor, member, campaign, row, product, category, unit, supplier,
            number="SB-LEG-S3",
        )
        s3, s3_adjustment = _seed_legacy_shortfall(
            apps_0008, actor, s3_order, s3_receivable, s3_receivable,
            total_cents=300, adjustment_delta_cents=-100, reference="delta-mismatch",
        )

        migrate(ORDERS, FULFILLMENT)

        valid_amendment = OrderAmendment.objects.get(pk=a0.pk)
        assert valid_amendment.delta_cents == 500
        assert valid_amendment.adjustment_id == a0_adjustment.pk
        assert OrderItemCorrection.objects.filter(
            amendment_id=a0.pk, amount_delta_cents=500,
        ).count() == 1
        valid_credit = OrderShortfallCredit.objects.get(pk=s0.pk)
        assert valid_credit.total_cents == 300
        assert valid_credit.adjustment_id == s0_adjustment.pk
        assert valid_credit.payment_receivable_id == s0_receivable.pk

        # Existing invalid rows are preserved by the migration and never repaired.
        assert OrderAmendment.objects.get(pk=a1.pk).delta_cents == 1000
        assert OrderItemCorrection.objects.filter(amendment_id=a1.pk).count() == 1
        assert OrderAmendment.objects.get(pk=a2.pk).adjustment_id == a2_adjustment.pk
        assert OrderAmendment.objects.get(pk=a3.pk).adjustment_id is None
        assert OrderAmendment.objects.get(pk=a4.pk).adjustment_id == a4_adjustment.pk
        assert OrderShortfallCredit.objects.get(pk=s1.pk).payment_receivable_id == s1_other.pk
        assert OrderShortfallCredit.objects.get(pk=s2.pk).adjustment_id == s2_adjustment.pk
        assert OrderShortfallCredit.objects.get(pk=s3.pk).adjustment_id == s3_adjustment.pk

        expected = {
            "amendment_total_delta_mismatch": {
                "count": 1, "sample_ids": [str(a1.pk)],
            },
            "amendment_missing_adjustment": {
                "count": 1, "sample_ids": [str(a3.pk)],
            },
            "amendment_adjustment_receivable_mismatch": {
                "count": 1, "sample_ids": [str(a2.pk)],
            },
            "amendment_adjustment_delta_mismatch": {
                "count": 1, "sample_ids": [str(a4.pk)],
            },
            "shortfall_order_receivable_mismatch": {
                "count": 1, "sample_ids": [str(s1.pk)],
            },
            "shortfall_adjustment_receivable_mismatch": {
                "count": 1, "sample_ids": [str(s2.pk)],
            },
            "shortfall_adjustment_delta_mismatch": {
                "count": 1, "sample_ids": [str(s3.pk)],
            },
        }
        assert invariants.scan() == expected
        out = StringIO()
        with CaptureQueriesContext(connection) as queries:
            with pytest.raises(CommandError):
                call_command("audit_order_invariants", stdout=out)
        assert json.loads(out.getvalue()) == {"ok": False, "findings": expected}
        assert marker not in out.getvalue()
        assert "SB-LEG-A1" not in out.getvalue()
        statements = [query["sql"].lstrip().upper() for query in queries.captured_queries]
        assert statements
        assert not any(
            sql.startswith((
                "INSERT ", "UPDATE ", "DELETE ", "ALTER ", "DROP ", "CREATE ", "TRUNCATE ",
            ))
            for sql in statements
        )
        assert OrderAmendment.objects.filter(pk=a1.pk, delta_cents=1000).exists()
        assert OrderShortfallCredit.objects.filter(pk=s3.pk, total_cents=300).exists()
    finally:
        migrate(*latest)
