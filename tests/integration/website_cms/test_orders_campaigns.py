"""PostgreSQL integration tests for #53/#55 campaign/catalog, eligibility and CMS links."""
import json
from datetime import timedelta
from http import HTTPStatus
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from accounts.models import DirectPermissionGrant
from members.models import MembershipStatusPeriod
from orders import eligibility, links, services
from orders.models import Campaign, CampaignProduct, Order, OrderAudit, OrderItem
from payments import balances
from website import cms_views, richtext
from website.models import Document

from .helpers import (
    EDIT_CONTENT,
    PUBLISH_CONTENT,
    account,
    page_data,
    path,
    publish,
    rich_document,
)
from .orders_helpers import (
    MEMBERS_MANAGE,
    MEMBERS_READ,
    ORDERS_MANAGE,
    approve_orders,
    ensure_types,
    finalization_preview_token,
    make_campaign,
    make_catalog,
    make_member,
    make_member_for_existing_user,
    order_preview_token,
    request_for,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]

DEFAULT_FIXED_PRICE_CENTS = 1250
EXPECTED_SECOND_REVISION = 2
FIRST_TIER_PRICE_CENTS = 120
OFFLINE_ORDER_TOTAL_CENTS = 1500
BOARD_ORDER_TOTAL_CENTS = 800
BOUNDARY_ORDER_COUNT = 2


def _scoped_lifecycle_access(request, campaign, product, now):
    scoped, scoped_client = account(
        "orders-lifecycle-scoped", ORDERS_MANAGE, scope=("orders", str(campaign.pk)),
    )
    scoped_request = request_for(scoped, scoped_client)
    updated = services.update_campaign(scoped_request, campaign.pk, 0, {
        "title": "Frühjahrsbestellung", "description": "Geändert", "visibility": "members",
        "price_mode": "fixed", "order_opens_at": campaign.order_opens_at,
        "order_closes_at": campaign.order_closes_at, "payment_due_mode": "fixed_date",
        "payment_due_on": campaign.payment_due_on, "payment_due_days": None,
    })
    assert updated.revision == 1
    other = services.create_campaign(request, {
        "title": "Andere", "description": "", "visibility": "members", "price_mode": "fixed",
        "order_opens_at": now, "order_closes_at": now + timedelta(days=1),
        "payment_due_mode": "days_after_confirmation", "payment_due_on": None, "payment_due_days": 7,
    })
    with pytest.raises(PermissionDenied):
        services.update_campaign(scoped_request, other.pk, 0, {
            "title": "Fremd", "description": "", "visibility": "members", "price_mode": "fixed",
            "order_opens_at": now, "order_closes_at": now + timedelta(days=1),
            "payment_due_mode": "days_after_confirmation", "payment_due_on": None, "payment_due_days": 7,
        })
    with pytest.raises(PermissionDenied):
        services.add_campaign_product(scoped_request, other.pk, 0, {
            "product": product, "fixed_unit_price_cents": 100, "min_quantity": 1,
            "max_quantity": None, "position": 0, "tiers": [],
        })
    with pytest.raises(PermissionDenied):
        services.create_campaign(scoped_request, {
            "title": "Global nötig", "description": "", "visibility": "members", "price_mode": "fixed",
            "order_opens_at": now, "order_closes_at": now + timedelta(days=1),
            "payment_due_mode": "days_after_confirmation", "payment_due_on": None, "payment_due_days": 7,
        })
    return scoped_request, updated


def _assert_target_resolution(source, ineligible_source, manager_request, target, campaign):
    assert richtext.valid_target(target) and not richtext.valid_target(f"campaign:{campaign.pk}?x=1")
    assert not richtext.valid_target("campaign:not-a-uuid")
    assert richtext.target_url(target, request=source, source_audience="internal") == reverse(
        "orders:campaign_detail", kwargs={"campaign_id": campaign.pk},
    )
    assert richtext.target_url(target, request=source, source_audience="board") is not None
    # Public content or missing request never resolves a member-only campaign link.
    assert richtext.target_url(target, request=source, source_audience="public") is None
    assert richtext.target_url(target, request=None, source_audience="internal") is None
    # Ineligible and anonymous readers get neither target nor title/status metadata.
    assert richtext.target_url(
        target, request=ineligible_source, source_audience="internal",
    ) is None
    # Unbound synthetic management accounts are not active bound eligible members.
    assert richtext.target_url(target, request=manager_request, source_audience="internal") is None
    # Editor target search only lists for eligible members; titles never leak otherwise.
    assert links.member_targets(source) == [(target, "Geheime Kampagne")]
    assert links.member_targets(ineligible_source) == []


