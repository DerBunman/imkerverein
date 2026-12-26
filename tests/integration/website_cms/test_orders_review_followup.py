"""Regression tests for the second independent review round on B05 orders."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from http import HTTPStatus
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import close_old_connections, connections
from django.urls import reverse
from django.utils import timezone

from accounts.models import DirectPermissionGrant
from accounts.permissions import PermissionCode
from fulfillment import selectors as fulfillment_selectors
from fulfillment import services as fulfillment_services
from fulfillment.models import OrderPickup, OrderPickupLine
from orders import selectors, services
from orders.models import (
    Campaign,
    CampaignProduct,
    Order,
    OrderAmendment,
    OrderAudit,
    OrderItem,
    OrderItemCorrection,
    OrderShortfallCredit,
    apply_effective_quantities,
)
from payments import balances, captures, integrity, ledger
from payments.models import AllocationRelease, Receivable, ReceivableAdjustment

from .helpers import account
from .orders_helpers import (
    MEMBERS_MANAGE,
    MEMBERS_READ,
    ORDERS_MANAGE,
    advance_to_fulfilling,
    amendment_preview_token,
    approve_orders,
    finalization_preview_token,
    make_campaign,
    make_catalog,
    make_member,
    order_preview_token,
    request_for,
    shortfall_preview_token,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]


def _admin(name="orders-followup-admin"):
    manager, client = account(
        name, ORDERS_MANAGE, MEMBERS_READ, MEMBERS_MANAGE, PermissionCode.PAYMENTS_MANAGE,
    )
    approve_orders("ORDINARY", True, actor=manager)
    return manager, client, request_for(manager, client)


def _fixed_order(manager, client, name, *, price=1000, quantity=4, title_prefix="Followup"):
    member_user, member, member_client = make_member(name)
    campaign = make_campaign(
        manager, client, title=f"{title_prefix} {name}", fixed_price_cents=price,
        max_quantity=50, suffix=f"-{name}",
    )
    row = CampaignProduct.objects.get(campaign=campaign)
    order = services.create_own_order(
        request_for(member_user, member_client), campaign.pk, {str(row.pk): quantity},
        submission_id=uuid4(),
    )
    campaign = advance_to_fulfilling(request_for(manager, client), campaign)
    return campaign, row, member_user, member, member_client, order


def _credit_shortfall(request, order_id, expected, quantities, submission_id, reason, **kwargs):
    kwargs.setdefault("short_delivery_reference", "Lieferschein synthetisch")
    kwargs.setdefault("final_short_delivery_confirmed", True)
    return services.credit_shortfall(
        request, order_id, expected, quantities, submission_id, reason, **kwargs,
    )


def _shortfall_preview(request, order_id, expected, quantities, submission_id, reason, **kwargs):
    kwargs.setdefault("short_delivery_reference", "Lieferschein synthetisch")
    kwargs.setdefault("final_short_delivery_confirmed", True)
    return services.shortfall_credit_preview(
        request, order_id, expected, quantities, submission_id, reason, **kwargs,
    )


def _shortfall_credit(admin_request, order, row, quantity, submission, reason="Fehlmenge"):
    return _credit_shortfall(
        admin_request, order.pk, order.revision, {str(row.pk): quantity}, submission, reason,
        release_token=shortfall_preview_token(
            admin_request, order, {str(row.pk): quantity}, submission, reason,
        ),
    )


def test_finalization_blocks_mixed_legacy_and_binding_orders_until_resolved(local_cms):
    manager, client, admin_request = _admin("orders-followup-mixed")
    member_user, member, member_client = make_member("orders-followup-mixed-member")
    campaign = make_campaign(
        manager, client, title="Mischbestand", price_mode="variable",
        tiers=((1, 1000), (5, 800)), max_quantity=20,
    )
    row = CampaignProduct.objects.get(campaign=campaign)
    binding_order = services.create_own_order(
        request_for(member_user, member_client), campaign.pk, {str(row.pk): 2},
        submission_id=uuid4(),
        preview_token=order_preview_token(campaign, member, {str(row.pk): 2}),
    )
    legacy_order = Order.objects.create(
        order_number="SB-MIX-LEGACY", member=member, campaign=campaign, status="reserved",
        pickup_status="not_ready", source="member", binding=False, created_by=manager, revision=0,
    )
    OrderItem.objects.create(
        order=legacy_order, campaign_product=row, product_name=row.product.name,
        category_name=row.product.category.name, supplier_name=row.product.supplier.name,
        unit_name=row.product.unit.name, unit_abbreviation=row.product.unit.abbreviation,
        quantity=1,
    )
    campaign.refresh_from_db()
    services.close_campaign(admin_request, campaign.pk, campaign.revision)
    campaign.refresh_from_db()
    with pytest.raises(ValidationError, match="Altreservierungen"):
        services.finalize_campaign_preview(admin_request, campaign.pk, campaign.revision)
    with pytest.raises(ValidationError, match="Altreservierungen"):
        services.finalize_campaign_prices(admin_request, campaign.pk, campaign.revision)
    campaign.refresh_from_db()
    row.refresh_from_db()
    binding_order.refresh_from_db()
    legacy_order.refresh_from_db()
    assert campaign.prices_finalized_at is None
    assert row.final_unit_price_cents is None and row.final_total_quantity is None
    assert binding_order.status == "reserved" and legacy_order.status == "reserved"
    assert not Receivable.objects.exists()
    assert not OrderAudit.objects.filter(action__in={"campaign_prices_finalized", "order_confirmed"}).exists()
    assert legacy_order.status_display == "Unverbindlicher Altbestand (Preis ausstehend)"
    assert "Verbindlich bestellt" not in legacy_order.status_display
    legacy_url = reverse("orders_admin:order_detail", kwargs={"order_id": legacy_order.pk})
    legacy_html = client.get(legacy_url).content.decode()
    assert "Unverbindlicher Altbestand (Preis ausstehend)" in legacy_html
    assert "Verbindlich bestellt (Preis ausstehend)" not in legacy_html
    member_url = reverse("orders:order_detail", kwargs={"order_id": legacy_order.pk})
    assert "Unverbindlicher Altbestand (Preis ausstehend)" in member_client.get(member_url).content.decode()
    # Resolve by cancelling the legacy reservation; the binding order finalizes alone.
    services.cancel_offline_order(admin_request, legacy_order.pk, legacy_order.revision, "Altreservierung storniert")
    campaign.refresh_from_db()
    services.finalize_campaign_prices(
        admin_request, campaign.pk, campaign.revision,
        preview_token=finalization_preview_token(admin_request, campaign),
    )
    campaign.refresh_from_db()
    row.refresh_from_db()
    binding_order.refresh_from_db()
    legacy_order.refresh_from_db()
    assert campaign.prices_finalized_at is not None
    assert row.final_total_quantity == 2
    assert binding_order.status == "confirmed"
    assert legacy_order.status == "cancelled" and legacy_order.payment_receivable_id is None


def test_finalization_preview_binds_prices_receivables_due_date_and_today(local_cms):
    manager, client, admin_request = _admin("orders-followup-finalize")
    member_user, member, member_client = make_member("orders-followup-finalize-member")
    campaign = make_campaign(
        manager, client, title="Finalisierungsvorschau", price_mode="variable",
        tiers=((1, 1000), (5, 800)), max_quantity=20,
        due_mode="days_after_confirmation", due_days=5,
    )
    row = CampaignProduct.objects.get(campaign=campaign)
    order = services.create_own_order(
        request_for(member_user, member_client), campaign.pk, {str(row.pk): 2},
        submission_id=uuid4(),
        preview_token=order_preview_token(campaign, member, {str(row.pk): 2}),
    )
    campaign.refresh_from_db()
    services.close_campaign(admin_request, campaign.pk, campaign.revision)
    campaign.refresh_from_db()
    detail_url = reverse("orders_admin:campaign_detail", kwargs={"campaign_id": campaign.pk})
    page = client.get(detail_url)
    assert page.status_code == HTTPStatus.OK
    preview = page.context["finalization_preview"]
    assert preview["product_rows"][0]["total_quantity"] == 2
    assert preview["product_rows"][0]["unit_price_label"] == "10,00 €"
    assert preview["orders"][0]["order_number"] == order.order_number
    assert preview["orders"][0]["total_label"] == "20,00 €"
    due_on = timezone.localdate() + timedelta(days=5)
    assert preview["orders"][0]["due_on"] == due_on
    html = page.content.decode()
    assert "Vorschau Endpreise und Forderungen" in html
    assert order.order_number in html and due_on.strftime("%d.%m.%Y") in html
    assert 'name="preview_token"' in html
    token = preview["preview_token"]
    with pytest.raises(ValidationError, match="Vorschau"):
        services.finalize_campaign_prices(admin_request, campaign.pk, campaign.revision)
    # Changed order/campaign revision with old token fails closed.
    with pytest.raises(ValidationError, match="inzwischen geändert"):
        services.finalize_campaign_prices(
            admin_request, campaign.pk, campaign.revision - 1, preview_token=token,
        )
    # Day change alters relative due dates and must reject the old preview.
    tomorrow = timezone.localdate() + timedelta(days=1)
    with patch("orders.services.timezone.localdate", return_value=tomorrow), pytest.raises(
        ValidationError, match="veraltet",
    ):
        services.finalize_campaign_prices(
            admin_request, campaign.pk, campaign.revision, preview_token=token,
        )
    campaign.refresh_from_db()
    row.refresh_from_db()
    order.refresh_from_db()
    assert campaign.prices_finalized_at is None and row.final_unit_price_cents is None
    assert order.status == "reserved" and not Receivable.objects.exists()
    assert not OrderAudit.objects.filter(campaign=campaign, action="campaign_prices_finalized").exists()
    # Changed payment due days with unchanged revision also invalidates the token.
    Campaign.objects.filter(pk=campaign.pk).update(payment_due_days=9)
    campaign.refresh_from_db()
    with pytest.raises(ValidationError, match="veraltet"):
        services.finalize_campaign_prices(
            admin_request, campaign.pk, campaign.revision, preview_token=token,
        )
    campaign.refresh_from_db()
    assert campaign.prices_finalized_at is None and not Receivable.objects.exists()
    services.finalize_campaign_prices(
        admin_request, campaign.pk, campaign.revision,
        preview_token=finalization_preview_token(admin_request, campaign),
    )
    order.refresh_from_db()
    campaign.refresh_from_db()
    assert campaign.prices_finalized_at is not None
    assert order.status == "confirmed"
    assert order.due_on == timezone.localdate() + timedelta(days=9)


def test_shortfall_release_requires_payment_permission_provider_capture_and_plan_binding(local_cms):
    manager, client, admin_request = _admin("orders-followup-release")
    campaign, row, _user, member, _member_client, order = _fixed_order(
        manager, client, "orders-followup-release-member", price=500, quantity=4,
    )
    payment = ledger.record_manual_payment(
        member=member, source="synthetic", reference="followup-release-pay", amount_cents=1500,
        method="bank", reason="Teilzahlung", actor=manager,
    )
    ledger.allocate(
        payment=payment, receivable=order.payment_receivable, source="synthetic",
        reference="followup-release-alloc", amount_cents=1500, reason="Teilzahlung", actor=manager,
    )
    no_finance, no_finance_client = account(
        "orders-followup-release-no-finance", ORDERS_MANAGE, MEMBERS_READ, MEMBERS_MANAGE,
    )
    no_finance_request = request_for(no_finance, no_finance_client)
    submission = uuid4()
    quantities = {str(row.pk): 2}
    with pytest.raises(PermissionDenied):
        _shortfall_preview(
            no_finance_request, order.pk, order.revision, quantities, submission, "Plan",
        )
    finance_token = shortfall_preview_token(
        admin_request, order, quantities, submission, "Plan",
    )
    with pytest.raises(PermissionDenied):
        _credit_shortfall(
            no_finance_request, order.pk, order.revision, quantities, submission, "Plan",
            release_token=finance_token,
        )
    assert OrderShortfallCredit.objects.count() == 0
    assert not AllocationRelease.objects.exists()
    assert not ReceivableAdjustment.objects.exists()
    assert not OrderAudit.objects.filter(order=order, action="order_shortfall_credited").exists()

    # Provider capture allocations are not auto-releasable and fail closed when blocking.
    capture_order = _fixed_order(
        manager, client, "orders-followup-capture", price=500, quantity=4,
        title_prefix="Capture",
    )[5]
    capture_campaign = Campaign.objects.get(pk=capture_order.campaign_id)
    capture_row = CampaignProduct.objects.get(campaign=capture_campaign)
    captures.expect(
        member=capture_order.member, provider="synthetic", order_reference="followup-capture-order",
        amount_cents=1500, recipient_reference="followup-recipient", actor=manager,
    )
    capture_payment = captures.record_verified_capture(
        provider="synthetic", order_reference="followup-capture-order",
        capture_reference="followup-capture-ref", amount_cents=1500, currency="EUR",
        recipient_reference="followup-recipient", actor=manager,
    )
    assert capture_payment.method == "capture"
    ledger.allocate(
        payment=capture_payment, receivable=capture_order.payment_receivable, source="synthetic",
        reference="followup-capture-alloc", amount_cents=1500, reason="Capture-Zuordnung", actor=manager,
    )
    with pytest.raises(ValidationError, match="nicht freigabefähige"):
        _shortfall_preview(
            admin_request, capture_order.pk, capture_order.revision,
            {str(capture_row.pk): 2}, uuid4(), "Capture",
        )
    assert not OrderShortfallCredit.objects.filter(order=capture_order).exists()
    assert capture_campaign.status == "fulfilling"

    # Donation-bound manual payment is also treated fail-closed for automatic release.
    donation_campaign, donation_row, _u, donation_member, _c, donation_order = _fixed_order(
        manager, client, "orders-followup-donation", price=500, quantity=4,
        title_prefix="Donation",
    )
    donation_payment = ledger.record_manual_payment(
        member=donation_member, source="synthetic", reference="followup-donation-pay",
        amount_cents=1500, method="bank", donation_cents=200, reason="Mit Spende",
        actor=manager,
    )
    ledger.allocate(
        payment=donation_payment, receivable=donation_order.payment_receivable,
        source="synthetic", reference="followup-donation-alloc", amount_cents=1300,
        reason="Spendenanteil bleibt gebunden", actor=manager,
    )
    with pytest.raises(ValidationError, match="nicht freigabefähige"):
        _shortfall_preview(
            admin_request, donation_order.pk, donation_order.revision,
            {str(donation_row.pk): 2}, uuid4(), "Spende",
        )
    assert donation_campaign and not OrderShortfallCredit.objects.filter(order=donation_order).exists()

    # Plan change between preview and POST invalidates the token without any ledger/audit change.
    plan_campaign, plan_row, _pu, plan_member, _pc, plan_order = _fixed_order(
        manager, client, "orders-followup-plan", price=500, quantity=4,
        title_prefix="Plan",
    )
    old_payment = ledger.record_manual_payment(
        member=plan_member, source="synthetic", reference="followup-plan-old",
        amount_cents=700, method="bank", reason="Alt", actor=manager,
    )
    ledger.allocate(
        payment=old_payment, receivable=plan_order.payment_receivable, source="synthetic",
        reference="followup-plan-old-alloc", amount_cents=700, reason="Alt", actor=manager,
    )
    plan_submission = uuid4()
    plan_quantities = {str(plan_row.pk): 3}
    old_preview = _shortfall_preview(
        admin_request, plan_order.pk, plan_order.revision, plan_quantities,
        plan_submission, "Planänderung",
    )
    assert len(old_preview["release_plan"]) == 1 and old_preview["release_plan"][0][2] == 200
    assert old_preview["release_plan_rows"][0]["release_label"] == "2,00 €"
    new_payment = ledger.record_manual_payment(
        member=plan_member, source="synthetic", reference="followup-plan-new",
        amount_cents=500, method="bank", reason="Neu", actor=manager,
    )
    ledger.allocate(
        payment=new_payment, receivable=plan_order.payment_receivable, source="synthetic",
        reference="followup-plan-new-alloc", amount_cents=500, reason="Neu", actor=manager,
    )
    with pytest.raises(ValidationError, match="Vorschau oder der Freigabeplan"):
        _credit_shortfall(
            admin_request, plan_order.pk, plan_order.revision, plan_quantities,
            plan_submission, "Planänderung", release_token=old_preview["release_token"],
        )
    assert not AllocationRelease.objects.filter(source="orders:shortfall").exists()
    assert not OrderShortfallCredit.objects.filter(order=plan_order).exists()
    assert not OrderAudit.objects.filter(order=plan_order, action="order_shortfall_credited").exists()
    fresh_preview = _shortfall_preview(
        admin_request, plan_order.pk, plan_order.revision, plan_quantities,
        plan_submission, "Planänderung",
    )
    assert fresh_preview["release_plan"] != old_preview["release_plan"]
    _credit_shortfall(
        admin_request, plan_order.pk, plan_order.revision, plan_quantities,
        plan_submission, "Planänderung", release_token=fresh_preview["release_token"],
    )
    assert OrderShortfallCredit.objects.filter(order=plan_order).count() == 1
    assert balances.liability(plan_order.payment_receivable) == 2000 - 1500
    assert integrity.scan() == {}
    assert plan_campaign and plan_submission


def test_shortfall_and_pickup_semantics_ten_ordered_eight_picked_two_shortfall(local_cms):
    manager, client, admin_request = _admin("orders-followup-pickup")
    _campaign, _row, _u, _member, _c, order = _fixed_order(
        manager, client, "orders-followup-pickup-member", price=1000, quantity=10,
        title_prefix="Pickup",
    )
    item = order.items.get()
    services.mark_pickup_ready(admin_request, order.pk, order.revision)
    order.refresh_from_db()
    fulfillment_services.record_pickup(
        admin_request, order.pk, order.revision, {str(item.pk): 8}, submission_id=uuid4(),
    )
    order.refresh_from_db()
    assert order.status == "confirmed" and order.pickup_status == "ready"
    projection = fulfillment_selectors.decorate_order_items(order, list(order.items.all()))
    assert projection["total_picked"] == 8 and projection["total_open"] == 2
    assert projection["items"][0].open_quantity == 2
    with pytest.raises(ValidationError, match="offene Menge"):
        _credit_shortfall(
            admin_request, order.pk, order.revision, {str(_row.pk): 3}, uuid4(), "Zu viel",
        )
    credit_submission = uuid4()
    _credit_shortfall(
        admin_request, order.pk, order.revision, {str(_row.pk): 2}, credit_submission, "2 fehlend",
        release_token=shortfall_preview_token(
            admin_request, order, {str(_row.pk): 2}, credit_submission, "2 fehlend",
        ),
    )
    order.refresh_from_db()
    projection = fulfillment_selectors.decorate_order_items(order, list(order.items.all()))
    assert projection["total_picked"] == 8 and projection["total_credited"] == 2
    assert projection["total_open"] == 0 and projection["items"][0].open_quantity == 0
    assert projection["items"][0].credited_quantity == 2
    services.mark_collected(admin_request, order.pk, order.revision, note="Fehlmenge anerkannt")
    order.refresh_from_db()
    assert order.status == "fulfilled" and order.pickup_status == "shortfall"
    assert order.status_display == "Fehlmenge ausgeglichen"
    assert OrderPickup.objects.filter(order=order).count() == 1
    assert sum(
        OrderPickupLine.objects.filter(pickup__order=order).values_list("quantity_delta", flat=True),
    ) == 8
    assert not OrderAudit.objects.filter(order=order, action="order_collected").exists()
    audit = OrderAudit.objects.get(order=order, action="order_shortfall_settled")
    assert audit.details["items"][0]["credited_quantity"] == 2
    assert audit.details["open_total"] == 0
    projection = fulfillment_selectors.decorate_order_items(order, list(order.items.all()))
    assert projection["total_picked"] == 8 and projection["total_open"] == 0
    # Fully picked orders reject any shortfall credit.
    full_campaign, full_row, _fu, full_member, _fc, full_order = _fixed_order(
        manager, client, "orders-followup-picked", price=500, quantity=2,
        title_prefix="Picked",
    )
    services.mark_pickup_ready(admin_request, full_order.pk, full_order.revision)
    full_order.refresh_from_db()
    services.mark_collected(admin_request, full_order.pk, full_order.revision, note="Voll abgeholt")
    full_order.refresh_from_db()
    assert full_order.status == "fulfilled"
    with pytest.raises(ValidationError, match="vollständig abgeholt"):
        _shortfall_preview(
            admin_request, full_order.pk, full_order.revision, {str(full_row.pk): 1},
            uuid4(), "Nach Abholung",
        )
    assert full_campaign and full_member and integrity.scan() == {}

    # Credited quantities cap pickups/corrections and completion works without fictional pickups.
    credit_first_campaign, credit_row, _cu, _cm, _cc, credit_order = _fixed_order(
        manager, client, "orders-followup-credit-first", price=500, quantity=10,
        title_prefix="CreditFirst",
    )
    services.mark_pickup_ready(admin_request, credit_order.pk, credit_order.revision)
    credit_order.refresh_from_db()
    _shortfall_credit(admin_request, credit_order, credit_row, 2, uuid4(), "Vorab-Fehlmenge")
    credit_order.refresh_from_db()
    credit_item = credit_order.items.get()
    with pytest.raises(ValidationError, match="bestellte Menge"):
        fulfillment_services.record_pickup(
            admin_request, credit_order.pk, credit_order.revision, {str(credit_item.pk): 9},
            submission_id=uuid4(),
        )
    fulfillment_services.record_pickup(
        admin_request, credit_order.pk, credit_order.revision, {str(credit_item.pk): 8},
        submission_id=uuid4(),
    )
    credit_order.refresh_from_db()
    assert credit_order.status == "fulfilled" and credit_order.pickup_status == "shortfall"
    with pytest.raises(ValidationError, match="bestellte Menge"):
        fulfillment_services.correct_pickup(
            admin_request, credit_order.pk, credit_order.revision, {str(credit_item.pk): 1},
            reason="Über Abholgrenze", submission_id=uuid4(),
        )
    assert credit_first_campaign and integrity.scan() == {}


def test_catalog_snapshot_preserved_on_confirmed_corrections_and_preview_tokens(local_cms):
    manager, client, admin_request = _admin("orders-followup-snapshot")
    member_user, member, member_client = make_member("orders-followup-snapshot-member")
    category, unit, supplier, product = make_catalog(manager, client, suffix="-snapshot")
    old_names = (product.name, supplier.name, category.name, unit.name)
    campaign = make_campaign(
        manager, client, title="Snapshot Fix", product=product, fixed_price_cents=500,
        max_quantity=20, suffix="-snapshot-fix",
    )
    row = CampaignProduct.objects.get(campaign=campaign)
    order = services.create_own_order(
        request_for(member_user, member_client), campaign.pk, {str(row.pk): 4}, submission_id=uuid4(),
    )
    campaign.refresh_from_db()
    services.close_campaign(admin_request, campaign.pk, campaign.revision)
    edit_url = reverse("orders_admin:order_edit", kwargs={"order_id": order.pk})
    detail_url = reverse("orders_admin:order_detail", kwargs={"order_id": order.pk})
    assert "Bestellung korrigieren" in client.get(detail_url).content.decode()
    assert client.get(edit_url).status_code == HTTPStatus.OK
    # Catalog changes must not alter original snapshots or later projections.
    services.update_catalog(admin_request, "product", product.pk, 0, {
        "name": "Neues Produkt", "description": product.description, "category": category,
        "unit": unit, "supplier": supplier, "is_active": True,
    })
    services.update_catalog(admin_request, "supplier", supplier.pk, 0, {
        "name": "Neuer Lieferant", "note": supplier.note, "is_active": True,
    })
    services.update_catalog(admin_request, "category", category.pk, 0, {
        "name": "Neue Kategorie", "description": "", "is_active": True,
    })
    services.update_catalog(admin_request, "unit", unit.pk, 0, {
        "name": "Neue Einheit", "abbreviation": "NE", "is_active": True,
    })
    direct = client.post(edit_url, {
        "expected": order.revision, f"qty_{row.pk.hex}": "6", "reason": "Ohne Vorschau",
    })
    assert direct.status_code == HTTPStatus.BAD_REQUEST
    order.refresh_from_db()
    assert order.total_cents == 2000 and order.items.get().quantity == 4
    preview = client.post(edit_url, {
        "action": "preview", "expected": order.revision, f"qty_{row.pk.hex}": "6",
        "reason": "Mehr bestellt",
    })
    assert preview.status_code == HTTPStatus.OK
    preview_html = preview.content.decode()
    assert "30,00 €" in preview_html and "Vorschau berechnen" in preview_html
    preview_token = preview.context["preview_token"]
    assert preview_token
    stale = client.post(edit_url, {
        "action": "save", "expected": order.revision, f"qty_{row.pk.hex}": "5",
        "reason": "Abweichend", "preview_token": preview_token,
    })
    assert stale.status_code == HTTPStatus.BAD_REQUEST
    saved = client.post(edit_url, {
        "action": "save", "expected": order.revision, f"qty_{row.pk.hex}": "6",
        "reason": "Mehr bestellt", "preview_token": preview_token,
    })
    assert saved.status_code == HTTPStatus.FOUND
    order.refresh_from_db()
    original_item = order.items.get()
    assert order.total_cents == 3000 and order.revision == 1
    assert original_item.quantity == 4 and original_item.unit_price_cents == 500
    assert (original_item.product_name, original_item.supplier_name,
            original_item.category_name, original_item.unit_name) == old_names
    effective = apply_effective_quantities([original_item])[0]
    assert effective.effective_quantity == 6
    correction = OrderItemCorrection.objects.get(order_item=original_item)
    assert (correction.quantity_delta, correction.before_quantity, correction.after_quantity) == (2, 4, 6)
    assert correction.unit_price_cents == 500 and correction.amount_delta_cents == 1000
    amendment = OrderAmendment.objects.get(order=order)
    assert (amendment.total_before_cents, amendment.total_after_cents, amendment.delta_cents) == (
        2000, 3000, 1000,
    )
    assert amendment.reason == "Mehr bestellt" and amendment.source == "verwaltung"
    adjustment = ReceivableAdjustment.objects.get(receivable=order.payment_receivable, source="orders:amend")
    assert adjustment.reference == f"{order.order_number}:1" and adjustment.delta_cents == 1000
    audit = OrderAudit.objects.get(order=order, action="order_amended")
    assert audit.details["amendment_id"] == str(amendment.pk)
    assert audit.details["after"][0]["quantity"] == 6
    # Member and admin detail and aggregation keep historical snapshot dimensions.
    admin_html = client.get(detail_url).content.decode()
    member_html = member_client.get(reverse("orders:order_detail", kwargs={"order_id": order.pk})).content.decode()
    for text in (old_names[0], old_names[1], old_names[3]):
        assert text in admin_html and text in member_html
    assert "Neues Produkt" not in admin_html and "Neuer Lieferant" not in admin_html
    assert "Neues Produkt" not in member_html and "Neuer Lieferant" not in member_html
    rows = selectors.aggregation_rows(admin_request, campaign_id=str(campaign.pk))["rows"]
    snap = [entry for entry in rows if entry["product_name"] == old_names[0]]
    assert len(snap) == 1
    assert snap[0]["supplier_name"] == old_names[1]
    assert snap[0]["category_name"] == old_names[2]
    assert snap[0]["unit_name"] == old_names[3]
    assert snap[0]["confirmed"] == 6
    assert integrity.scan() == {}

    # Variable confirmed correction keeps snapshot too, and member/admin edit previews bind changes.
    variable = make_campaign(
        manager, client, title="Snapshot Variabel", product=product, price_mode="variable",
        tiers=((1, 1200), (5, 1000)), max_quantity=20, suffix="-snapshot-var",
    )
    vrow = CampaignProduct.objects.get(campaign=variable)
    variable_order = services.create_own_order(
        request_for(member_user, member_client), variable.pk, {str(vrow.pk): 5},
        submission_id=uuid4(),
        preview_token=order_preview_token(variable, member, {str(vrow.pk): 5}),
    )
    variable.refresh_from_db()
    services.close_campaign(admin_request, variable.pk, variable.revision)
    variable.refresh_from_db()
    services.finalize_campaign_prices(
        admin_request, variable.pk, variable.revision,
        preview_token=finalization_preview_token(admin_request, variable),
    )
    variable_order.refresh_from_db()
    vitem = variable_order.items.get()
    assert vitem.product_name == "Neues Produkt"  # confirmed after catalog change, snapshot is that name
    v_quantities = {str(vrow.pk): "4"}
    v_token = amendment_preview_token(admin_request, variable_order, v_quantities, admin=True)
    services.update_offline_order(
        admin_request, variable_order.pk, variable_order.revision, v_quantities,
        reason="Variabel korrigiert", preview_token=v_token,
    )
    variable_order.refresh_from_db()
    vitem.refresh_from_db()
    assert variable_order.total_cents == 4000 and vitem.quantity == 5
    assert vitem.product_name == "Neues Produkt" and vitem.unit_price_cents == 1000
    assert OrderItemCorrection.objects.filter(order_item=vitem).get().quantity_delta == -1

    # Member edit preview token and no-JS two-step before finalization.
    member_campaign = make_campaign(
        manager, client, title="Mitglied Vorschau", product=product, price_mode="variable",
        tiers=((1, 1200), (5, 1000)), max_quantity=20, suffix="-member-preview",
    )
    mrow = CampaignProduct.objects.get(campaign=member_campaign)
    member_order = services.create_own_order(
        request_for(member_user, member_client), member_campaign.pk, {str(mrow.pk): 2},
        submission_id=uuid4(),
        preview_token=order_preview_token(member_campaign, member, {str(mrow.pk): 2}),
    )
    member_edit_url = reverse("orders:order_edit", kwargs={"order_id": member_order.pk})
    edit_page = member_client.get(member_edit_url)
    assert edit_page.status_code == HTTPStatus.OK
    assert "Vorschau berechnen" in edit_page.content.decode()
    assert 'name="preview_token"' in edit_page.content.decode()
    no_preview = member_client.post(member_edit_url, {
        "action": "save", "expected": member_order.revision,
        f"qty_{mrow.pk.hex}": "3", "reason": "Ohne Vorschau",
    })
    assert no_preview.status_code == HTTPStatus.BAD_REQUEST
    member_order.refresh_from_db()
    assert apply_effective_quantities(list(member_order.items.all()))[0].effective_quantity == 2
    preview_response = member_client.post(member_edit_url, {
        "action": "preview", "expected": member_order.revision,
        f"qty_{mrow.pk.hex}": "3", "reason": "Mit Vorschau",
    })
    assert preview_response.status_code == HTTPStatus.OK
    assert "von 30,00 € bis 36,00 €" in preview_response.content.decode()
    member_token = preview_response.context["preview_token"]
    member_saved = member_client.post(member_edit_url, {
        "action": "save", "expected": member_order.revision,
        f"qty_{mrow.pk.hex}": "3", "reason": "Mit Vorschau", "preview_token": member_token,
    })
    assert member_saved.status_code == HTTPStatus.FOUND
    member_order.refresh_from_db()
    assert member_order.revision == 1
    assert apply_effective_quantities(list(member_order.items.all()))[0].effective_quantity == 3

    # Admin reserved variable edit also requires preview token.
    admin_order = services.create_offline_order(
        admin_request, member_campaign.pk, member.pk, {str(mrow.pk): 1}, reason="Offline",
        submission_id=uuid4(),
        preview_token=order_preview_token(member_campaign, member, {str(mrow.pk): 1}, source="offline"),
    )
    admin_edit_url = reverse("orders_admin:order_edit", kwargs={"order_id": admin_order.pk})
    admin_no_preview = client.post(admin_edit_url, {
        "expected": admin_order.revision, f"qty_{mrow.pk.hex}": "2", "reason": "Ohne Vorschau",
    })
    assert admin_no_preview.status_code == HTTPStatus.BAD_REQUEST
    admin_preview = client.post(admin_edit_url, {
        "action": "preview", "expected": admin_order.revision,
        f"qty_{mrow.pk.hex}": "2", "reason": "Mit Vorschau",
    })
    assert admin_preview.status_code == HTTPStatus.OK
    admin_token = admin_preview.context["preview_token"]
    admin_saved = client.post(admin_edit_url, {
        "action": "save", "expected": admin_order.revision,
        f"qty_{mrow.pk.hex}": "2", "reason": "Mit Vorschau", "preview_token": admin_token,
    })
    assert admin_saved.status_code == HTTPStatus.FOUND
    admin_order.refresh_from_db()
    assert admin_order.revision == 1


@pytest.mark.django_db(transaction=True)
def test_shortfall_and_pickup_race_stays_within_ordered_quantity(local_cms):
    manager, client, admin_request = _admin("orders-followup-race")
    _campaign, _row, _u, _member, _mc, order = _fixed_order(
        manager, client, "orders-followup-race-member", price=500, quantity=4,
        title_prefix="Race",
    )
    services.mark_pickup_ready(admin_request, order.pk, order.revision)
    order.refresh_from_db()
    item = order.items.get()
    quantities = {str(_row.pk): 3}
    submission = uuid4()
    token = shortfall_preview_token(
        admin_request, order, quantities, submission, "Race-Fehlmenge",
    )
    barrier = Barrier(2, timeout=10)

    def worker(kind):
        close_old_connections()
        try:
            barrier.wait()
            request = request_for(manager, client)
            try:
                if kind == "credit":
                    _credit_shortfall(
                        request, order.pk, order.revision, quantities, submission,
                        "Race-Fehlmenge", release_token=token,
                    )
                else:
                    fulfillment_services.record_pickup(
                        request, order.pk, order.revision, {str(item.pk): 3},
                        submission_id=uuid4(),
                    )
                return "won"
            except ValidationError:
                return "lost"
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = sorted(pool.map(worker, ("credit", "pickup")))
    assert results == ["lost", "won"]
    order.refresh_from_db()
    projection = fulfillment_selectors.decorate_order_items(order, list(order.items.all()))
    assert projection["total_picked"] + projection["total_credited"] <= 4
    assert projection["total_open"] >= 0
    credits = OrderShortfallCredit.objects.filter(order=order)
    pickups = OrderPickup.objects.filter(order=order, kind="handover")
    assert not (credits.exists() and pickups.exists())
    assert integrity.scan() == {}


def test_shortfall_http_replay_after_full_credit_without_offer_field(local_cms):
    manager, client, admin_request = _admin("orders-followup-replay")
    campaign, row, _u, _member, _mc, order = _fixed_order(
        manager, client, "orders-followup-replay-member", price=500, quantity=2,
    )
    url = reverse("orders_admin:order_detail", kwargs={"order_id": order.pk})
    submission = uuid4()
    payload = {
        "expected": order.revision, "submission_id": str(submission),
        f"shortfall_{row.pk.hex}": "2", "reason": "Vollständige Fehlmenge",
        "short_delivery_reference": "Lieferschein 7", "final_short_delivery_confirmed": "on",
    }
    preview = client.post(url, {"action": "shortfall_preview", **payload})
    assert preview.status_code == HTTPStatus.OK
    token = preview.context["shortfall_release_token"]
    saved = client.post(url, {"action": "shortfall_credit", **payload, "confirm": "on", "release_token": token})
    assert saved.status_code == HTTPStatus.FOUND
    credit = OrderShortfallCredit.objects.get()
    detail = client.get(url)
    assert detail.status_code == HTTPStatus.OK
    detail_html = detail.content.decode()
    assert "Fehlmengen-Gutschriften" in detail_html
    assert f'name="shortfall_{row.pk.hex}"' not in detail_html
    # Old POST replays idempotently although the remaining-quantity field is no longer offered.
    replay = client.post(url, {
        "action": "shortfall_credit", **payload, "confirm": "on", "release_token": token,
    })
    assert replay.status_code == HTTPStatus.FOUND
    replay_without_token = client.post(url, {
        "action": "shortfall_credit", **payload, "confirm": "on",
    })
    assert replay_without_token.status_code == HTTPStatus.FOUND
    assert OrderShortfallCredit.objects.filter(pk=credit.pk).count() == 1
    assert OrderAudit.objects.filter(order=order, action="order_shortfall_credited").count() == 1
    changed = client.post(url, {
        "action": "shortfall_credit", **{
            **payload, f"shortfall_{row.pk.hex}": "1",
        }, "confirm": "on",
    })
    assert changed.status_code == HTTPStatus.BAD_REQUEST
    assert OrderShortfallCredit.objects.count() == 1


def test_finalization_audit_counts_redacted_without_or_partial_member_scope(local_cms):
    manager, client, admin_request = _admin("orders-followup-audit")
    user_a, _member_a, client_a = make_member("orders-followup-audit-a")
    user_b, member_b, client_b = make_member("orders-followup-audit-b")
    campaign = make_campaign(
        manager, client, title="Audit Scope", price_mode="variable", tiers=((1, 500),),
        max_quantity=10,
    )
    row = CampaignProduct.objects.get(campaign=campaign)
    order_a = services.create_own_order(
        request_for(user_a, client_a), campaign.pk, {str(row.pk): 1}, submission_id=uuid4(),
        preview_token=order_preview_token(campaign, _member_a, {str(row.pk): 1}),
    )
    services.create_own_order(
        request_for(user_b, client_b), campaign.pk, {str(row.pk): 1}, submission_id=uuid4(),
        preview_token=order_preview_token(campaign, member_b, {str(row.pk): 1}),
    )
    campaign.refresh_from_db()
    services.close_campaign(admin_request, campaign.pk, campaign.revision)
    campaign.refresh_from_db()
    services.finalize_campaign_prices(
        admin_request, campaign.pk, campaign.revision,
        preview_token=finalization_preview_token(admin_request, campaign),
    )
    detail_url = reverse("orders_admin:campaign_detail", kwargs={"campaign_id": campaign.pk})
    global_page = client.get(detail_url)
    global_notes = [
        note for entry in global_page.context["audit"] for note in entry["notes"]
        if note["label"] == "Automatisch bestätigte Bestellungen"
    ]
    assert global_notes and global_notes[0]["value"] == "2"
    assert "Automatisch bestätigte Bestellungen" in global_page.content.decode()
    campaign_only, campaign_only_client = account(
        "orders-followup-audit-campaign", ORDERS_MANAGE, scope=("orders", str(campaign.pk)),
    )
    no_scope_page = campaign_only_client.get(detail_url)
    assert no_scope_page.status_code == HTTPStatus.OK
    assert not any(
        note["label"] == "Automatisch bestätigte Bestellungen"
        for entry in no_scope_page.context["audit"] for note in entry["notes"]
    )
    assert "Automatisch bestätigte Bestellungen" not in no_scope_page.content.decode()
    partial, partial_client = account(
        "orders-followup-audit-partial", ORDERS_MANAGE, scope=("orders", str(campaign.pk)),
    )
    DirectPermissionGrant.objects.create(
        user=partial, permission=MEMBERS_READ, scope_resource="members", scope_id=str(member_b.pk),
    )
    partial_page = partial_client.get(detail_url)
    assert partial_page.status_code == HTTPStatus.OK
    assert partial_page.context["orders_count"] == 1
    assert not any(
        note["label"] == "Automatisch bestätigte Bestellungen"
        for entry in partial_page.context["audit"] for note in entry["notes"]
    )
    assert "Automatisch bestätigte Bestellungen" not in partial_page.content.decode()
    assert order_a.order_number and campaign_only.is_active
