"""Regression tests for independent OpenAI Sol review findings (#53-#57)."""
from datetime import date, datetime, timedelta
from http import HTTPStatus
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from orders import selectors, services
from orders.models import Campaign, CampaignProduct, Order, OrderAudit, OrderItem
from website import news_projection, richtext

from .helpers import account, rich_document
from .orders_helpers import (
    MEMBERS_MANAGE,
    MEMBERS_READ,
    ORDERS_MANAGE,
    amendment_preview_token,
    approve_orders,
    make_campaign,
    make_catalog,
    make_member,
    order_preview_token,
    request_for,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]

PARTIAL_ITEM_PRICE_CENTS = 100
EXPECTED_HISTORY_ROWS = 2
EDITED_QUANTITY = 3


def _manager():
    return account("sol-orders-manager", ORDERS_MANAGE, MEMBERS_READ, MEMBERS_MANAGE)


def _post_member_order(client, campaign, row, submission, quantity="2", preview_token=""):
    return client.post(
        reverse("orders:campaign_detail", kwargs={"campaign_id": campaign.pk}),
        {
            "action": "order", "submission_id": str(submission),
            f"qty_{row.pk.hex}": quantity, "preview_token": preview_token,
        },
    )


def _failed_create(model, **values):
    with pytest.raises(IntegrityError), transaction.atomic():
        model.objects.create(**values)


def _reserved_order(actor, member, campaign, number):
    return Order.objects.create(
        order_number=number, member=member, campaign=campaign, status="reserved",
        source="member", created_by=actor, revision=0,
    )


def test_incomplete_tier_and_exponent_prices_are_validation_errors(local_cms):
    manager, client = account("sol-price", ORDERS_MANAGE)
    _, _, _, product_a = make_catalog(manager, client, suffix="-price-a")
    _, _, _, product_b = make_catalog(manager, client, suffix="-price-b")
    _, _, _, product_c = make_catalog(manager, client, suffix="-price-c")
    variable = make_campaign(
        manager, client, title="Staffelvalidierung", product=product_a, price_mode="variable",
        tiers=((1, 1250),), publish=False,
    )
    variable.refresh_from_db()
    variable_url = reverse("orders_admin:campaign_product_create", kwargs={"campaign_id": variable.pk})
    variable_payload = {
        "product": str(product_b.pk), "fixed_price": "", "min_quantity": "1",
        "max_quantity": "", "position": "0", "expected": variable.revision,
    }
    for bad_tiers in ("1; 12,50\n5;", "1; 12,50\n;", "1; 1e2", "1; 1e-2"):
        response = client.post(variable_url, {**variable_payload, "tiers": bad_tiers})
        assert response.status_code == HTTPStatus.BAD_REQUEST
        assert response.context["form"].errors
    assert CampaignProduct.objects.filter(campaign=variable).count() == 1
    fixed = make_campaign(
        manager, client, title="Exponentialpreis", product=product_b, price_mode="fixed",
        publish=False,
    )
    fixed.refresh_from_db()
    fixed_url = reverse("orders_admin:campaign_product_create", kwargs={"campaign_id": fixed.pk})
    fixed_payload = {
        "product": str(product_c.pk), "tiers": "", "min_quantity": "1",
        "max_quantity": "", "position": "0", "expected": fixed.revision,
    }
    for bad_price in ("1e2", "1e-2"):
        response = client.post(fixed_url, {**fixed_payload, "fixed_price": bad_price})
        assert response.status_code == HTTPStatus.BAD_REQUEST
        assert response.context["form"].errors
    assert CampaignProduct.objects.filter(campaign=fixed).count() == 1