def _assert_editor_selection_and_guidance(editor_user, editor, target, campaign):
    editor_source = request_for(editor_user, editor, method="get")
    assert (target, "Geheime Kampagne") in cms_views.list_editor_targets(
        editor_source, {"audience": "internal"}, "Geheime",
    )
    assert editor_source.user == editor_user
    # Copy-paste validation only warns with the source-owned label, never target title.
    value = rich_document({"type": "paragraph", "content": [
        {"type": "clubLink", "attrs": {"target": target, "label": "Zur Bestellung", "button": True}},
    ]})
    check_url = reverse("website:editor_link_check", kwargs={"key": "history"})
    result = editor.post(check_url, {"rich": json.dumps(value), "audience": "public"})
    assert result.status_code == HTTPStatus.OK
    assert result.json() == {"warnings": ["Zur Bestellung"]}
    assert b"Geheime Kampagne" not in result.content and str(campaign.pk).encode() not in result.content
    # An eligible bound editor can select and validate the campaign for protected content.
    editor_member = make_member_for_existing_user(editor_user, "orders-cms-editor-member")
    editor_source = request_for(editor_user, editor, method="get")
    assert links.member_targets(editor_source) == [(target, "Geheime Kampagne")]
    choices = cms_views.list_editor_targets(editor_source, {"audience": "internal"}, "Geheime")
    assert (target, "Geheime Kampagne") in choices
    groups = cms_views.group_editor_targets(choices)
    assert any(group["kind"] == "campaign" for group in groups)
    assert editor_member is not None


def _place_boundary_order(campaign, row, user, member_client):
    return services.create_own_order(
        request_for(user, member_client), campaign.pk, {str(row.pk): 1}, submission_id=uuid4(),
    )


def _assert_deadline_boundaries(campaign, row, user, member_client, window):
    opens, closes = window
    second_user, _second_member, second_client = make_member("orders-boundary-member-2")
    with patch("orders.selectors.timezone.now", return_value=opens - timedelta(microseconds=1)), \
            pytest.raises(ValidationError, match="Bestellfrist"):
        _place_boundary_order(campaign, row, user, member_client)
    with patch("orders.selectors.timezone.now", return_value=opens):
        first = _place_boundary_order(campaign, row, user, member_client)
    with patch(
        "orders.selectors.timezone.now", return_value=closes - timedelta(microseconds=1),
    ):
        _place_boundary_order(campaign, row, second_user, second_client)
    with patch("orders.selectors.timezone.now", return_value=closes), \
            pytest.raises(ValidationError, match="Bestellfrist"):
        _place_boundary_order(campaign, row, second_user, second_client)
    with patch(
        "orders.selectors.timezone.now", return_value=closes + timedelta(microseconds=1),
    ), pytest.raises(ValidationError, match="Bestellfrist"):
        _place_boundary_order(campaign, row, second_user, second_client)
    assert Order.objects.count() == BOUNDARY_ORDER_COUNT
    return first


def _assert_pickup_state_machine(request, first):
    # Pickup state machine: READY before COLLECTED, immutable final state, no cancel after collection.
    with pytest.raises(ValidationError, match="abholbereit"):
        services.mark_collected(request, first.pk, 0)
    services.mark_pickup_ready(request, first.pk, 0)
    first.refresh_from_db()
    with pytest.raises(ValidationError, match="abholbereit"):
        services.mark_pickup_ready(request, first.pk, first.revision)
    services.mark_collected(request, first.pk, first.revision, note="Abgeholt")
    first.refresh_from_db()
    assert first.status == "fulfilled" and first.pickup_status == "collected"
    with pytest.raises(ValidationError, match="abgeholte"):
        services.cancel_offline_order(request, first.pk, first.revision, "Storno nach Abholung")
    assert balances.outstanding(first.payment_receivable) == first.total_cents


