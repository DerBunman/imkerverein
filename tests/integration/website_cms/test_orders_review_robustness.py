"""Robustness and UI regression tests for dependent Flash-Max review findings (#53-#57)."""
from datetime import timedelta
from http import HTTPStatus
from uuid import uuid4

import pytest
from django.core.exceptions import ValidationError
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from orders import audit_history, selectors, services
from orders.models import MAX_CENTS, MAX_QUANTITY, CampaignProduct, OrderAudit
from payments import ledger

from .helpers import account
from .orders_helpers import (
    MEMBERS_MANAGE,
    MEMBERS_READ,
    ORDERS_MANAGE,
    amendment_preview_token,
    approve_orders,
    finalization_preview_token,
    make_campaign,
    make_catalog,
    make_member,
    order_preview_token,
    request_for,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]

TWO_ITEMS = 2
QUANTITY_AFTER_FIRST_EDIT = 3
PARTIAL_PAYMENT_CENTS = 50


def _catalog_with_inactive_relations(manager, client):
    request = request_for(manager, client)
    active_category = services.create_catalog(request, "category", {
        "name": "Aktive Kategorie", "description": "", "is_active": True,
    })
    active_unit = services.create_catalog(request, "unit", {
        "name": "Aktive Einheit", "abbreviation": "AE", "is_active": True,
    })
    active_supplier = services.create_catalog(request, "supplier", {
        "name": "Aktiver Lieferant", "note": "", "is_active": True,
    })
    inactive_category = services.create_catalog(request, "category", {
        "name": "Inaktive Kategorie", "description": "", "is_active": False,
    })
    inactive_unit = services.create_catalog(request, "unit", {
        "name": "Inaktive Einheit", "abbreviation": "IE", "is_active": False,
    })
    inactive_supplier = services.create_catalog(request, "supplier", {
        "name": "Inaktiver Lieferant", "note": "", "is_active": False,
    })
    return {
        "category": active_category, "unit": active_unit, "supplier": active_supplier,
        "inactive_category": inactive_category, "inactive_unit": inactive_unit,
        "inactive_supplier": inactive_supplier,
    }


def _product_payload(name, relations, **overrides):
    payload = {
        "name": name, "description": "", "category": relations["category"],
        "unit": relations["unit"], "supplier": relations["supplier"], "is_active": True,
    }
    payload.update(overrides)
    return payload


def _page_order_numbers(response):
    return {order.order_number for order in response.context["page"]}


def _create_fixed_order(manager, client, user, member_client, title, **campaign_options):
    campaign = make_campaign(manager, client, title=title, **campaign_options)
    row = CampaignProduct.objects.get(campaign=campaign)
    order = services.create_own_order(
        request_for(user, member_client), campaign.pk, {str(row.pk): 1}, submission_id=uuid4(),
    )
    return campaign, order


def test_preview_exact_total_and_quantity_limit_without_max_quantity(local_cms):
    manager, client = account("orders-review-preview", ORDERS_MANAGE, MEMBERS_READ, MEMBERS_MANAGE)
    request = request_for(manager, client)
    _, _, _, product_a = make_catalog(manager, client, suffix="-preview-a")
    _, _, _, product_b = make_catalog(manager, client, suffix="-preview-b")
    now = timezone.now()
    campaign = services.create_campaign(request, {
        "title": "Grenzwertvorschau", "description": "", "visibility": "members",
        "price_mode": "fixed", "order_opens_at": now - timedelta(hours=1),
        "order_closes_at": now + timedelta(days=1), "payment_due_mode": "days_after_confirmation",
        "payment_due_on": None, "payment_due_days": 7,
    })
    for position, product in enumerate((product_a, product_b)):
        services.add_campaign_product(request, campaign.pk, campaign.revision, {
            "product": product, "fixed_unit_price_cents": MAX_CENTS, "min_quantity": 1,
            "max_quantity": None, "position": position, "tiers": [],
        })
        campaign.refresh_from_db()
    services.publish_campaign(request, campaign.pk, campaign.revision)
    rows = list(selectors.campaign_products(campaign))
    quantities = {str(row.pk): "1" for row in rows}
    preview = selectors.preview_for_campaign(campaign, rows, quantities)
    assert preview["has_errors"] is True and preview["total_cents"] is None and preview["errors"]
    over_limit = selectors.preview_for_campaign(
        campaign, rows[:1], {str(rows[0].pk): str(MAX_QUANTITY + 1)},
    )
    assert over_limit["has_errors"] is True and over_limit["errors"]


