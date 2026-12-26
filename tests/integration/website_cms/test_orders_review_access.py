"""Regression tests for dependent Flash-Max review findings (#53-#57)."""
from datetime import timedelta
from http import HTTPStatus
from uuid import uuid4

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from accounts.models import DirectPermissionGrant
from accounts.permissions import PermissionCode
from orders import links, services
from orders.models import Campaign, CampaignProduct, Order, OrderItem
from website import cms_views

from .helpers import (
    EDIT_CONTENT,
    PUBLISH_CONTENT,
    account,
    create_news,
    publish,
    rich_document,
)
from .orders_helpers import (
    MEMBERS_MANAGE,
    MEMBERS_READ,
    ORDERS_MANAGE,
    approve_orders,
    finalization_preview_token,
    make_campaign,
    make_catalog,
    make_member,
    make_member_for_existing_user,
    order_preview_token,
    request_for,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]

EXPECTED_TIERS = [(1, 1250), (5, 1000)]
EXPECTED_TWO_PRODUCTS = 2


def _campaign_with_two_orders(manager, client):
    approve_orders("ORDINARY", True, actor=manager)
    user_a, member_a, client_a = make_member("orders-review-scope-a")
    user_b, member_b, client_b = make_member("orders-review-scope-b")
    campaign = make_campaign(manager, client, title="Audit Kampagne", fixed_price_cents=500)
    row = CampaignProduct.objects.get(campaign=campaign)
    order_a = services.create_own_order(
        request_for(user_a, client_a), campaign.pk, {str(row.pk): 1}, submission_id=uuid4(),
    )
    order_b = services.create_own_order(
        request_for(user_b, client_b), campaign.pk, {str(row.pk): 2}, submission_id=uuid4(),
    )
    return campaign, (user_a, member_a, client_a, order_a), (user_b, member_b, client_b, order_b)


def _assert_audit_has_no_order(entries, order, member):
    rendered = str(entries)
    assert order.order_number not in rendered
    assert member.member_number not in rendered
    assert member.display_name not in rendered
    assert all(entry["target_number"] != order.order_number for entry in entries)


def _assert_order_model_protection(order, item):
    with pytest.raises(ValueError, match="unveränderlich"):
        Order.objects.filter(pk=order.pk).update(total_cents=1)
    with pytest.raises(ValueError, match="unveränderlich"):
        Order.objects.filter(pk=order.pk).delete()
    with pytest.raises(ValueError, match="unveränderlich"):
        order.delete()
    order.total_cents = 1
    with pytest.raises(ValueError, match="unveränderlich"):
        order.save()
    with pytest.raises(ValueError, match="unveränderlich"):
        Order.objects.bulk_update([order], ["total_cents"])
    order.refresh_from_db()
    with pytest.raises(ValueError, match="unveränderlich"):
        item.delete()
    with pytest.raises(ValueError, match="unveränderlich"):
        OrderItem.objects.filter(pk=item.pk).update(quantity=99)
    with pytest.raises(ValueError, match="unveränderlich"):
        OrderItem.objects.filter(order=order).delete()
    item.quantity = 99
    with pytest.raises(ValueError, match="unveränderlich"):
        item.save()
    with pytest.raises(ValueError, match="unveränderlich"):
        OrderItem.objects.bulk_update([item], ["quantity"])


def _assert_campaign_product_final_protection(row):
    with pytest.raises(ValueError, match="unveränderlich"):
        CampaignProduct.objects.filter(pk=row.pk).update(final_unit_price_cents=1)
    with pytest.raises(ValueError, match="unveränderlich"):
        CampaignProduct.objects.filter(pk=row.pk).delete()
    with pytest.raises(ValueError, match="unveränderlich"):
        row.delete()
    row.final_unit_price_cents = 1
    with pytest.raises(ValueError, match="unveränderlich"):
        row.save()
    with pytest.raises(ValueError, match="unveränderlich"):
        CampaignProduct.objects.bulk_update([row], ["final_unit_price_cents"])
    row.refresh_from_db()
    row.final_total_quantity = 99
    with pytest.raises(ValueError, match="unveränderlich"):
        row.save()