def _assert_variable_campaign_cancellation(manager, client, request, user, member, member_client):
    # Variable orders are binding from submission, so campaign cancellation is blocked
    # while an active order exists; authorized management cancels the order individually.
    _, _, _, vproduct = make_catalog(manager, client, suffix="-boundary-var")
    variable = make_campaign(
        manager, client, title="Storno Grenzen", product=vproduct, price_mode="variable",
        tiers=((1, 100),),
    )
    vrow = CampaignProduct.objects.get(campaign=variable)
    binding_order = services.create_own_order(
        request_for(user, member_client), variable.pk, {str(vrow.pk): 2}, submission_id=uuid4(),
        preview_token=order_preview_token(variable, member, {str(vrow.pk): 2}),
    )
    variable.refresh_from_db()
    with pytest.raises(ValidationError, match="verbindlichen Bestellungen"):
        services.cancel_campaign(request, variable.pk, variable.revision, "Abgesagt")
    cancelled_order = services.cancel_offline_order(
        request, binding_order.pk, binding_order.revision, "Verwaltung nach Wunsch",
    )
    assert cancelled_order.status == "cancelled"
    assert OrderAudit.objects.filter(order=binding_order, action="order_cancelled").count() == 1
    variable.refresh_from_db()
    cancelled = services.cancel_campaign(request, variable.pk, variable.revision, "Abgesagt")
    assert cancelled.status == "cancelled"
    assert OrderAudit.objects.filter(campaign=variable, action="campaign_cancelled").count() == 1
    with pytest.raises(ValidationError, match="nicht mehr storniert"):
        services.cancel_campaign(request, variable.pk, cancelled.revision, "Nochmal")


def _assert_inactive_product_campaign_rules(request, product):
    # Inactive products cannot enter a campaign; catalog update validation remains intact.
    inactive = services.update_catalog(request, "product", product.pk, 0, {
        "name": product.name, "description": product.description, "category": product.category,
        "unit": product.unit, "supplier": product.supplier, "is_active": False,
    })
    assert inactive.is_active is False
    now = timezone.now()
    draft = services.create_campaign(request, {
        "title": "Inaktiv", "description": "", "visibility": "members", "price_mode": "fixed",
        "order_opens_at": now, "order_closes_at": now + timedelta(days=1),
        "payment_due_mode": "days_after_confirmation", "payment_due_on": None, "payment_due_days": 5,
    })
    with pytest.raises(ValidationError, match="Inaktive"):
        services.add_campaign_product(request, draft.pk, 0, {
            "product": product, "fixed_unit_price_cents": 100, "min_quantity": 1,
            "max_quantity": None, "position": 0, "tiers": [],
        })
    # Remove product in draft, including tiers.
    services.update_catalog(request, "product", product.pk, inactive.revision, {
        "name": product.name, "description": product.description, "category": product.category,
        "unit": product.unit, "supplier": product.supplier, "is_active": True,
    })
    product.refresh_from_db()
    added = services.add_campaign_product(request, draft.pk, draft.revision, {
        "product": product, "fixed_unit_price_cents": 100, "min_quantity": 1,
        "max_quantity": None, "position": 0, "tiers": [],
    })
    draft.refresh_from_db()
    services.remove_campaign_product(request, draft.pk, added.pk, draft.revision)
    assert not CampaignProduct.objects.filter(pk=added.pk).exists()
    assert OrderAudit.objects.filter(campaign=draft, action="campaign_product_removed").count() == 1


def _assert_order_audit_immutable(first):
    # Append-only audit cannot be mutated or deleted through ORM.
    audit = OrderAudit.objects.filter(order=first, action="order_created").first()
    with pytest.raises(ValueError, match="unveränderlich"):
        audit.save()
    with pytest.raises(ValueError, match="unveränderlich"):
        OrderAudit.objects.filter(pk=audit.pk).update(action="changed")
    with pytest.raises(ValueError, match="unveränderlich"):
        audit.delete()
    item = OrderItem.objects.filter(order=first).first()
    item.quantity = 99
    with pytest.raises(ValueError, match="unveränderlich"):
        item.save()