def test_confirmation_preview_uses_order_item_snapshot(local_cms):
    manager, client = account("orders-review-snapshot", ORDERS_MANAGE, MEMBERS_READ, MEMBERS_MANAGE)
    approve_orders("ORDINARY", True, actor=manager)
    request = request_for(manager, client)
    category, unit, supplier, product = make_catalog(manager, client, suffix="-snap")
    user, member, member_client = make_member("orders-review-snapshot-member")
    campaign = make_campaign(
        manager, client, title="Snapshot", product=product, price_mode="variable",
        tiers=((1, 1000),),
    )
    row = CampaignProduct.objects.get(campaign=campaign)
    order = services.create_own_order(
        request_for(user, member_client), campaign.pk, {str(row.pk): TWO_ITEMS}, submission_id=uuid4(),
        preview_token=order_preview_token(campaign, member, {str(row.pk): TWO_ITEMS}),
    )
    services.update_catalog(request, "category", category.pk, 0, {
        "name": "Neue Kategorie", "description": "", "is_active": True,
    })
    services.update_catalog(request, "unit", unit.pk, 0, {
        "name": "Neue Einheit", "abbreviation": "NE", "is_active": True,
    })
    services.update_catalog(request, "supplier", supplier.pk, 0, {
        "name": "Neuer Lieferant", "note": "", "is_active": True,
    })
    services.update_catalog(request, "product", product.pk, 0, {
        "name": "Neuer Katalogname", "description": "", "category": category,
        "unit": unit, "supplier": supplier, "is_active": True,
    })
    projection = selectors.member_order_projection(
        request_for(user, member_client, method="get"), order.pk,
    )
    preview = projection["price_preview"]
    preview_row = preview["rows"][0]
    assert preview_row["product"].name == product.name
    assert preview_row["product"].supplier.name == supplier.name
    assert preview_row["product"].unit.name == unit.name
    assert preview_row["quantity"] == TWO_ITEMS
    assert preview["variable_pending"] is True
    assert preview["total_min_cents"] == TWO_ITEMS * 1000
    assert preview["total_max_cents"] == TWO_ITEMS * 1000
    assert preview["total_label"] == "von 20,00 € bis 20,00 €"
    campaign.refresh_from_db()
    services.close_campaign(request, campaign.pk, campaign.revision)
    campaign.refresh_from_db()
    services.finalize_campaign_prices(
        request, campaign.pk, campaign.revision,
        preview_token=finalization_preview_token(request, campaign),
    )
    order.refresh_from_db()
    assert order.status == "confirmed" and order.total_cents == TWO_ITEMS * 1000
    projection = selectors.member_order_projection(
        request_for(user, member_client, method="get"), order.pk,
    )
    assert projection["price_preview"] is None
    assert projection["can_confirm"] is False and projection["confirmation_preview"] is None
    detail = member_client.get(reverse("orders:order_detail", kwargs={"order_id": order.pk}))
    assert b"Neuer Katalogname" not in detail.content
    assert "20,00 €".encode() in detail.content


def test_finalize_and_removed_product_audit_are_readable(local_cms):
    manager, client = account("orders-review-audit", ORDERS_MANAGE)
    request = request_for(manager, client)
    unit_product = make_catalog(manager, client, suffix="-audit")
    category, unit, supplier, product = unit_product
    variable = make_campaign(
        manager, client, title="Audit Finalisierung", product=product, price_mode="variable",
        tiers=((1, 500),),
    )
    variable.refresh_from_db()
    services.close_campaign(request, variable.pk, variable.revision)
    variable.refresh_from_db()
    services.finalize_campaign_prices(
        request, variable.pk, variable.revision,
        preview_token=finalization_preview_token(request, variable),
    )
    final_audit = OrderAudit.objects.get(campaign=variable, action="campaign_prices_finalized")
    assert final_audit.details["products"][0]["unit_name"] == unit.name
    final_entry = audit_history.order_entries([final_audit])[0]
    final_notes = " ".join(note["value"] for note in final_entry["notes"])
    assert unit.name in final_notes and "je Einheit" in final_notes

    draft = services.create_campaign(request, {
        "title": "Audit Entfernung", "description": "", "visibility": "members", "price_mode": "variable",
        "order_opens_at": timezone.now(), "order_closes_at": timezone.now() + timedelta(days=1),
        "payment_due_mode": "days_after_confirmation", "payment_due_on": None, "payment_due_days": 7,
    })
    added = services.add_campaign_product(request, draft.pk, 0, {
        "product": product, "fixed_unit_price_cents": None, "min_quantity": 1,
        "max_quantity": None, "position": 0, "tiers": [(1, 500), (5, 450)],
    })
    draft.refresh_from_db()
    services.remove_campaign_product(request, draft.pk, added.pk, draft.revision)
    remove_audit = OrderAudit.objects.get(campaign=draft, action="campaign_product_removed")
    assert remove_audit.details["product_name"] == product.name
    remove_entry = audit_history.order_entries([remove_audit])[0]
    remove_notes = " ".join(note["value"] for note in remove_entry["notes"])
    assert product.name in remove_notes and "Staffeln" in remove_notes
    assert "{" not in remove_notes and "[" not in remove_notes
    assert category.name and supplier.name