def _two_product_board_campaign(manager, client):
    request = request_for(manager, client)
    _, _, _, product_a = make_catalog(manager, client, suffix="-board-a")
    _, _, _, product_b = make_catalog(manager, client, suffix="-board-b")
    now = timezone.now()
    campaign = services.create_campaign(request, {
        "title": "Board Geheim", "description": "Nicht für Mitglieder", "visibility": "board",
        "price_mode": "fixed", "order_opens_at": now - timedelta(hours=1),
        "order_closes_at": now + timedelta(days=2), "payment_due_mode": "days_after_confirmation",
        "payment_due_on": None, "payment_due_days": 7,
    })
    services.add_campaign_product(request, campaign.pk, 0, {
        "product": product_a, "fixed_unit_price_cents": 400, "min_quantity": 1,
        "max_quantity": None, "position": 0, "tiers": [],
    })
    campaign.refresh_from_db()
    services.add_campaign_product(request, campaign.pk, campaign.revision, {
        "product": product_b, "fixed_unit_price_cents": 777, "min_quantity": 1,
        "max_quantity": None, "position": 1, "tiers": [],
    })
    campaign.refresh_from_db()
    services.publish_campaign(request, campaign.pk, campaign.revision)
    campaign.refresh_from_db()
    return campaign, product_a, product_b


def test_campaign_audit_and_order_count_respect_member_scope(local_cms):
    manager, client = account("orders-review-scope-manager", ORDERS_MANAGE, MEMBERS_READ, MEMBERS_MANAGE)
    campaign, (_, member_a, _, order_a), (_, member_b, _, order_b) = _campaign_with_two_orders(manager, client)
    campaign_scoped, campaign_scoped_client = account(
        "orders-review-campaign-only", ORDERS_MANAGE, scope=("orders", str(campaign.pk)),
    )
    response = campaign_scoped_client.get(
        reverse("orders_admin:campaign_detail", kwargs={"campaign_id": campaign.pk}),
    )
    assert response.status_code == HTTPStatus.OK
    assert response.context["has_member_scope"] is False
    assert response.context["orders_count"] is None
    assert b"Bestellungen (" not in response.content
    _assert_audit_has_no_order(response.context["audit"], order_a, member_a)
    _assert_audit_has_no_order(response.context["audit"], order_b, member_b)

    partial, partial_client = account(
        "orders-review-partial", ORDERS_MANAGE, scope=("orders", str(campaign.pk)),
    )
    DirectPermissionGrant.objects.create(
        user=partial, permission=MEMBERS_READ, scope_resource="members", scope_id=str(member_a.pk),
    )
    partial_response = partial_client.get(
        reverse("orders_admin:campaign_detail", kwargs={"campaign_id": campaign.pk}),
    )
    assert partial_response.status_code == HTTPStatus.OK
    assert partial_response.context["has_member_scope"] is True
    assert partial_response.context["orders_count"] == 1
    entries = partial_response.context["audit"]
    assert any(entry["target_number"] == order_a.order_number for entry in entries)
    _assert_audit_has_no_order(entries, order_b, member_b)
    assert campaign_scoped is not None