def test_campaign_form_renders_iso_dates_for_html_date_inputs(local_cms):
    manager, client = account("sol-dates", ORDERS_MANAGE)
    berlin = ZoneInfo("Europe/Berlin")
    campaign = services.create_campaign(request_for(manager, client), {
        "title": "Datumsformat", "description": "", "visibility": "members", "price_mode": "fixed",
        "order_opens_at": datetime(2027, 1, 2, 9, 0, tzinfo=berlin),
        "order_closes_at": datetime(2027, 1, 5, 18, 30, tzinfo=berlin),
        "payment_due_mode": "fixed_date", "payment_due_on": date(2027, 2, 3), "payment_due_days": None,
    })
    response = client.get(reverse("orders_admin:campaign_edit", kwargs={"campaign_id": campaign.pk}))
    assert response.status_code == HTTPStatus.OK
    content = response.content
    for value in ("2027-01-02", "2027-01-05", "2027-02-03"):
        assert f'value="{value}"'.encode() in content
    assert b'value="02.01.2027"' not in content
    form = response.context["form"]
    assert 'value="2027-01-02"' in str(form["opens_date"])
    assert 'value="2027-01-05"' in str(form["closes_date"])
    assert 'value="2027-02-03"' in str(form["payment_due_on"])


def test_aggregation_uses_order_item_snapshot_dimensions(local_cms):
    manager, client = _manager()
    approve_orders("ORDINARY", True, actor=manager)
    user_a, _, client_a = make_member("sol-agg-a")
    user_b, _, client_b = make_member("sol-agg-b")
    category, unit, supplier, product = make_catalog(manager, client, suffix="-history")
    old_product, old_supplier, old_unit = product.name, supplier.name, unit.name
    campaign = make_campaign(
        manager, client, title="Historie", product=product, fixed_price_cents=500, suffix="-history",
    )
    row = CampaignProduct.objects.get(campaign=campaign)
    services.create_own_order(
        request_for(user_a, client_a), campaign.pk, {str(row.pk): 1}, submission_id=uuid4(),
    )
    request = request_for(manager, client)
    new_category, new_unit, new_supplier, new_product = make_catalog(manager, client, suffix="-history-new")
    services.update_catalog(request, "supplier", supplier.pk, 0, {
        "name": "Neuer Lieferant", "note": "", "is_active": True,
    })
    services.update_catalog(request, "unit", unit.pk, 0, {
        "name": "Neue Einheit", "abbreviation": "NE", "is_active": True,
    })
    services.update_catalog(request, "product", product.pk, 0, {
        "name": "Neues Produkt", "description": "", "category": category,
        "unit": unit, "supplier": supplier, "is_active": True,
    })
    services.create_own_order(
        request_for(user_b, client_b), campaign.pk, {str(row.pk): 2}, submission_id=uuid4(),
    )
    projection = selectors.aggregation_rows(request)
    rows = [row for row in projection["rows"] if row["campaign"].pk == campaign.pk]
    assert len(rows) == EXPECTED_HISTORY_ROWS
    by_name = {row["product_name"]: row for row in rows}
    old_row, new_row = by_name[old_product], by_name["Neues Produkt"]
    assert (old_row["supplier"].name, old_row["unit"].name, old_row["confirmed"]) == (
        old_supplier, old_unit, 1,
    )
    assert (new_row["supplier"].name, new_row["unit"].name, new_row["confirmed"]) == (
        "Neuer Lieferant", "Neue Einheit", 2,
    )
    response = client.post(reverse("orders_admin:aggregation_export"), {"campaign": str(campaign.pk)})
    assert response.status_code == HTTPStatus.OK
    for label in (old_product, old_supplier, old_unit, "Neues Produkt", "Neuer Lieferant", "Neue Einheit"):
        assert label.encode() in response.content
    assert new_category.name and new_unit.name and new_supplier.name and new_product.name


