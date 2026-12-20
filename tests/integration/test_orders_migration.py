"""Rehearse the #53-#57 orders migration on isolated PostgreSQL with data and reverse guard."""
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from accounts.models import User
from members.models import Member, Membership, MembershipStatusPeriod, MembershipType
from orders import services
from orders.models import (
    Campaign,
    CampaignProduct,
    Order,
    OrderAudit,
    OrderExportRun,
    OrderItem,
    Product,
    ProductCategory,
    Supplier,
    Unit,
)
from payments import ledger

ORDERS_V1 = ("orders", "0001_initial")
ORDERS = ("orders", "0002_submission_digest_constraints")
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
        assert constraint_names() >= EXPECTED_CONSTRAINTS
        assert Member.objects.filter(pk=member.pk).exists()
        assert Receivable.objects.filter(pk=receivable.pk, amount_cents=EXISTING_RECEIVABLE_CENTS).exists()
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
        assert constraint_names() >= EXPECTED_CONSTRAINTS
        definitions = constraint_definitions()
        assert "payment_due_days IS NOT NULL" in definitions["orders_campaign_due_config"]
        assert "final_unit_price_cents IS NOT NULL" in definitions["orders_campaign_product_final_price"]
        assert "unit_price_cents IS NOT NULL" in definitions["orders_item_price_pair"]
        assert "line_total_cents IS NOT NULL" in definitions["orders_item_price_pair"]
        upgraded = Order.objects.get(pk=old_order.pk)
        assert upgraded.submission_digest is None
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
