"""Regression tests for the sixth independent review round on B05 collective orders."""
from http import HTTPStatus
from uuid import uuid4

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction
from django.urls import reverse
from django.utils import timezone

from accounts.permissions import PermissionCode
from orders import services
from orders.models import (
    CampaignProduct,
    Order,
    OrderAmendment,
    OrderItem,
    OrderItemCorrection,
    allow_pending_amendment,
)
from payments.models import ReceivableAdjustment

from .helpers import account
from .orders_helpers import (
    MEMBERS_MANAGE,
    MEMBERS_READ,
    ORDERS_MANAGE,
    amendment_preview_token,
    approve_orders,
    make_campaign,
    make_member,
    order_preview_token,
    request_for,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]


def _admin(name="orders-sixth-admin"):
    manager, client = account(
        name, ORDERS_MANAGE, MEMBERS_READ, MEMBERS_MANAGE, PermissionCode.PAYMENTS_MANAGE,
    )
    approve_orders("ORDINARY", True, actor=manager)
    return manager, client, request_for(manager, client)


def _variable_campaign(manager, client, title, *, mixed=False):
    member_user, member, member_client = make_member(f"{title.lower().replace(' ', '-')}-member")
    campaign = make_campaign(
        manager, client, title=title, price_mode="variable",
        tiers=((1, 1000),), max_quantity=20, suffix=f"-{title[:10]}",
    )
    row = CampaignProduct.objects.get(campaign=campaign)
    binding = services.create_own_order(
        request_for(member_user, member_client), campaign.pk, {str(row.pk): 1},
        submission_id=uuid4(),
        preview_token=order_preview_token(campaign, member, {str(row.pk): 1}),
    )
    legacy = None
    if mixed:
        legacy = Order.objects.create(
            order_number=f"SB-LEGACY-{title[:8]}", member=member, campaign=campaign,
            status="reserved", pickup_status="not_ready", source="member", binding=False,
            created_by=manager, revision=0,
        )
        OrderItem.objects.create(
            order=legacy, campaign_product=row, product_name=row.product.name,
            category_name=row.product.category.name, supplier_name=row.product.supplier.name,
            unit_name=row.product.unit.name, unit_abbreviation=row.product.unit.abbreviation,
            quantity=1,
        )
    campaign.refresh_from_db()
    services.close_campaign(request_for(manager, client), campaign.pk, campaign.revision)
    campaign.refresh_from_db()
    return campaign, row, binding, legacy


def test_csv_finalization_preview_requires_member_scope_and_blocks_mixed_orders(local_cms):
    manager, client, admin_request = _admin("orders-sixth-csv-scope")
    campaign, row, binding, _legacy = _variable_campaign(
        manager, client, "CSV Scope",
    )
    campaign_only, campaign_only_client = account(
        "orders-sixth-csv-campaign-only", ORDERS_MANAGE,
        scope=("orders", str(campaign.pk)),
    )
    campaign_only_request = request_for(campaign_only, campaign_only_client)
    with pytest.raises(PermissionDenied):
        services.finalization_preview_csv(
            campaign_only_request, campaign.pk, campaign.revision,
        )
    url = reverse(
        "orders_admin:campaign_finalization_preview", kwargs={"campaign_id": campaign.pk},
    )
    denied = campaign_only_client.get(url, {
        "expected": campaign.revision, "format": "csv",
    })
    assert denied.status_code == HTTPStatus.FORBIDDEN
    assert binding.order_number.encode() not in denied.content

    mixed_campaign, _mixed_row, mixed_binding, legacy = _variable_campaign(
        manager, client, "CSV Misch", mixed=True,
    )
    with pytest.raises(ValidationError, match="Altreservierungen"):
        services.finalization_preview_csv(
            admin_request, mixed_campaign.pk, mixed_campaign.revision,
        )
    mixed_url = reverse(
        "orders_admin:campaign_finalization_preview",
        kwargs={"campaign_id": mixed_campaign.pk},
    )
    rejected = client.get(mixed_url, {
        "expected": mixed_campaign.revision, "format": "csv",
    })
    assert rejected.status_code == HTTPStatus.BAD_REQUEST
    assert b"Altreservierungen" in rejected.content
    assert mixed_binding.order_number.encode() not in rejected.content
    assert legacy.order_number.encode() not in rejected.content

    valid_data = services.finalization_preview_csv(
        admin_request, campaign.pk, campaign.revision,
    )
    assert valid_data["row_count"] == 1
    assert binding.order_number in valid_data["csv_content"].decode("utf-8-sig")
    assert row and legacy


def test_amendment_nonzero_delta_requires_linked_adjustment(local_cms):
    manager, client, admin_request = _admin("orders-sixth-delta")
    member_user, _member, member_client = make_member("orders-sixth-delta-member")
    campaign = make_campaign(
        manager, client, title="Delta Pflicht", fixed_price_cents=500,
        max_quantity=20, suffix="-delta",
    )
    row = CampaignProduct.objects.get(campaign=campaign)
    order = services.create_own_order(
        request_for(member_user, member_client), campaign.pk, {str(row.pk): 4},
        submission_id=uuid4(),
    )
    item = order.items.get()
    with pytest.raises(ValueError, match="Forderungskorrektur"):
        with transaction.atomic():
            OrderAmendment.objects.create(
                order=order, actor=manager, source="verwaltung", reason="Ohne Ledger",
                total_before_cents=order.total_cents,
                total_after_cents=order.total_cents + 500, delta_cents=500,
            )
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            OrderAmendment.objects.bulk_create([OrderAmendment(
                order=order, actor=manager, source="verwaltung", reason="Ohne Ledger",
                total_before_cents=order.total_cents,
                total_after_cents=order.total_cents + 500, delta_cents=500,
            )])
    # DB deferred trigger rejects the same delta without adjustment.
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            amendment_id = uuid4()
            with connection.cursor() as cursor:
                cursor.execute(
                    "INSERT INTO orders_orderamendment "
                    "(id, order_id, actor_id, source, reason, total_before_cents, "
                    " total_after_cents, delta_cents, adjustment_id, created_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    [amendment_id, order.pk, manager.pk, "verwaltung", "DB ohne Ledger",
                     order.total_cents, order.total_cents + 500, 500, None,
                     timezone.now()],
                )
            with allow_pending_amendment(amendment_id):
                OrderItemCorrection.objects.create(
                    amendment_id=amendment_id, order_item=item, quantity_delta=1,
                    before_quantity=4, after_quantity=5, unit_price_cents=500,
                    amount_delta_cents=500,
                )
            with connection.cursor() as cursor:
                cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    # Delta 0 without adjustment stays valid.
    zero = OrderAmendment.objects.create(
        order=order, actor=manager, source="verwaltung", reason="Delta null",
        total_before_cents=order.total_cents, total_after_cents=order.total_cents,
        delta_cents=0,
    )
    assert zero.adjustment_id is None
    # Delta !=0 with matching adjustment remains valid via the service path.
    quantities = {str(row.pk): 5}
    services.update_offline_order(
        admin_request, order.pk, order.revision, quantities, reason="Mit Ledger",
        preview_token=amendment_preview_token(
            admin_request, order, quantities, admin=True,
        ),
    )
    adjustment = ReceivableAdjustment.objects.get(
        receivable=order.payment_receivable, source="orders:amend",
    )
    service_amendment = OrderAmendment.objects.exclude(pk=zero.pk).get(order=order)
    assert service_amendment.delta_cents == 500
    assert service_amendment.adjustment_id == adjustment.pk
    assert adjustment.delta_cents == service_amendment.delta_cents