def test_submission_replay_uses_original_payload_after_reservation_edit(local_cms):
    manager, client = _manager()
    approve_orders("ORDINARY", True, actor=manager)
    user, member, member_client = make_member("sol-replay-edit")
    _, _, _, product = make_catalog(manager, client, suffix="-replay-edit")
    campaign = make_campaign(
        manager, client, title="Replay Original", product=product, price_mode="variable",
        tiers=((1, 500),),
    )
    row = CampaignProduct.objects.get(campaign=campaign)
    submission = uuid4()
    original = services.create_own_order(
        request_for(user, member_client), campaign.pk, {str(row.pk): 2}, submission_id=submission,
        preview_token=order_preview_token(campaign, member, {str(row.pk): 2}),
    )
    edit_quantities = {str(row.pk): 3}
    services.update_own_order(
        request_for(user, member_client), original.pk, 0, edit_quantities, reason="Geändert",
        preview_token=amendment_preview_token(
            request_for(user, member_client), original, edit_quantities,
        ),
    )
    replay = services.create_own_order(
        request_for(user, member_client), campaign.pk, {str(row.pk): "2"}, submission_id=submission,
    )
    assert replay.pk == original.pk
    assert OrderItem.objects.get(order=original).quantity == EDITED_QUANTITY
    with pytest.raises(ValidationError, match="anderen Angaben"):
        services.create_own_order(
            request_for(user, member_client), campaign.pk, {str(row.pk): 3}, submission_id=submission,
        )
    assert Order.objects.count() == 1
    with pytest.raises(ValueError, match="Vorgangsbindung"):
        Order.objects.filter(pk=original.pk).update(submission_digest="changed")
    original.submission_digest = "changed"
    with pytest.raises(ValueError, match="Vorgangsbindung"):
        original.save()
    original.refresh_from_db()


def test_http_member_replay_after_close_cancel_and_eligibility_change(local_cms):
    manager, client = _manager()
    approve_orders("ORDINARY", True, actor=manager)
    user, member, member_client = make_member("sol-http-replay")
    _, _, _, product = make_catalog(manager, client, suffix="-http-replay")
    campaign = make_campaign(
        manager, client, title="HTTP Replay", product=product, price_mode="variable",
        tiers=((1, 500),),
    )
    row = CampaignProduct.objects.get(campaign=campaign)
    submission = uuid4()
    created = _post_member_order(
        member_client, campaign, row, submission,
        preview_token=order_preview_token(campaign, member, {str(row.pk): 2}),
    )
    assert created.status_code == HTTPStatus.FOUND
    order = Order.objects.get()
    expected_url = reverse("orders:order_detail", kwargs={"order_id": order.pk})
    assert created.url == expected_url
    manager_request = request_for(manager, client)
    campaign.refresh_from_db()
    services.close_campaign(manager_request, campaign.pk, campaign.revision)
    assert _post_member_order(member_client, campaign, row, submission).url == expected_url
    order.refresh_from_db()
    services.cancel_offline_order(manager_request, order.pk, order.revision, "Storno Verwaltung")
    assert _post_member_order(member_client, campaign, row, submission).url == expected_url
    approve_orders("ORDINARY", False, actor=manager)
    replay = _post_member_order(member_client, campaign, row, submission)
    assert replay.status_code == HTTPStatus.FOUND and replay.url == expected_url
    assert Order.objects.count() == 1
    assert OrderAudit.objects.filter(action="order_created").count() == 1
    assert user.is_active


def test_http_member_replay_after_deadline_and_order_storno(local_cms):
    manager, client = _manager()
    approve_orders("ORDINARY", True, actor=manager)
    _, member, member_client = make_member("sol-http-deadline")
    _, _, _, product = make_catalog(manager, client, suffix="-http-deadline")
    campaign = make_campaign(
        manager, client, title="HTTP Frist", product=product, price_mode="variable",
        tiers=((1, 500),),
    )
    row = CampaignProduct.objects.get(campaign=campaign)
    submission = uuid4()
    created = _post_member_order(
        member_client, campaign, row, submission,
        preview_token=order_preview_token(campaign, member, {str(row.pk): 2}),
    )
    assert created.status_code == HTTPStatus.FOUND
    order = Order.objects.get()
    expected_url = reverse("orders:order_detail", kwargs={"order_id": order.pk})
    Campaign.objects.filter(pk=campaign.pk).update(
        order_closes_at=timezone.now() - timedelta(minutes=1),
    )
    assert _post_member_order(member_client, campaign, row, submission).url == expected_url
    services.cancel_offline_order(request_for(manager, client), order.pk, 0, "Storno Verwaltung")
    replay = _post_member_order(member_client, campaign, row, submission)
    assert replay.status_code == HTTPStatus.FOUND and replay.url == expected_url
    assert Order.objects.count() == 1