def test_tier_and_fixed_price_parser_rejects_inexact_and_non_finite(local_cms):
    manager, client = account("orders-review-price", ORDERS_MANAGE)
    _, _, _, product = make_catalog(manager, client, suffix="-price-a")
    _, _, _, product_b = make_catalog(manager, client, suffix="-price-b")
    campaign = make_campaign(
        manager, client, title="Preisprüfung", product=product, price_mode="variable",
        tiers=((1, 1250),), publish=False,
    )
    campaign.refresh_from_db()
    url = reverse("orders_admin:campaign_product_create", kwargs={"campaign_id": campaign.pk})
    payload = {
        "product": str(product_b.pk), "fixed_price": "", "min_quantity": "1",
        "max_quantity": "", "position": "0", "expected": campaign.revision,
    }
    for bad_tiers in (
        "1; 12,345", "1; 0,001", "1; NaN", "1; Infinity", "1; 1e100", "1; 1e2", "1; 1e-2", "1; -1,00",
    ):
        response = client.post(url, {**payload, "tiers": bad_tiers})
        assert response.status_code == HTTPStatus.BAD_REQUEST
        assert response.context["form"].errors
    assert CampaignProduct.objects.filter(campaign=campaign).count() == 1
    response = client.post(url, {**payload, "tiers": "1; 12,50\n5; 10,00"})
    assert response.status_code == HTTPStatus.FOUND
    added = CampaignProduct.objects.get(campaign=campaign, product=product_b)
    assert list(added.tiers.order_by("min_quantity").values_list("min_quantity", "unit_price_cents")) == EXPECTED_TIERS

    fixed = make_campaign(
        manager, client, title="Fixpreisprüfung", product=product, price_mode="fixed", publish=False,
    )
    fixed.refresh_from_db()
    fixed_url = reverse("orders_admin:campaign_product_create", kwargs={"campaign_id": fixed.pk})
    fixed_payload = {
        "product": str(product_b.pk), "tiers": "", "min_quantity": "1",
        "max_quantity": "", "position": "0", "expected": fixed.revision,
    }
    for bad_price in ("12,345", "0,001", "NaN", "Infinity", "1e100", "1e2", "1e-2"):
        response = client.post(fixed_url, {**fixed_payload, "fixed_price": bad_price})
        assert response.status_code == HTTPStatus.BAD_REQUEST
        assert response.context["form"].errors
    assert CampaignProduct.objects.filter(campaign=fixed).count() == 1


def test_catalog_http_search_maps_fields_per_kind(local_cms):
    manager, client = account("orders-review-catalog-search", ORDERS_MANAGE)
    request = request_for(manager, client)
    category = services.create_catalog(request, "category", {
        "name": "Suchkategorie", "description": "Beschreibungstreffer", "is_active": True,
    })
    unit = services.create_catalog(request, "unit", {
        "name": "Sucheinheit", "abbreviation": "QXE", "is_active": True,
    })
    supplier = services.create_catalog(request, "supplier", {
        "name": "Suchlieferant", "note": "Hinweistreffer", "is_active": True,
    })
    services.create_catalog(request, "product", {
        "name": "Suchprodukt", "description": "Produkttreffer", "category": category,
        "unit": unit, "supplier": supplier, "is_active": True,
    })
    cases = (
        ("category", "Beschreibungstreffer", "Suchkategorie"),
        ("unit", "QXE", "Sucheinheit"),
        ("supplier", "Hinweistreffer", "Suchlieferant"),
        ("product", "Produkttreffer", "Suchprodukt"),
    )
    for kind, query, expected in cases:
        response = client.get(reverse("orders_admin:catalog_list", kwargs={"kind": kind}), {"q": query})
        assert response.status_code == HTTPStatus.OK
        assert expected.encode() in response.content
        assert client.get(reverse("orders_admin:catalog_list", kwargs={"kind": kind})).status_code == HTTPStatus.OK


def test_confirmed_snapshots_and_finalized_campaign_products_are_model_protected(local_cms):
    manager, client = account("orders-review-immutable", ORDERS_MANAGE, MEMBERS_READ, MEMBERS_MANAGE)
    approve_orders("ORDINARY", True, actor=manager)
    user, member, member_client = make_member("orders-review-immutable-member")
    campaign = make_campaign(manager, client, title="Fix unveränderlich", fixed_price_cents=500)
    row = CampaignProduct.objects.get(campaign=campaign)
    order = services.create_own_order(
        request_for(user, member_client), campaign.pk, {str(row.pk): 1}, submission_id=uuid4(),
    )
    _assert_order_model_protection(Order.objects.get(pk=order.pk), OrderItem.objects.get(order=order))

    variable = make_campaign(
        manager, client, title="Variabel unveränderlich", price_mode="variable", tiers=((1, 500),),
    )
    vrow = CampaignProduct.objects.get(campaign=variable)
    variable_order = services.create_own_order(
        request_for(user, member_client), variable.pk, {str(vrow.pk): 1}, submission_id=uuid4(),
        preview_token=order_preview_token(variable, member, {str(vrow.pk): 1}),
    )
    variable.refresh_from_db()
    services.close_campaign(request_for(manager, client), variable.pk, variable.revision)
    variable.refresh_from_db()
    services.finalize_campaign_prices(
        request_for(manager, client), variable.pk, variable.revision,
        preview_token=finalization_preview_token(request_for(manager, client), variable),
    )
    vrow.refresh_from_db()
    variable_order.refresh_from_db()
    assert variable_order.status == "confirmed"
    _assert_order_model_protection(variable_order, variable_order.items.get())
    _assert_campaign_product_final_protection(vrow)