def test_offline_view_reaches_scope_hint_and_400_error(local_cms):
    manager, client = account("orders-review-offline", ORDERS_MANAGE, MEMBERS_READ, MEMBERS_MANAGE)
    campaign = make_campaign(manager, client, title="Offline Prüfung", fixed_price_cents=500)
    campaign_scoped, campaign_client = account(
        "orders-review-offline-scope", ORDERS_MANAGE, scope=("orders", str(campaign.pk)),
    )
    url = reverse("orders_admin:order_create")
    scope_response = campaign_client.get(url, {"campaign": campaign.pk})
    assert scope_response.status_code == HTTPStatus.OK
    assert "Mitgliederdaten sind ohne frischen Mitglieder-Scope nicht sichtbar.".encode() in scope_response.content
    member_scoped, member_client = account("orders-review-offline-member", ORDERS_MANAGE, MEMBERS_READ)
    inactive = make_member("orders-review-offline-inactive", active=False)[1]
    bad_response = member_client.get(url, {"campaign": campaign.pk, "member": inactive.pk})
    assert bad_response.status_code == HTTPStatus.BAD_REQUEST
    assert b"nicht freigegeben" in bad_response.content
    assert campaign_scoped is not None and member_scoped is not None


def test_catalog_admin_titles_and_empty_colspans_match_kind(local_cms):
    manager, client = account("orders-review-templates", ORDERS_MANAGE)
    request = request_for(manager, client)
    category = services.create_catalog(request, "category", {
        "name": "Titelkategorie", "description": "", "is_active": True,
    })
    create_url = reverse("orders_admin:catalog_create", kwargs={"kind": "category"})
    create_html = client.get(create_url).content
    assert b"<title>Kategorie anlegen" in create_html
    edit_url = reverse("orders_admin:catalog_edit", kwargs={"kind": "category", "entity_id": category.pk})
    edit_html = client.get(edit_url).content
    assert b"<title>Kategorie bearbeiten" in edit_html
    expected = {"category": "3", "supplier": "3", "unit": "4", "product": "6"}
    for kind, colspan in expected.items():
        response = client.get(reverse("orders_admin:catalog_list", kwargs={"kind": kind}), {"q": "zzznomatch"})
        assert response.status_code == HTTPStatus.OK
        assert f'colspan="{colspan}"'.encode() in response.content