def test_http_offline_replay_after_close_deadline_eligibility_and_edit(local_cms):
    manager, client = _manager()
    approve_orders("ORDINARY", True, actor=manager)
    member = make_member("sol-offline-replay", online=False)[1]
    _, _, _, product = make_catalog(manager, client, suffix="-offline-replay")
    campaign = make_campaign(
        manager, client, title="Offline Replay", product=product, price_mode="variable",
        tiers=((1, 500),),
    )
    row = CampaignProduct.objects.get(campaign=campaign)
    submission = uuid4()
    url = reverse("orders_admin:order_create")
    url = f"{url}?campaign={campaign.pk}&member={member.pk}"
    payload = {
        "action": "order", "submission_id": str(submission),
        f"qty_{row.pk.hex}": "2", "reason": "Synthetisch offline",
        "preview_token": order_preview_token(campaign, member, {str(row.pk): 2}, source="offline"),
    }
    created = client.post(url, payload)
    assert created.status_code == HTTPStatus.FOUND
    order = Order.objects.get()
    expected_url = reverse("orders_admin:order_detail", kwargs={"order_id": order.pk})
    assert created.url == expected_url
    manager_request = request_for(manager, client)
    correction_quantities = {str(row.pk): 3}
    services.update_offline_order(
        manager_request, order.pk, 0, correction_quantities, reason="Korrektur",
        preview_token=amendment_preview_token(
            manager_request, order, correction_quantities, admin=True,
        ),
    )
    assert client.post(url, payload).url == expected_url
    Campaign.objects.filter(pk=campaign.pk).update(
        order_closes_at=timezone.now() - timedelta(minutes=1),
    )
    assert client.post(url, payload).url == expected_url
    campaign.refresh_from_db()
    services.close_campaign(manager_request, campaign.pk, campaign.revision)
    assert client.post(url, payload).url == expected_url
    order.refresh_from_db()
    services.cancel_offline_order(manager_request, order.pk, order.revision, "Storno Verwaltung")
    assert client.post(url, payload).url == expected_url
    approve_orders("ORDINARY", False, actor=manager)
    replay = client.post(url, payload)
    assert replay.status_code == HTTPStatus.FOUND and replay.url == expected_url
    assert Order.objects.count() == 1
    assert OrderItem.objects.get(order=order).quantity == EDITED_QUANTITY


def test_order_item_creation_on_confirmed_order_is_blocked(local_cms):
    manager, client = _manager()
    approve_orders("ORDINARY", True, actor=manager)
    user, _, member_client = make_member("sol-item-guard")
    campaign = make_campaign(manager, client, title="Item Guard", fixed_price_cents=500)
    row = CampaignProduct.objects.get(campaign=campaign)
    order = services.create_own_order(
        request_for(user, member_client), campaign.pk, {str(row.pk): 1}, submission_id=uuid4(),
    )
    values = {
        "campaign_product": row, "product_name": "Zusatz", "category_name": "Kategorie",
        "supplier_name": "Lieferant", "unit_name": "Einheit", "quantity": 1,
    }
    with pytest.raises(ValueError, match="unveränderlich"):
        OrderItem.objects.create(order=order, **values)
    with pytest.raises(ValueError, match="unveränderlich"):
        order.items.create(**values)
    with pytest.raises(ValueError, match="unveränderlich"):
        OrderItem.objects.bulk_create([OrderItem(order=order, **values)])
    assert OrderItem.objects.filter(order=order).count() == 1