def test_idempotent_submission_replay_survives_close_status_and_eligibility(local_cms):
    manager, client = account("orders-review-replay", ORDERS_MANAGE, MEMBERS_READ, MEMBERS_MANAGE)
    approve_orders("ORDINARY", True, actor=manager)
    user, member, member_client = make_member("orders-review-replay-member")
    other_user, _, other_client = make_member("orders-review-replay-other")
    campaign = make_campaign(manager, client, title="Replay", price_mode="variable", tiers=((1, 500),))
    row = CampaignProduct.objects.get(campaign=campaign)
    submission = uuid4()
    original = services.create_own_order(
        request_for(user, member_client), campaign.pk, {str(row.pk): 2}, submission_id=submission,
        preview_token=order_preview_token(campaign, member, {str(row.pk): 2}),
    )
    campaign.refresh_from_db()
    services.close_campaign(request_for(manager, client), campaign.pk, campaign.revision)
    replay = services.create_own_order(
        request_for(user, member_client), campaign.pk, {str(row.pk): 2}, submission_id=submission,
    )
    assert replay.pk == original.pk
    approve_orders("ORDINARY", False, actor=manager)
    replay_ineligible = services.create_own_order(
        request_for(user, member_client), campaign.pk, {str(row.pk): 2}, submission_id=submission,
    )
    assert replay_ineligible.pk == original.pk
    with pytest.raises(ValidationError, match="anderen Angaben"):
        services.create_own_order(
            request_for(user, member_client), campaign.pk, {str(row.pk): 3}, submission_id=submission,
        )
    with pytest.raises(ValidationError, match="anderweitig"):
        services.create_own_order(
            request_for(other_user, other_client), campaign.pk, {str(row.pk): 2}, submission_id=submission,
        )
    assert Order.objects.count() == 1
    approve_orders("ORDINARY", True, actor=manager)
    original.refresh_from_db()
    services.cancel_offline_order(
        request_for(manager, client), original.pk, original.revision, "Verwaltung storniert",
    )
    replay_cancelled = services.create_own_order(
        request_for(user, member_client), campaign.pk, {str(row.pk): 2}, submission_id=submission,
    )
    assert replay_cancelled.pk == original.pk
    assert Order.objects.count() == 1


def test_idempotent_submission_replay_survives_expired_deadline(local_cms):
    manager, client = account("orders-review-deadline", ORDERS_MANAGE, MEMBERS_READ, MEMBERS_MANAGE)
    approve_orders("ORDINARY", True, actor=manager)
    user, _, member_client = make_member("orders-review-deadline-member")
    campaign = make_campaign(manager, client, title="Replay Frist", fixed_price_cents=500)
    row = CampaignProduct.objects.get(campaign=campaign)
    submission = uuid4()
    original = services.create_own_order(
        request_for(user, member_client), campaign.pk, {str(row.pk): 1}, submission_id=submission,
    )
    Campaign.objects.filter(pk=campaign.pk).update(order_closes_at=timezone.now() - timedelta(minutes=1))
    replay = services.create_own_order(
        request_for(user, member_client), campaign.pk, {str(row.pk): 1}, submission_id=submission,
    )
    assert replay.pk == original.pk
    with pytest.raises(ValidationError, match="anderen Angaben"):
        services.create_own_order(
            request_for(user, member_client), campaign.pk, {str(row.pk): 2}, submission_id=submission,
        )
    assert Order.objects.count() == 1