def test_catalog_crud_permissions_validation_revision_and_audit(local_cms):
    manager, client = account("orders-catalog", ORDERS_MANAGE)
    request = request_for(manager, client)
    reader, reader_client = account("orders-catalog-reader", MEMBERS_READ)
    with pytest.raises(PermissionDenied):
        services.create_catalog(request_for(reader, reader_client), "category", {"name": "Fremd", "is_active": True})
    with pytest.raises(PermissionDenied):
        services.create_catalog(request_for(reader, reader_client), "product", {"name": "Fremd", "is_active": True})
    scoped, scoped_client = account("orders-catalog-scoped", ORDERS_MANAGE, scope=("orders", "00000000-0000-0000-0000-000000000000"))
    with pytest.raises(PermissionDenied):
        services.create_catalog(request_for(scoped, scoped_client), "category", {"name": "Fremd", "is_active": True})

    category = services.create_catalog(request, "category", {
        "name": "Mittelwände", "description": "Wachsplatten", "is_active": True,
    })
    with pytest.raises(ValidationError, match="bereits vergeben"):
        services.create_catalog(request, "category", {"name": "mittelwände", "description": "", "is_active": True})
    with pytest.raises(ValidationError, match="Bezeichnung"):
        services.create_catalog(request, "category", {"name": "  ", "description": "", "is_active": True})

    unit = services.create_catalog(request, "unit", {"name": "Stück", "abbreviation": "Stk", "is_active": True})
    supplier = services.create_catalog(request, "supplier", {"name": "Imkereibedarf Nord", "note": "Synthetisch", "is_active": True})
    product = services.create_catalog(request, "product", {
        "name": "Rähmchen", "description": "Holz", "category": category, "unit": unit,
        "supplier": supplier, "is_active": True,
    })
    assert product.category == category and product.unit == unit and product.supplier == supplier
    assert OrderAudit.objects.filter(action="catalog_created", details__entity_id=str(product.pk)).count() == 1

    updated = services.update_catalog(request, "product", product.pk, 0, {
        "name": "Rähmchen neu", "description": "Holz neu", "category": category, "unit": unit,
        "supplier": supplier, "is_active": True,
    })
    assert updated.revision == 1 and updated.name == "Rähmchen neu"
    audit = OrderAudit.objects.filter(action="catalog_updated", details__entity_id=str(product.pk)).get()
    assert audit.details["changes"]["name"] == {"before": "Rähmchen", "after": "Rähmchen neu"}
    with pytest.raises(ValidationError, match="inzwischen geändert"):
        services.update_catalog(request, "product", product.pk, 0, {
            "name": "Alt", "description": "", "category": category, "unit": unit,
            "supplier": supplier, "is_active": True,
        })
    # Identical save creates no revision/audit.
    same = services.update_catalog(request, "product", product.pk, 1, {
        "name": "Rähmchen neu", "description": "Holz neu", "category": category, "unit": unit,
        "supplier": supplier, "is_active": True,
    })
    assert same.revision == 1
    assert OrderAudit.objects.filter(action="catalog_updated").count() == 1
    # Missing MFA removes the privileged permission.
    manager.mfa_device.delete()
    with pytest.raises(PermissionDenied):
        services.update_catalog(request, "category", category.pk, 0, {
            "name": "Ohne MFA", "description": "", "is_active": True,
        })


def test_campaign_lifecycle_draft_rules_scope_and_audit(local_cms):
    ensure_types()
    manager, client = account("orders-lifecycle", ORDERS_MANAGE, MEMBERS_READ)
    request = request_for(manager, client)
    category, unit, supplier, product = make_catalog(manager, client, suffix="-life")
    now = timezone.now()
    campaign = services.create_campaign(request, {
        "title": "Frühjahrsbestellung", "description": "Synthetisch", "visibility": "members",
        "price_mode": "fixed", "order_opens_at": now - timedelta(hours=1),
        "order_closes_at": now + timedelta(days=5), "payment_due_mode": "fixed_date",
        "payment_due_on": timezone.localdate() + timedelta(days=10), "payment_due_days": None,
    })
    assert campaign.status == "draft" and campaign.revision == 0
    with pytest.raises(ValidationError, match="mindestens ein Produkt"):
        services.publish_campaign(request, campaign.pk, campaign.revision)
    with pytest.raises(ValidationError, match="Bestellende"):
        services.update_campaign(request, campaign.pk, campaign.revision, {
            "title": "Ungültig", "description": "", "visibility": "members", "price_mode": "fixed",
            "order_opens_at": now, "order_closes_at": now,
            "payment_due_mode": "fixed_date", "payment_due_on": timezone.localdate(), "payment_due_days": None,
        })
    with pytest.raises(ValidationError, match="Fixpreis"):
        services.add_campaign_product(request, campaign.pk, campaign.revision, {
            "product": product, "fixed_unit_price_cents": None, "min_quantity": 1,
            "max_quantity": None, "position": 0, "tiers": [],
        })

    # Object-scoped orders.manage can edit its own draft campaign only.
    scoped_request, updated = _scoped_lifecycle_access(request, campaign, product, now)

    row = services.add_campaign_product(scoped_request, campaign.pk, updated.revision, {
        "product": product, "fixed_unit_price_cents": DEFAULT_FIXED_PRICE_CENTS, "min_quantity": 2,
        "max_quantity": 5, "position": 0, "tiers": [],
    })
    campaign.refresh_from_db()
    assert campaign.revision == EXPECTED_SECOND_REVISION
    assert row.fixed_unit_price_cents == DEFAULT_FIXED_PRICE_CENTS
    with pytest.raises(ValidationError, match="bereits"):
        services.add_campaign_product(scoped_request, campaign.pk, campaign.revision, {
            "product": product, "fixed_unit_price_cents": 1300, "min_quantity": 1,
            "max_quantity": None, "position": 1, "tiers": [],
        })
    services.publish_campaign(scoped_request, campaign.pk, campaign.revision)
    campaign.refresh_from_db()
    assert campaign.status == "open"
    with pytest.raises(ValidationError, match="Entwürfe"):
        services.update_campaign(scoped_request, campaign.pk, campaign.revision, {
            "title": "Nach Publish", "description": "", "visibility": "members", "price_mode": "fixed",
            "order_opens_at": campaign.order_opens_at, "order_closes_at": campaign.order_closes_at,
            "payment_due_mode": "fixed_date", "payment_due_on": campaign.payment_due_on,
            "payment_due_days": None,
        })
    with pytest.raises(ValidationError, match="im Entwurf"):
        services.add_campaign_product(scoped_request, campaign.pk, campaign.revision, {
            "product": product, "fixed_unit_price_cents": 1300, "min_quantity": 1,
            "max_quantity": None, "position": 1, "tiers": [],
        })
    with pytest.raises(ValidationError, match="Endpreise"):
        services.finalize_campaign_prices(request, campaign.pk, campaign.revision)
    closed = services.close_campaign(request, campaign.pk, campaign.revision)
    assert closed.status == "closed"
    fulfilling = services.start_fulfilling(request, campaign.pk, closed.revision)
    assert fulfilling.status == "fulfilling"
    completed = services.complete_campaign(request, campaign.pk, fulfilling.revision)
    assert completed.status == "completed"
    actions = list(OrderAudit.objects.filter(campaign=campaign).values_list("action", flat=True))
    for action in ("campaign_created", "campaign_updated", "campaign_product_created",
                   "campaign_published", "campaign_closed", "campaign_fulfilling", "campaign_completed"):
        assert action in actions
    # Cancellation is blocked after preisfinalization / for binding orders and requires a reason.
    other2 = services.create_campaign(request, {
        "title": "Stornierbar", "description": "", "visibility": "members", "price_mode": "fixed",
        "order_opens_at": now, "order_closes_at": now + timedelta(days=1),
        "payment_due_mode": "days_after_confirmation", "payment_due_on": None, "payment_due_days": 7,
    })
    with pytest.raises(ValidationError, match="Grund"):
        services.cancel_campaign(request, other2.pk, 0, "  ")
    cancelled = services.cancel_campaign(request, other2.pk, 0, "Synthetisch abgesagt")
    assert cancelled.status == "cancelled" and cancelled.cancellation_reason == "Synthetisch abgesagt"