def test_order_and_campaign_templates_show_snapshot_and_finalization_only_when_applicable(local_cms):
    manager, client = account("orders-review-templates-orders", ORDERS_MANAGE, MEMBERS_READ, MEMBERS_MANAGE)
    approve_orders("ORDINARY", True, actor=manager)
    user, member, member_client = make_member("orders-review-template-member")
    variable = make_campaign(
        manager, client, title="Vorlage Variabel", price_mode="variable", tiers=((1, 500),),
    )
    row = CampaignProduct.objects.get(campaign=variable)
    reserved = services.create_own_order(
        request_for(user, member_client), variable.pk, {str(row.pk): 1}, submission_id=uuid4(),
        preview_token=order_preview_token(variable, member, {str(row.pk): 1}),
    )
    reserved_html = client.get(
        reverse("orders_admin:order_detail", kwargs={"order_id": reserved.pk}),
    ).content
    assert b"Forderungsreferenz" not in reserved_html
    assert b"Snapshot" not in reserved_html
    assert "Verbindlich bestellt (Preis ausstehend)".encode() in reserved_html
    assert "Voraussichtlicher Rechnungsbetrag".encode() in reserved_html
    assert "von 5,00 € bis 5,00 €".encode() in reserved_html
    fixed = make_campaign(manager, client, title="Vorlage Fix", fixed_price_cents=500)
    fixed_row = CampaignProduct.objects.get(campaign=fixed)
    confirmed = services.create_own_order(
        request_for(user, member_client), fixed.pk, {str(fixed_row.pk): 1}, submission_id=uuid4(),
    )
    confirmed_html = client.get(
        reverse("orders_admin:order_detail", kwargs={"order_id": confirmed.pk}),
    ).content
    assert b"Forderungsreferenz" in confirmed_html and b"Snapshot" in confirmed_html
    fixed_campaign_html = client.get(
        reverse("orders_admin:campaign_detail", kwargs={"campaign_id": fixed.pk}),
    ).content
    assert b"Preisfeststellung" not in fixed_campaign_html
    variable_campaign_html = client.get(
        reverse("orders_admin:campaign_detail", kwargs={"campaign_id": variable.pk}),
    ).content
    assert b"Preisfeststellung" in variable_campaign_html


def test_service_validates_inactive_catalog_relations_and_tier_rules(local_cms):
    manager, client = account("orders-review-validation", ORDERS_MANAGE)
    request = request_for(manager, client)
    relations = _catalog_with_inactive_relations(manager, client)
    for field, inactive_key in (
        ("category", "inactive_category"), ("unit", "inactive_unit"), ("supplier", "inactive_supplier"),
    ):
        with pytest.raises(ValidationError, match="inaktiv"):
            services.create_catalog(
                request, "product", _product_payload(f"Falsch {field}", relations, **{field: relations[inactive_key]}),
            )
    product = services.create_catalog(request, "product", _product_payload("Gültiges Produkt", relations))
    now = timezone.now()
    campaign = services.create_campaign(request, {
        "title": "Staffelprüfung", "description": "", "visibility": "members", "price_mode": "variable",
        "order_opens_at": now, "order_closes_at": now + timedelta(days=1),
        "payment_due_mode": "days_after_confirmation", "payment_due_on": None, "payment_due_days": 7,
    })
    base = {
        "product": product, "fixed_unit_price_cents": None, "min_quantity": 1,
        "max_quantity": 5, "position": 0,
    }
    with pytest.raises(ValidationError, match="nicht ansteigen"):
        services.add_campaign_product(request, campaign.pk, 0, {**base, "tiers": [(1, 100), (5, 120)]})
    with pytest.raises(ValidationError, match="Höchstmenge"):
        services.add_campaign_product(request, campaign.pk, 0, {**base, "tiers": [(1, 100), (10, 90)]})
    with pytest.raises(ValidationError, match="Menge 1"):
        services.add_campaign_product(request, campaign.pk, 0, {**base, "tiers": [(5, 100)]})
    services.add_campaign_product(request, campaign.pk, 0, {**base, "tiers": [(1, 100), (5, 100)]})