def test_member_actions_stop_at_deadline_while_admin_cancel_audits(local_cms):
    manager, client = account("orders-review-policy", ORDERS_MANAGE, MEMBERS_READ, MEMBERS_MANAGE)
    approve_orders("ORDINARY", True, actor=manager)
    user, member, member_client = make_member("orders-review-policy-member")
    campaign = make_campaign(manager, client, title="Policy", price_mode="variable", tiers=((1, 500),))
    row = CampaignProduct.objects.get(campaign=campaign)
    order = services.create_own_order(
        request_for(user, member_client), campaign.pk, {str(row.pk): 2}, submission_id=uuid4(),
        preview_token=order_preview_token(campaign, member, {str(row.pk): 2}),
    )
    Campaign.objects.filter(pk=campaign.pk).update(order_closes_at=timezone.now() - timedelta(minutes=1))
    order_url = reverse("orders:order_detail", kwargs={"order_id": order.pk})
    assert b'value="cancel"' not in member_client.get(order_url).content
    with pytest.raises(ValidationError, match="offenen Bestellphase"):
        services.cancel_own_order(request_for(user, member_client), order.pk, 0, reason="Zu spät")
    with pytest.raises(ValidationError, match="derzeit nicht geändert"):
        services.update_own_order(
            request_for(user, member_client), order.pk, 0, {str(row.pk): 1},
        )
    admin_request = request_for(manager, client)
    cancelled = services.cancel_offline_order(admin_request, order.pk, 0, "Verwaltung nach Frist")
    assert cancelled.status == "cancelled" and cancelled.cancelled_by_id == manager.pk
    assert cancelled.cancellation_reason == "Verwaltung nach Frist"


def test_member_catalog_requires_eligibility_but_own_offline_snapshot_stays_visible(local_cms):
    manager, client = account("orders-review-member-area", ORDERS_MANAGE, MEMBERS_READ, MEMBERS_MANAGE)
    approve_orders("ORDINARY", True, actor=manager)
    user, member, member_client = make_member("orders-review-member-area-user")
    board_campaign, product_a, product_b = _two_product_board_campaign(manager, client)
    board_row = CampaignProduct.objects.get(campaign=board_campaign, product=product_a)
    order = services.create_offline_order(
        request_for(manager, client), board_campaign.pk, member.pk, {str(board_row.pk): 1},
        reason="Synthetisch offline",
    )
    members_campaign = make_campaign(manager, client, title="Mitgliederkatalog geheim", fixed_price_cents=500)
    old_name = product_a.name
    services.update_catalog(request_for(manager, client), "product", product_a.pk, 0, {
        "name": "Neuer Katalogname", "description": product_a.description,
        "category": product_a.category, "unit": product_a.unit, "supplier": product_a.supplier, "is_active": True,
    })
    approve_orders("ORDINARY", False, actor=manager)
    listing = member_client.get(reverse("orders:index"))
    assert listing.status_code == HTTPStatus.OK
    assert members_campaign.title.encode() not in listing.content
    detail = member_client.get(reverse("orders:campaign_detail", kwargs={"campaign_id": members_campaign.pk}))
    assert detail.status_code == HTTPStatus.FORBIDDEN
    assert members_campaign.title.encode() not in detail.content
    own_list = member_client.get(reverse("orders:my_orders"))
    assert own_list.status_code == HTTPStatus.OK and order.order_number.encode() in own_list.content
    assert board_campaign.title.encode() not in own_list.content
    own_detail = member_client.get(reverse("orders:order_detail", kwargs={"order_id": order.pk}))
    assert own_detail.status_code == HTTPStatus.OK
    assert order.order_number.encode() in own_detail.content
    assert board_campaign.title.encode() not in own_detail.content
    assert old_name.encode() in own_detail.content
    assert b"Neuer Katalogname" not in own_detail.content
    assert product_b.name.encode() not in own_detail.content
    assert user.is_active and board_campaign.visibility == "board"