def test_variable_campaign_product_validation_and_finalization_rules(local_cms):
    ensure_types()
    manager, client = account("orders-variable-setup", ORDERS_MANAGE)
    request = request_for(manager, client)
    _, _, _, product = make_catalog(manager, client, suffix="-var")
    now = timezone.now()
    campaign = services.create_campaign(request, {
        "title": "Staffelkampagne", "description": "", "visibility": "members", "price_mode": "variable",
        "order_opens_at": now - timedelta(hours=1), "order_closes_at": now + timedelta(days=2),
        "payment_due_mode": "days_after_confirmation", "payment_due_on": None, "payment_due_days": 14,
    })
    with pytest.raises(ValidationError, match="Fixpreis"):
        services.add_campaign_product(request, campaign.pk, 0, {
            "product": product, "fixed_unit_price_cents": 100, "min_quantity": 1,
            "max_quantity": None, "position": 0, "tiers": [(1, 100)],
        })
    with pytest.raises(ValidationError, match="Menge 1"):
        services.add_campaign_product(request, campaign.pk, 0, {
            "product": product, "fixed_unit_price_cents": None, "min_quantity": 1,
            "max_quantity": None, "position": 0, "tiers": [(5, 100)],
        })
    with pytest.raises(ValidationError, match="doppelt"):
        services.add_campaign_product(request, campaign.pk, 0, {
            "product": product, "fixed_unit_price_cents": None, "min_quantity": 1,
            "max_quantity": None, "position": 0, "tiers": [(1, 100), (1, 90)],
        })
    services.add_campaign_product(request, campaign.pk, 0, {
        "product": product, "fixed_unit_price_cents": None, "min_quantity": 1,
        "max_quantity": 50, "position": 0, "tiers": [(1, FIRST_TIER_PRICE_CENTS), (10, 100), (25, 80)],
    })
    campaign.refresh_from_db()
    services.publish_campaign(request, campaign.pk, campaign.revision)
    campaign.refresh_from_db()
    assert campaign.status == "open"
    with pytest.raises(ValidationError, match="Endpreise"):
        services.finalize_campaign_prices(request, campaign.pk, campaign.revision)
    services.close_campaign(request, campaign.pk, campaign.revision)
    campaign.refresh_from_db()
    with pytest.raises(ValidationError, match="Endpreise"):
        services.start_fulfilling(request, campaign.pk, campaign.revision)
    finalized = services.finalize_campaign_prices(
        request, campaign.pk, campaign.revision,
        preview_token=finalization_preview_token(request, campaign),
    )
    assert finalized.prices_finalized_at is not None
    row = CampaignProduct.objects.get(campaign=campaign)
    assert row.final_unit_price_cents == FIRST_TIER_PRICE_CENTS and row.final_total_quantity == 0
    with pytest.raises(ValidationError, match="nur einmal"):
        services.finalize_campaign_prices(request, campaign.pk, finalized.revision)


