"""Rehearse the #53-#57 orders migration on isolated PostgreSQL with data and reverse guard."""
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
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
from orders import services
from orders.models import (
    Campaign,
    CampaignProduct,
    Order,
    OrderAudit,
    OrderExportRun,
    OrderItem,
    OrderShortfallCredit,
    Product,
    ProductCategory,
    Supplier,
    Unit,
)
from payments import ledger
from payments.models import Receivable, ReceivableAdjustment

ORDERS_V1 = ("orders", "0001_initial")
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