def test_cms_editor_targets_open_for_content_editors_and_hide_non_public_campaigns(local_cms):
    manager, client = account("orders-review-cms-manager", ORDERS_MANAGE, MEMBERS_READ, MEMBERS_MANAGE)
    open_campaign = make_campaign(manager, client, title="CMS Offen", fixed_price_cents=500)
    board_campaign = make_campaign(
        manager, client, title="CMS Board Geheim", visibility="board", fixed_price_cents=500,
    )
    expired = make_campaign(
        manager, client, title="CMS Abgelaufen", fixed_price_cents=500,
        opens_at=timezone.now() - timedelta(days=2), closes_at=timezone.now() - timedelta(days=1),
    )
    editor_user, editor = account(
        "orders-review-cms-editor", EDIT_CONTENT, PUBLISH_CONTENT,
        PermissionCode.CONTENT_READ_INTERNAL, PermissionCode.CONTENT_READ_BOARD,
    )
    editor_request = request_for(editor_user, editor, method="get")
    targets = dict(links.editor_targets(editor_request, "CMS"))
    assert targets.get(f"campaign:{open_campaign.pk}") == "CMS Offen"
    assert f"campaign:{board_campaign.pk}" not in targets
    assert f"campaign:{expired.pk}" not in targets
    choices = cms_views.list_editor_targets(editor_request, {"audience": "internal"}, "CMS")
    assert (f"campaign:{open_campaign.pk}", "CMS Offen") in choices
    assert all(value != f"campaign:{board_campaign.pk}" for value, _ in choices)
    outsider, outsider_client = account("orders-review-cms-outsider", MEMBERS_READ)
    assert links.editor_targets(request_for(outsider, outsider_client, method="get"), "CMS") == []
    publisher_user, publisher = account("orders-review-cms-publisher", PUBLISH_CONTENT)
    assert (f"campaign:{open_campaign.pk}", "CMS Offen") in links.editor_targets(
        request_for(publisher_user, publisher, method="get"), "CMS",
    )


def test_cms_campaign_link_resolves_in_internal_and_board_news_only_for_eligible_readers(local_cms):
    manager, client = account("orders-review-news-manager", ORDERS_MANAGE, MEMBERS_READ, MEMBERS_MANAGE)
    approve_orders("ORDINARY", True, actor=manager)
    campaign = make_campaign(manager, client, title="News Kampagne", fixed_price_cents=500)
    target = f"campaign:{campaign.pk}"
    editor_user, editor = account(
        "orders-review-news-editor", EDIT_CONTENT, PUBLISH_CONTENT,
        PermissionCode.CONTENT_READ_INTERNAL, PermissionCode.CONTENT_READ_BOARD,
    )
    value = rich_document({"type": "paragraph", "content": [
        {"type": "clubLink", "attrs": {"target": target, "label": "Zur Bestellung", "button": True}},
    ]})
    internal_key, internal_draft = create_news(editor, title="Interne Bestellnews", audience="internal", rich=value)
    assert publish(editor, internal_key, internal_draft).status_code == HTTPStatus.FOUND
    board_key, board_draft = create_news(editor, title="Vorstands-Bestellnews", audience="board", rich=value)
    assert publish(editor, board_key, board_draft).status_code == HTTPStatus.FOUND
    expected_url = reverse("orders:campaign_detail", kwargs={"campaign_id": campaign.pk}).encode()
    for index, (read_code, key) in enumerate((
        (PermissionCode.CONTENT_READ_INTERNAL, internal_key),
        (PermissionCode.CONTENT_READ_BOARD, board_key),
    ), start=1):
        reader_user, reader = account(f"orders-review-reader-{index}", read_code)
        make_member_for_existing_user(reader_user, f"review-news-reader-{index}")
        response = reader.get(reverse("website:news_internal_detail", kwargs={"key": key}))
        assert response.status_code == HTTPStatus.OK
        assert expected_url in response.content
    approve_orders("ORDINARY", False, actor=manager)
    reader_user, reader = account("orders-review-ineligible-reader", PermissionCode.CONTENT_READ_INTERNAL)
    make_member_for_existing_user(reader_user, "review-ineligible-reader")
    ineligible = reader.get(reverse("website:news_internal_detail", kwargs={"key": internal_key}))
    assert ineligible.status_code == HTTPStatus.OK
    assert expected_url not in ineligible.content
    assert b"Link nicht verf" in ineligible.content