def test_eligibility_all_types_null_false_inactive_archived_and_offline_scope(local_cms):
    manager, client = account("orders-elig-manager", ORDERS_MANAGE, MEMBERS_READ, MEMBERS_MANAGE)
    ensure_types()
    for key in ("ORDINARY", "PASSIVE", "HONORARY", "HONORARY_NO_BEES"):
        approve_orders(key, True, actor=manager)
    members = {}
    for key in ("ORDINARY", "PASSIVE", "HONORARY", "HONORARY_NO_BEES"):
        _, member, _ = make_member(f"orders-elig-{key.lower()}", kind_key=key)
        members[key] = member
        assert eligibility.member_orders_eligible(member, timezone.localdate()) is True
    inactive = make_member("orders-elig-inactive", active=False)[1]
    archived = make_member("orders-elig-archived")[1]
    archived.archived_at = timezone.now()
    archived.save(update_fields=["archived_at"])
    suspended = make_member("orders-elig-suspended", rights_suspended=True)[1]
    assert not eligibility.member_orders_eligible(inactive, timezone.localdate())
    assert not eligibility.member_orders_eligible(archived, timezone.localdate())
    assert not eligibility.member_orders_eligible(suspended, timezone.localdate())
    assert eligibility.eligibility_reason(suspended, timezone.localdate()) == "Mitgliedsrechte ruhen derzeit."
    approve_orders("PASSIVE", False, actor=manager)
    approve_orders("HONORARY", None, actor=manager)
    assert not eligibility.member_orders_eligible(members["PASSIVE"], timezone.localdate())
    assert not eligibility.member_orders_eligible(members["HONORARY"], timezone.localdate())
    approve_orders("PASSIVE", True, actor=manager)

    # Offline capture requires campaign scope plus fresh member scope and eligibility.
    campaign = make_campaign(manager, client, title="Offline", fixed_price_cents=500)
    row = CampaignProduct.objects.get(campaign=campaign)
    offline = make_member("orders-elig-offline", online=False)[1]
    offline_admin, offline_client = account("orders-offline-admin", ORDERS_MANAGE, MEMBERS_READ)
    offline_request = request_for(offline_admin, offline_client)
    order = services.create_offline_order(
        offline_request, campaign.pk, offline.pk, {str(row.pk): 3}, reason="Papierbestellung",
    )
    assert order.source == "offline" and order.status == "confirmed"
    assert order.total_cents == OFFLINE_ORDER_TOTAL_CENTS
    audit = OrderAudit.objects.get(order=order, action="order_created")
    assert audit.details["source"] == "offline" and audit.details["member_name"] == offline.display_name
    # Scoped manager for campaign but without member scope is denied.
    campaign_scoped, campaign_scoped_client = account(
        "orders-offline-campaign-only", ORDERS_MANAGE, scope=("orders", str(campaign.pk)),
    )
    with pytest.raises(PermissionDenied):
        services.create_offline_order(
            request_for(campaign_scoped, campaign_scoped_client), campaign.pk, offline.pk,
            {str(row.pk): 1}, reason="Ohne Member-Scope",
        )
    # Member scope for a different member does not suffice.
    other_member_scoped, other_client = account(
        "orders-offline-wrong-member", ORDERS_MANAGE,
    )
    DirectPermissionGrant.objects.create(
        user=other_member_scoped, permission=MEMBERS_READ, scope_resource="members",
        scope_id=str(members["ORDINARY"].pk),
    )
    with pytest.raises(PermissionDenied):
        services.create_offline_order(
            request_for(other_member_scoped, other_client), campaign.pk, offline.pk,
            {str(row.pk): 1}, reason="Falscher Member-Scope",
        )
    # Ineligible member denied even with both scopes.
    DirectPermissionGrant.objects.create(
        user=other_member_scoped, permission=MEMBERS_READ, scope_resource="members",
        scope_id=str(inactive.pk),
    )
    with pytest.raises(ValidationError):
        services.create_offline_order(
            request_for(other_member_scoped, other_client), campaign.pk, inactive.pk,
            {str(row.pk): 1}, reason="Nicht berechtigt",
        )

    # Suspended member rights also block offline capture with the German reason.
    suspended_offline = make_member("orders-elig-suspended-offline", online=False, rights_suspended=True)[1]
    suspended_scoped, suspended_client = account(
        "orders-offline-suspended", ORDERS_MANAGE, MEMBERS_READ, MEMBERS_MANAGE,
    )
    with pytest.raises(ValidationError, match="Mitgliedsrechte ruhen derzeit"):
        services.create_offline_order(
            request_for(suspended_scoped, suspended_client), campaign.pk, suspended_offline.pk,
            {str(row.pk): 1}, reason="Ruhende Rechte",
        )
    # Board-visibility campaign is hidden from the member portal but usable for offline capture.
    board_campaign = make_campaign(
        manager, client, title="Nur Verwaltung", product=row.product, fixed_price_cents=400,
        visibility="board", suffix="-board",
    )
    board_row = CampaignProduct.objects.get(campaign=board_campaign)
    board_user, board_member, board_client = make_member("orders-elig-board")
    assert board_client.get(reverse("orders:campaign_detail", kwargs={"campaign_id": board_campaign.pk})).status_code == HTTPStatus.FORBIDDEN
    with pytest.raises(PermissionDenied):
        services.create_own_order(request_for(board_user, board_client), board_campaign.pk,
                                  {str(board_row.pk): 1}, submission_id=uuid4())
    board_order = services.create_offline_order(
        offline_request, board_campaign.pk, board_member.pk, {str(board_row.pk): 2},
        reason="Nur Verwaltung",
    )
    assert board_order.status == "confirmed" and board_order.total_cents == BOARD_ORDER_TOTAL_CENTS