def test_admin_order_list_payment_filters(local_cms):
    manager, client = account("orders-review-payment-filter", ORDERS_MANAGE, MEMBERS_READ, MEMBERS_MANAGE)
    approve_orders("ORDINARY", True, actor=manager)
    user, member, member_client = make_member("orders-review-payment-filter-member")
    future = make_campaign(
        manager, client, title="Zahlung offen", fixed_price_cents=100,
        due_on=timezone.localdate() + timedelta(days=5),
    )
    future_row = CampaignProduct.objects.get(campaign=future)
    open_user, _open_member, open_client = make_member("orders-review-payment-filter-open")
    open_order = services.create_own_order(
        request_for(open_user, open_client), future.pk, {str(future_row.pk): 1}, submission_id=uuid4(),
    )
    partial_order = services.create_own_order(
        request_for(user, member_client), future.pk, {str(future_row.pk): 1}, submission_id=uuid4(),
    )
    payment = ledger.record_manual_payment(
        member=member, source="synthetic", reference="review-partial", amount_cents=PARTIAL_PAYMENT_CENTS,
        method="bank", reason="Teilzahlung", actor=manager,
    )
    ledger.allocate(
        payment=payment, receivable=partial_order.payment_receivable, source="synthetic",
        reference="review-alloc", amount_cents=PARTIAL_PAYMENT_CENTS, reason="Teilzahlung", actor=manager,
    )
    overdue = make_campaign(
        manager, client, title="Überfällig", fixed_price_cents=200,
        due_on=timezone.localdate() - timedelta(days=2),
    )
    overdue_row = CampaignProduct.objects.get(campaign=overdue)
    overdue_order = services.create_own_order(
        request_for(user, member_client), overdue.pk, {str(overdue_row.pk): 1}, submission_id=uuid4(),
    )
    paid_campaign, paid_order = _create_fixed_order(
        manager, client, user, member_client, "Bezahlt", fixed_price_cents=300,
    )
    payment_full = ledger.record_manual_payment(
        member=member, source="synthetic", reference="review-paid", amount_cents=paid_order.total_cents,
        method="bank", reason="Vollzahlung", actor=manager,
    )
    ledger.allocate(
        payment=payment_full, receivable=paid_order.payment_receivable, source="synthetic",
        reference="review-paid-alloc", amount_cents=paid_order.total_cents, reason="Vollzahlung", actor=manager,
    )
    reserved_campaign = make_campaign(
        manager, client, title="Reserviert", price_mode="variable", tiers=((1, 400),),
    )
    reserved_row = CampaignProduct.objects.get(campaign=reserved_campaign)
    reserved_order = services.create_own_order(
        request_for(user, member_client), reserved_campaign.pk, {str(reserved_row.pk): 1}, submission_id=uuid4(),
        preview_token=order_preview_token(reserved_campaign, member, {str(reserved_row.pk): 1}),
    )
    url = reverse("orders_admin:order_list")
    assert _page_order_numbers(client.get(url, {"payment": "paid"})) == {paid_order.order_number}
    assert _page_order_numbers(client.get(url, {"payment": "reserved"})) == {reserved_order.order_number}
    assert _page_order_numbers(client.get(url, {"payment": "overdue"})) == {overdue_order.order_number}
    assert _page_order_numbers(client.get(url, {"payment": "open"})) == {
        open_order.order_number, partial_order.order_number, overdue_order.order_number,
    }
    assert _page_order_numbers(client.get(url, {"payment": "all"})) == {
        open_order.order_number, partial_order.order_number, overdue_order.order_number,
        paid_order.order_number, reserved_order.order_number,
    }
    assert paid_campaign and future and overdue and reserved_campaign and open_order


def test_two_client_stale_order_edit_post(local_cms):
    manager, client = account("orders-review-stale", ORDERS_MANAGE, MEMBERS_READ, MEMBERS_MANAGE)
    approve_orders("ORDINARY", True, actor=manager)
    user, member, member_client = make_member("orders-review-stale-member")
    campaign = make_campaign(manager, client, title="Stale", price_mode="variable", tiers=((1, 500),))
    row = CampaignProduct.objects.get(campaign=campaign)
    order = services.create_own_order(
        request_for(user, member_client), campaign.pk, {str(row.pk): 1}, submission_id=uuid4(),
        preview_token=order_preview_token(campaign, member, {str(row.pk): 1}),
    )
    edit_url = reverse("orders:order_edit", kwargs={"order_id": order.pk})
    first_client, second_client = Client(), Client()
    first_client.force_login(user)
    second_client.force_login(user)
    assert first_client.get(edit_url).status_code == HTTPStatus.OK
    assert second_client.get(edit_url).status_code == HTTPStatus.OK
    first_quantities = {str(row.pk): str(QUANTITY_AFTER_FIRST_EDIT)}
    first_token = amendment_preview_token(
        request_for(user, member_client), order, first_quantities,
    )
    first = first_client.post(edit_url, {
        "expected": 0, f"qty_{row.pk.hex}": str(QUANTITY_AFTER_FIRST_EDIT), "reason": "Erste Änderung",
        "preview_token": first_token,
    })
    assert first.status_code == HTTPStatus.FOUND
    second = second_client.post(edit_url, {
        "expected": 0, f"qty_{row.pk.hex}": "4", "reason": "Veraltete Änderung",
    })
    assert second.status_code == HTTPStatus.BAD_REQUEST
    order.refresh_from_db()
    assert order.revision == 1 and order.items.get().quantity == QUANTITY_AFTER_FIRST_EDIT
    assert OrderAudit.objects.filter(order=order, action="order_updated").count() == 1