def test_check_constraints_reject_invalid_null_pairs_and_accept_valid_pairs(local_cms):
    manager, client = _manager()
    actor = manager
    now = timezone.now()
    base = {
        "title": "DB Prüfung", "visibility": "members", "status": "draft", "price_mode": "fixed",
        "order_opens_at": now, "order_closes_at": now + timedelta(days=1), "created_by": actor,
        "revision": 0, "description": "",
    }
    _failed_create(
        Campaign, **base, payment_due_mode="days_after_confirmation",
        payment_due_on=None, payment_due_days=None,
    )
    valid_fixed = Campaign.objects.create(
        **base, payment_due_mode="fixed_date", payment_due_on=timezone.localdate(),
        payment_due_days=None,
    )
    valid_days = Campaign.objects.create(
        **{**base, "title": "DB Tage"}, payment_due_mode="days_after_confirmation",
        payment_due_on=None, payment_due_days=7,
    )
    _, _, _, product_a = make_catalog(manager, client, suffix="-db-a")
    _, _, _, product_b = make_catalog(manager, client, suffix="-db-b")
    campaign = services.create_campaign(request_for(manager, client), {
        **base, "title": "DB Produktfinal",
        "payment_due_mode": "fixed_date", "payment_due_on": timezone.localdate(), "payment_due_days": None,
    })
    _failed_create(
        CampaignProduct, campaign=campaign, product=product_a, min_quantity=1, position=0,
        final_unit_price_cents=None, final_total_quantity=5,
    )
    _failed_create(
        CampaignProduct, campaign=campaign, product=product_a, min_quantity=1, position=0,
        final_unit_price_cents=500, final_total_quantity=None,
    )
    row = CampaignProduct.objects.create(campaign=campaign, product=product_a, min_quantity=1, position=0)
    finalized = CampaignProduct.objects.create(
        campaign=campaign, product=product_b, min_quantity=1, position=1,
        final_unit_price_cents=500, final_total_quantity=5,
    )
    member = make_member("sol-db-member")[1]
    item_variants = (
        (None, PARTIAL_ITEM_PRICE_CENTS, IntegrityError),
        (PARTIAL_ITEM_PRICE_CENTS, None, IntegrityError),
        (None, None, None),
        (PARTIAL_ITEM_PRICE_CENTS, PARTIAL_ITEM_PRICE_CENTS, None),
    )
    for index, (unit_price, line_total, error) in enumerate(item_variants):
        order = _reserved_order(actor, member, campaign, f"SB-DB-{index}")
        kwargs = {
            "order": order, "campaign_product": row, "product_name": "DB",
            "category_name": "DB", "supplier_name": "DB", "unit_name": "DB", "quantity": 1,
            "unit_price_cents": unit_price, "line_total_cents": line_total,
        }
        if error is None:
            assert OrderItem.objects.create(**kwargs).pk is not None
        else:
            with pytest.raises(error), transaction.atomic():
                OrderItem.objects.create(**kwargs)
    assert valid_fixed.pk and valid_days.pk and finalized.pk


def test_campaign_link_render_queries_are_batched_and_respect_revocation(local_cms):
    manager, client = _manager()
    approve_orders("ORDINARY", True, actor=manager)
    user, _, member_client = make_member("sol-link-batch")
    _, _, _, product = make_catalog(manager, client, suffix="-link-batch")
    campaigns = [
        make_campaign(manager, client, title=f"Link {index}", product=product, fixed_price_cents=500)
        for index in range(10)
    ]
    request_one = request_for(user, member_client, method="get")
    request_ten = request_for(user, member_client, method="get")
    one_doc = rich_document({"type": "paragraph", "content": [
        {"type": "clubLink", "attrs": {
            "target": f"campaign:{campaigns[0].pk}", "label": "Link 0", "button": False,
        }},
    ]})
    ten_doc = rich_document({"type": "paragraph", "content": [
        {"type": "clubLink", "attrs": {
            "target": f"campaign:{campaign.pk}", "label": f"Link {index}", "button": False,
        }}
        for index, campaign in enumerate(campaigns)
    ]})
    with CaptureQueriesContext(connection) as one_queries:
        one_html = richtext.render_document(one_doc, request=request_one, source_audience="internal")
    with CaptureQueriesContext(connection) as ten_queries:
        ten_html = richtext.render_document(ten_doc, request=request_ten, source_audience="internal")
    assert len(ten_queries) == len(one_queries)
    assert reverse("orders:campaign_detail", kwargs={"campaign_id": campaigns[0].pk}) in one_html
    for campaign in campaigns:
        assert reverse("orders:campaign_detail", kwargs={"campaign_id": campaign.pk}) in ten_html
    approve_orders("ORDINARY", False, actor=manager)
    revoked = richtext.render_document(ten_doc, request=request_ten, source_audience="internal")
    assert "Link nicht verf" in revoked
    assert reverse("orders:campaign_detail", kwargs={"campaign_id": campaigns[0].pk}) not in revoked


def test_news_projection_validation_version_bumped():
    assert news_projection.VALIDATION_VERSION == "v3:"