def test_cms_campaign_target_eligibility_visibility_and_negative_tests(local_cms):
    ensure_types()
    manager, client = account("orders-cms-manager", ORDERS_MANAGE)
    request = request_for(manager, client)
    approve_orders("ORDINARY", True, actor=manager)
    member_user, member, member_client = make_member("orders-cms-member")
    ineligible_user, _, ineligible_client = make_member("orders-cms-ineligible", kind_key="PASSIVE")
    campaign = make_campaign(manager, client, title="Geheime Kampagne", fixed_price_cents=900)
    target = f"campaign:{campaign.pk}"
    source = request_for(member_user, member_client, method="get")
    ineligible_source = request_for(ineligible_user, ineligible_client, method="get")
    _assert_target_resolution(source, ineligible_source, request, target, campaign)
    assert links.member_targets(request_for(manager, client, method="get")) == []
    editor_user, editor = account("orders-cms-editor", EDIT_CONTENT, PUBLISH_CONTENT)
    _assert_editor_selection_and_guidance(editor_user, editor, target, campaign)
    # Member eligibility/status changes revoke resolution immediately.
    approve_orders("ORDINARY", False, actor=manager)
    assert richtext.target_url(target, request=source, source_audience="internal") is None
    approve_orders("ORDINARY", True, actor=manager)
    MembershipStatusPeriod.objects.filter(member=member).update(status="ended")
    assert richtext.target_url(target, request=source, source_audience="internal") is None
    MembershipStatusPeriod.objects.filter(member=member).update(status="active")
    # Campaign visibility/status/window/expiry revokes resolution without exposing metadata.
    Campaign.objects.filter(pk=campaign.pk).update(visibility="board")
    assert richtext.target_url(target, request=source, source_audience="internal") is None
    Campaign.objects.filter(pk=campaign.pk).update(visibility="members", status="closed")
    assert richtext.target_url(target, request=source, source_audience="internal") is None
    Campaign.objects.filter(pk=campaign.pk).update(
        status="open", order_closes_at=timezone.now() - timedelta(seconds=1),
    )
    assert richtext.target_url(target, request=source, source_audience="internal") is None
    Campaign.objects.filter(pk=campaign.pk).update(order_closes_at=timezone.now() + timedelta(days=1))
    assert richtext.target_url(target, request=source, source_audience="internal") is not None
    # Published internal page renders the link for an eligible reader only.
    editor_value = rich_document({"type": "paragraph", "content": [
        {"type": "clubLink", "attrs": {"target": target, "label": "Zur Bestellung", "button": False}},
    ]})
    data = page_data()
    data["rich"] = json.dumps(editor_value)
    assert editor.post(path("edit", "history"), data).status_code == HTTPStatus.FOUND
    draft = Document.objects.get(pk="history").draft
    assert publish(editor, "history", draft).status_code == HTTPStatus.FOUND
    # The editor is not eligible, so the published public page does not resolve the link anyway.
    html = Client().get(reverse("website:page", kwargs={"key": "history"})).content
    assert b"Link nicht verf" in html
    # Direct portal catalog/detail requires active, bound, eligible members.
    assert member_client.get(reverse("orders:campaign_detail", kwargs={"campaign_id": campaign.pk})).status_code == HTTPStatus.OK
    ineligible_detail = ineligible_client.get(
        reverse("orders:campaign_detail", kwargs={"campaign_id": campaign.pk}),
    )
    assert ineligible_detail.status_code == HTTPStatus.FORBIDDEN
    assert b"Geheime Kampagne" not in ineligible_detail.content
    assert Client().get(reverse("orders:campaign_detail", kwargs={"campaign_id": campaign.pk})).status_code == HTTPStatus.FORBIDDEN
    ineligible_list = ineligible_client.get(reverse("orders:index"))
    assert ineligible_list.status_code == HTTPStatus.OK
    assert b"Geheime Kampagne" not in ineligible_list.content

def test_deadline_boundaries_campaign_cancel_and_audit_immutability(local_cms):
    manager, client = account("orders-boundary-admin", ORDERS_MANAGE, MEMBERS_READ, MEMBERS_MANAGE)
    approve_orders("ORDINARY", True, actor=manager)
    request = request_for(manager, client)
    user, member, member_client = make_member("orders-boundary-member")
    _, _, _, product = make_catalog(manager, client, suffix="-boundary")
    # Half-open ordering window [opens_at, closes_at).
    opens = timezone.now().replace(microsecond=0) + timedelta(hours=1)
    closes = opens + timedelta(hours=2)
    campaign = make_campaign(
        manager, client, title="Grenzen", product=product, fixed_price_cents=100,
        opens_at=opens, closes_at=closes,
    )
    row = CampaignProduct.objects.get(campaign=campaign)
    first = _assert_deadline_boundaries(campaign, row, user, member_client, (opens, closes))
    _assert_pickup_state_machine(request, first)
    # Campaign cancellation cancels only unconfirmed reservations; binding orders block it.
    campaign.refresh_from_db()
    with pytest.raises(ValidationError, match="verbindlichen Bestellungen"):
        services.cancel_campaign(request, campaign.pk, campaign.revision, "Nicht erlaubt")
    _assert_variable_campaign_cancellation(manager, client, request, user, member, member_client)
    _assert_inactive_product_campaign_rules(request, product)
    _assert_order_audit_immutable(first)


def test_suspended_member_rights_keep_portal_access_but_block_orders(local_cms):
    manager, client = account(
        "orders-suspended-http", ORDERS_MANAGE, MEMBERS_READ, MEMBERS_MANAGE,
    )
    approve_orders("ORDINARY", True, actor=manager)
    member_user, member, member_client = make_member(
        "orders-suspended-http-member", rights_suspended=True,
    )
    campaign = make_campaign(manager, client, title="Ruhende Rechte", fixed_price_cents=500)
    row = CampaignProduct.objects.get(campaign=campaign)
    assert member_client.get(reverse("accounts:home")).status_code == HTTPStatus.OK
    assert member_client.get(reverse("orders:my_orders")).status_code == HTTPStatus.OK
    listing = member_client.get(reverse("orders:index"))
    assert listing.status_code == HTTPStatus.OK
    listing_html = listing.content.decode()
    assert "Mitgliedsrechte ruhen derzeit." in listing_html
    assert campaign.title not in listing_html
    detail_url = reverse("orders:campaign_detail", kwargs={"campaign_id": campaign.pk})
    assert member_client.get(detail_url).status_code == HTTPStatus.FORBIDDEN
    forbidden_post = member_client.post(detail_url, {
        "action": "order", "submission_id": str(uuid4()), f"qty_{row.pk.hex}": "1",
    })
    assert forbidden_post.status_code == HTTPStatus.FORBIDDEN
    with pytest.raises(ValidationError, match="Mitgliedsrechte ruhen derzeit"):
        services.create_own_order(
            request_for(member_user, member_client), campaign.pk, {str(row.pk): 1},
            submission_id=uuid4(),
        )
    offline_url = reverse("orders_admin:order_create")
    offline_response = client.get(offline_url, {"campaign": campaign.pk, "member": member.pk})
    assert offline_response.status_code == HTTPStatus.BAD_REQUEST
    assert "Mitgliedsrechte ruhen derzeit." in offline_response.content.decode()
