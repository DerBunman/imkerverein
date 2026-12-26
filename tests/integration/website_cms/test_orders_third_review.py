"""Regression tests for the third independent review round on B05 collective orders."""
import csv
import io
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from http import HTTPStatus
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, close_old_connections, connection, connections, transaction
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts import mfa
from accounts.models import DirectPermissionGrant
from accounts.permissions import PermissionCode
from fulfillment import selectors as fulfillment_selectors
from fulfillment.models import OrderPickup
from members.models import MemberChange
from orders import selectors, services
from orders.models import (
    MAX_QUANTITY,
    CampaignProduct,
    Order,
    OrderAmendment,
    OrderAudit,
    OrderItem,
    OrderItemCorrection,
    OrderShortfallCredit,
    apply_effective_quantities,
)
from payments import balances, integrity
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

PAYMENTS_MANAGE = PermissionCode.PAYMENTS_MANAGE


def _admin(name="orders-third-admin"):
    manager, client = account(
        name, ORDERS_MANAGE, MEMBERS_READ, MEMBERS_MANAGE, PAYMENTS_MANAGE,
    )
    approve_orders("ORDINARY", True, actor=manager)
    return manager, client, request_for(manager, client)


def _fixed_order(manager, client, name, *, quantity=4, price=500, title_prefix="Third"):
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
    return campaign, row, member_user, member, member_client, order


def _evidence(reference="Lieferschein synthetisch"):
    return {
        "short_delivery_reference": reference,
        "final_short_delivery_confirmed": True,
    }


def _credit(request, order, quantities, submission=None, reason="Fehlmenge", **kwargs):
    submission = submission or uuid4()
    evidence = _evidence(kwargs.pop("reference", "Lieferschein synthetisch"))
    kwargs.setdefault(
        "release_token",
        shortfall_preview_token(
            request, order, quantities, submission, reason,
            reference=evidence["short_delivery_reference"],
            confirmed=evidence["final_short_delivery_confirmed"],
        ),
    )
    return services.credit_shortfall(
        request, order.pk, order.revision, quantities, submission, reason, **evidence, **kwargs,
    )


def test_shortfall_always_requires_finance_permission_and_fresh_mfa_under_lock(local_cms):
    manager, client, admin_request = _admin("orders-third-shortfall-mfa")
    campaign, row, _user, member, _member_client, order = _fixed_order(
        manager, client, "orders-third-shortfall-mfa-member", quantity=2,
    )
    quantities = {str(row.pk): 1}
    submission = uuid4()
    no_finance, no_finance_client = account(
        "orders-third-shortfall-no-finance", ORDERS_MANAGE, MEMBERS_READ, MEMBERS_MANAGE,
    )
    no_finance_request = request_for(no_finance, no_finance_client)
    with pytest.raises(PermissionDenied):
        services.shortfall_credit_preview(
            no_finance_request, order.pk, order.revision, {}, submission, "Leer",
            short_delivery_reference="LS", final_short_delivery_confirmed=True,
        )
    with pytest.raises(PermissionDenied):
        services.credit_shortfall(
            no_finance_request, order.pk, order.revision, quantities, submission, "Grund",
            short_delivery_reference="LS", final_short_delivery_confirmed=True,
            release_token="",
        )
    with pytest.raises(PermissionDenied):
        services.shortfall_credit_preview(
            no_finance_request, order.pk, order.revision, quantities, submission, "Grund",
            short_delivery_reference="LS", final_short_delivery_confirmed=True,
        )
    assert not OrderShortfallCredit.objects.exists()
    assert not ReceivableAdjustment.objects.exists()
    assert not AllocationRelease.objects.exists()
    assert not OrderAudit.objects.filter(action="order_shortfall_credited").exists()

    # Evidence/confirmation are mandatory; campaign stage is verified before mutations.
    with pytest.raises(ValidationError, match="Nachweisreferenz"):
        services.shortfall_credit_preview(
            admin_request, order.pk, order.revision, quantities, submission, "Grund",
            short_delivery_reference="", final_short_delivery_confirmed=True,
        )
    with pytest.raises(ValidationError, match="bestätigen"):
        services.shortfall_credit_preview(
            admin_request, order.pk, order.revision, quantities, submission, "Grund",
            short_delivery_reference="LS", final_short_delivery_confirmed=False,
        )
    with pytest.raises(ValidationError, match="Abwicklung"):
        services.shortfall_credit_preview(
            admin_request, order.pk, order.revision, quantities, submission, "Grund",
            short_delivery_reference="LS", final_short_delivery_confirmed=True,
        )
    assert not OrderShortfallCredit.objects.exists()

    campaign = advance_to_fulfilling(admin_request, campaign)
    order.refresh_from_db()
    fixed_now = timezone.now()
    session = client.session
    marker = dict(session[mfa.MARKER])
    with patch("accounts.mfa.timezone.now", return_value=fixed_now):
        marker["at"] = int(fixed_now.timestamp()) - (mfa.RECENT_SECONDS - 1)
        session[mfa.MARKER] = marker
        session.save()
        allowed = services.shortfall_credit_preview(
            request_for(manager, client), order.pk, order.revision, quantities, submission,
            "Grund", short_delivery_reference="LS", final_short_delivery_confirmed=True,
        )
        assert allowed["release_token"]
        for age in (mfa.RECENT_SECONDS, mfa.RECENT_SECONDS + 1):
            marker["at"] = int(fixed_now.timestamp()) - age
            session[mfa.MARKER] = marker
            session.save()
            with pytest.raises(PermissionDenied):
                services.shortfall_credit_preview(
                    request_for(manager, client), order.pk, order.revision, quantities,
                    submission, "Grund", short_delivery_reference="LS",
                    final_short_delivery_confirmed=True,
                )
    marker["at"] = int(timezone.now().timestamp())
    session[mfa.MARKER] = marker
    session.save()
    preview_request = request_for(manager, client)
    token = shortfall_preview_token(
        preview_request, order, quantities, submission, "Grund",
        reference="LS", confirmed=True,
    )
    grant = DirectPermissionGrant.objects.get(user=manager, permission=PAYMENTS_MANAGE)
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    with pytest.raises(PermissionDenied):
        services.credit_shortfall(
            request_for(manager, client), order.pk, order.revision, quantities, submission,
            "Grund", short_delivery_reference="LS", final_short_delivery_confirmed=True,
            release_token=token,
        )
    order.refresh_from_db()
    assert order.revision == 0 and order.status == "confirmed"
    assert not OrderShortfallCredit.objects.exists()
    assert not ReceivableAdjustment.objects.exists()
    assert not AllocationRelease.objects.exists()
    assert not OrderAudit.objects.filter(order=order, action="order_shortfall_credited").exists()
    assert member.pk and campaign.status == "fulfilling"


def test_shortfall_effective_quantity_http_and_replay(local_cms):
    manager, client, admin_request = _admin("orders-third-shortfall-effective")
    campaign, row, _user, _member, _member_client, order = _fixed_order(
        manager, client, "orders-third-short-effective-member", quantity=2, price=500,
    )
    amended_quantities = {str(row.pk): 5}
    services.update_offline_order(
        admin_request, order.pk, order.revision, amended_quantities,
        reason="Menge erhöht",
        preview_token=amendment_preview_token(
            admin_request, order, amended_quantities, admin=True,
        ),
    )
    order.refresh_from_db()
    assert order.total_cents == 2500
    campaign = advance_to_fulfilling(admin_request, campaign)
    url = reverse("orders_admin:order_detail", kwargs={"order_id": order.pk})
    page = client.get(url)
    assert page.status_code == HTTPStatus.OK
    assert f'name="shortfall_{row.pk.hex}"' in page.content.decode()
    submission = uuid4()
    payload = {
        "action": "shortfall_credit", "expected": order.revision,
        "submission_id": str(submission), f"shortfall_{row.pk.hex}": "3",
        "reason": "Drei fehlend", "short_delivery_reference": "Lieferschein 12",
        "final_short_delivery_confirmed": "on",
    }
    preview_payload = {**payload, "action": "shortfall_preview"}
    preview = client.post(url, preview_payload)
    assert preview.status_code == HTTPStatus.OK, preview.content.decode()
    preview_context = preview.context["shortfall_preview"]
    assert preview_context["total_label"] == "15,00 €"
    token = preview.context["shortfall_release_token"]
    assert token
    saved = client.post(url, {**payload, "confirm": "on", "release_token": token})
    assert saved.status_code == HTTPStatus.FOUND
    credit = OrderShortfallCredit.objects.get()
    assert credit.total_cents == 1500
    assert credit.positions[0]["quantity"] == 3
    assert credit.short_delivery_reference == "Lieferschein 12"
    assert credit.final_short_delivery_confirmed is True
    order.refresh_from_db()
    assert balances.liability(order.payment_receivable) == 1000
    replay = client.post(url, {**payload, "confirm": "on", "release_token": token})
    assert replay.status_code == HTTPStatus.FOUND
    replay_no_token = client.post(url, {**payload, "confirm": "on"})
    assert replay_no_token.status_code == HTTPStatus.FOUND
    assert OrderShortfallCredit.objects.filter(pk=credit.pk).count() == 1
    assert ReceivableAdjustment.objects.filter(
        receivable=order.payment_receivable, source="orders:shortfall",
    ).count() == 1
    assert OrderAudit.objects.filter(order=order, action="order_shortfall_credited").count() == 1
    changed = client.post(url, {
        **payload, "confirm": "on", f"shortfall_{row.pk.hex}": "4",
    })
    assert changed.status_code == HTTPStatus.BAD_REQUEST
    assert OrderShortfallCredit.objects.count() == 1
    audit = OrderAudit.objects.get(order=order, action="order_shortfall_credited")
    assert audit.details["short_delivery_reference"] == "Lieferschein 12"
    assert audit.details["final_short_delivery_confirmed"] is True
    assert campaign and integrity.scan() == {}


def test_cancel_campaign_checks_all_legacy_member_scopes_before_any_mutation(local_cms):
    manager, client, _admin_request = _admin("orders-third-cancel")
    member_user, member, member_client = make_member("orders-third-cancel-member")
    campaign = make_campaign(
        manager, client, title="Legacy Storno", price_mode="variable",
        tiers=((1, 500),), max_quantity=10,
    )
    row = CampaignProduct.objects.get(campaign=campaign)
    legacy = Order.objects.create(
        order_number="SB-LEGACY-CANCEL", member=member, campaign=campaign,
        status="reserved", pickup_status="not_ready", source="member", binding=False,
        created_by=manager, revision=0,
    )
    OrderItem.objects.create(
        order=legacy, campaign_product=row, product_name=row.product.name,
        category_name=row.product.category.name, supplier_name=row.product.supplier.name,
        unit_name=row.product.unit.name, unit_abbreviation=row.product.unit.abbreviation,
        quantity=2,
    )
    campaign_only, campaign_only_client = account(
        "orders-third-cancel-scoped", ORDERS_MANAGE, scope=("orders", str(campaign.pk)),
    )
    with pytest.raises(PermissionDenied):
        services.cancel_campaign(
            request_for(campaign_only, campaign_only_client), campaign.pk, campaign.revision,
            "Ohne Mitgliedsscope",
        )
    campaign.refresh_from_db()
    legacy.refresh_from_db()
    assert campaign.status == "open" and legacy.status == "reserved"
    assert not OrderAudit.objects.filter(campaign=campaign, action="campaign_cancelled").exists()
    assert not OrderAudit.objects.filter(order=legacy, action="order_cancelled").exists()
    # A binding order still blocks campaign cancellation even with global member scopes.
    binding_campaign = make_campaign(
        manager, client, title="Bindung Storno", price_mode="variable",
        tiers=((1, 500),), max_quantity=10,
    )
    binding_row = CampaignProduct.objects.get(campaign=binding_campaign)
    services.create_own_order(
        request_for(member_user, member_client), binding_campaign.pk,
        {str(binding_row.pk): 1}, submission_id=uuid4(),
        preview_token=order_preview_token(
            binding_campaign, member, {str(binding_row.pk): 1},
        ),
    )
    binding_campaign.refresh_from_db()
    with pytest.raises(ValidationError, match="verbindlichen"):
        services.cancel_campaign(
            _admin_request, binding_campaign.pk, binding_campaign.revision, "Doch nicht",
        )
    # With all member scopes present the legacy reservation is cancelled with audit.
    cancelled = services.cancel_campaign(
        _admin_request, campaign.pk, campaign.revision, "Altbestand storniert",
    )
    legacy.refresh_from_db()
    assert cancelled.status == "cancelled" and legacy.status == "cancelled"
    assert OrderAudit.objects.filter(campaign=campaign, action="campaign_cancelled").exists()
    assert OrderAudit.objects.filter(order=legacy, action="order_cancelled").exists()


def test_legacy_reservations_are_separated_and_completion_does_not_leak_counts(local_cms):
    manager, client, admin_request = _admin("orders-third-separation")
    user_a, member_a, client_a = make_member("orders-third-separation-a")
    user_b, member_b, client_b = make_member("orders-third-separation-b")
    campaign = make_campaign(
        manager, client, title="Trennung", price_mode="variable",
        tiers=((1, 500),), max_quantity=10,
    )
    row = CampaignProduct.objects.get(campaign=campaign)
    services.create_own_order(
        request_for(user_a, client_a), campaign.pk, {str(row.pk): 2},
        submission_id=uuid4(),
        preview_token=order_preview_token(campaign, member_a, {str(row.pk): 2}),
    )
    legacy = Order.objects.create(
        order_number="SB-LEGACY-SEP", member=member_b, campaign=campaign,
        status="reserved", pickup_status="not_ready", source="member", binding=False,
        created_by=manager, revision=0,
    )
    OrderItem.objects.create(
        order=legacy, campaign_product=row, product_name=row.product.name,
        category_name=row.product.category.name, supplier_name=row.product.supplier.name,
        unit_name=row.product.unit.name, unit_abbreviation=row.product.unit.abbreviation,
        quantity=3,
    )
    projection = selectors.aggregation_rows(admin_request, campaign_id=str(campaign.pk))
    assert len(projection["rows"]) == 1
    aggregate = projection["rows"][0]
    assert aggregate["reserved"] == 2 and aggregate["legacy_reserved"] == 3
    export = client.post(reverse("orders_admin:aggregation_export"), {"campaign": str(campaign.pk)})
    assert export.status_code == HTTPStatus.OK
    csv_rows = list(csv.DictReader(io.StringIO(export.content.decode("utf-8-sig")), delimiter=";"))
    assert csv_rows[0]["Verbindlich bestellt (Preis ausstehend)"] == "2"
    assert csv_rows[0]["Unverbindlicher Altbestand (Preis ausstehend)"] == "3"
    admin_legacy = reverse("orders_admin:order_detail", kwargs={"order_id": legacy.pk})
    legacy_html = client.get(admin_legacy).content.decode()
    assert "Unverbindlicher Altbestand (Preis ausstehend)" in legacy_html
    assert "unverbindlicher Altbestand, Preis ausstehend" in legacy_html
    member_legacy = reverse("orders:order_detail", kwargs={"order_id": legacy.pk})
    member_html = client_b.get(member_legacy).content.decode()
    assert "Unverbindlicher Altbestand (Preis ausstehend)" in member_html
    assert "unverbindlicher Altbestand, Preis ausstehend" in member_html
    assert user_b.is_active and user_a.is_active

    # Completion/status POST must not reveal the unscoped exact open order count.
    complete_campaign, complete_row, _u, _m, _mc, complete_order = _fixed_order(
        manager, client, "orders-third-separation-complete", quantity=1,
    )
    complete_campaign = advance_to_fulfilling(admin_request, complete_campaign)
    campaign_only, campaign_only_client = account(
        "orders-third-complete-scoped", ORDERS_MANAGE,
        scope=("orders", str(complete_campaign.pk)),
    )
    with pytest.raises(ValidationError) as error:
        services.complete_campaign(
            request_for(campaign_only, campaign_only_client),
            complete_campaign.pk, complete_campaign.revision,
        )
    assert "1" not in " ".join(error.value.messages)
    assert "offene Bestellungen" in " ".join(error.value.messages)
    detail_url = reverse(
        "orders_admin:campaign_detail", kwargs={"campaign_id": complete_campaign.pk},
    )
    # The campaign-scoped manager can open the detail (reads only) and POST complete.
    unauthorized = campaign_only_client.post(detail_url, {
        "action": "complete", "expected": complete_campaign.revision, "confirm": "on",
    })
    assert unauthorized.status_code == HTTPStatus.BAD_REQUEST
    assert "Noch 1 offene Bestellungen" not in unauthorized.content.decode()
    complete_campaign.refresh_from_db()
    assert complete_campaign.status == "fulfilling"
    assert not OrderAudit.objects.filter(
        campaign=complete_campaign, action="campaign_completed",
    ).exists()
    partial, partial_client = account(
        "orders-third-complete-partial", ORDERS_MANAGE,
        scope=("orders", str(complete_campaign.pk)),
    )
    DirectPermissionGrant.objects.create(
        user=partial, permission=MEMBERS_READ, scope_resource="members",
        scope_id=str(member_b.pk),
    )
    with pytest.raises(ValidationError) as error:
        services.complete_campaign(
            request_for(partial, partial_client), complete_campaign.pk,
            complete_campaign.revision,
        )
    assert "1" not in " ".join(error.value.messages)
    target_scope, target_client = account(
        "orders-third-complete-target", ORDERS_MANAGE,
        scope=("orders", str(complete_campaign.pk)),
    )
    DirectPermissionGrant.objects.create(
        user=target_scope, permission=MEMBERS_READ, scope_resource="members",
        scope_id=str(complete_order.member_id),
    )
    with pytest.raises(ValidationError, match="im sichtbaren Mitgliedsbereich"):
        services.complete_campaign(
            request_for(target_scope, target_client), complete_campaign.pk,
            complete_campaign.revision,
        )
    with pytest.raises(ValidationError, match="Noch 1 offene Bestellungen"):
        services.complete_campaign(
            admin_request, complete_campaign.pk, complete_campaign.revision,
        )
    assert complete_row and complete_order


def test_full_credit_completion_sets_own_shortfall_status_without_pickup_record(local_cms):
    manager, client, admin_request = _admin("orders-third-shortfall-status")
    campaign, row, _user, _member, _member_client, order = _fixed_order(
        manager, client, "orders-third-shortfall-status-member", quantity=2, price=500,
    )
    campaign = advance_to_fulfilling(admin_request, campaign)
    order.refresh_from_db()
    credit = _credit(admin_request, order, {str(row.pk): 2}, reason="Voll fehlend")
    order.refresh_from_db()
    assert credit.total_cents == 1000
    assert order.status == "confirmed" and order.pickup_status == "not_ready"
    projection = fulfillment_selectors.decorate_order_items(order, list(order.items.all()))
    assert projection["total_picked"] == 0 and projection["total_credited"] == 2
    assert projection["total_open"] == 0
    assert "Abschluss ausstehend" in projection["pickup_label"]
    detail_url = reverse("orders_admin:order_detail", kwargs={"order_id": order.pk})
    page = client.get(detail_url)
    assert page.status_code == HTTPStatus.OK
    html = page.content.decode()
    assert "Fehlmenge ausgleichen" in html
    assert "Gesamte offene Menge abholen" not in html
    # Completion works directly from not_ready and creates no fictional pickup record.
    completed = client.post(detail_url, {
        "action": "shortfall_settle", "expected": order.revision, "confirm": "on",
        "note": "Fehlmenge abschließend bestätigt",
    })
    assert completed.status_code == HTTPStatus.FOUND
    order.refresh_from_db()
    assert order.status == "fulfilled" and order.pickup_status == "shortfall"
    assert order.status_display == "Fehlmenge ausgeglichen"
    assert not OrderPickup.objects.filter(order=order).exists()
    assert not OrderAudit.objects.filter(order=order, action="order_collected").exists()
    audit = OrderAudit.objects.get(order=order, action="order_shortfall_settled")
    assert audit.details["items"][0]["credited_quantity"] == 2
    assert audit.details["pickup_status"] == "shortfall"
    filtered = client.get(
        reverse("orders_admin:order_list"), {"pickup": "shortfall"},
    )
    assert filtered.status_code == HTTPStatus.OK
    assert order.order_number in filtered.content.decode()
    assert "Fehlmenge ausgeglichen" in filtered.content.decode()
    member_url = reverse("orders:order_detail", kwargs={"order_id": order.pk})
    assert "Fehlmenge ausgeglichen" in _member_client.get(member_url).content.decode()
    # Repeating completion is rejected and does not duplicate audit.
    again = client.post(detail_url, {
        "action": "shortfall_settle", "expected": order.revision, "confirm": "on",
    })
    assert again.status_code == HTTPStatus.BAD_REQUEST
    assert OrderAudit.objects.filter(order=order, action="order_shortfall_settled").count() == 1
    assert integrity.scan() == {}


def test_fixed_confirmed_correction_can_remove_add_and_replace_positions(local_cms):
    manager, client, admin_request = _admin("orders-third-positions")
    member_user, member, member_client = make_member("orders-third-positions-member")
    _, _, _, product_a = make_catalog(manager, client, suffix="-positions-a")
    _, _, _, product_b = make_catalog(manager, client, suffix="-positions-b")
    _, _, _, product_c = make_catalog(manager, client, suffix="-positions-c")
    campaign = make_campaign(
        manager, client, title="Positionen", product=product_a, fixed_price_cents=500,
        max_quantity=20, publish=False, suffix="-positions",
    )
    request = request_for(manager, client)
    for product, price, position in ((product_b, 700, 1), (product_c, 300, 2)):
        services.add_campaign_product(request, campaign.pk, campaign.revision, {
            "product": product, "fixed_unit_price_cents": price, "min_quantity": 1,
            "max_quantity": 20, "position": position, "tiers": [],
        })
        campaign.refresh_from_db()
    services.publish_campaign(request, campaign.pk, campaign.revision)
    campaign.refresh_from_db()
    row_a = CampaignProduct.objects.get(campaign=campaign, product=product_a)
    row_b = CampaignProduct.objects.get(campaign=campaign, product=product_b)
    row_c = CampaignProduct.objects.get(campaign=campaign, product=product_c)
    order = services.create_own_order(
        request_for(member_user, member_client), campaign.pk,
        {str(row_a.pk): 4, str(row_b.pk): 2}, submission_id=uuid4(),
    )
    old_a_name = row_a.product.name
    old_b_name = row_b.product.name
    # Catalog name changes after confirmation must not rewrite original snapshots.
    services.update_catalog(admin_request, "product", product_a.pk, 0, {
        "name": "Neuer Name A", "description": product_a.description,
        "category": product_a.category, "unit": product_a.unit,
        "supplier": product_a.supplier, "is_active": True,
    })
    edit_url = reverse("orders_admin:order_edit", kwargs={"order_id": order.pk})
    editor = client.get(edit_url)
    assert editor.status_code == HTTPStatus.OK
    assert f'name="qty_{row_c.pk.hex}"' in editor.content.decode()
    replacement = {str(row_a.pk): "0", str(row_b.pk): "2", str(row_c.pk): "3"}
    preview = client.post(edit_url, {
        "action": "preview", "expected": order.revision, **{
            f"qty_{row.pk.hex}": value for row, key in (
                (row_a, "a"), (row_b, "b"), (row_c, "c"),
            ) for value in [replacement[str(row.pk)]]
        },
        "reason": "A durch C ersetzt",
    })
    assert preview.status_code == HTTPStatus.OK, preview.content.decode()
    token = preview.context["preview_token"]
    saved = client.post(edit_url, {
        "action": "save", "expected": order.revision,
        f"qty_{row_a.pk.hex}": "0", f"qty_{row_b.pk.hex}": "2",
        f"qty_{row_c.pk.hex}": "3", "reason": "A durch C ersetzt",
        "preview_token": token,
    })
    assert saved.status_code == HTTPStatus.FOUND
    order.refresh_from_db()
    assert order.total_cents == 2 * 700 + 3 * 300
    item_a = order.items.get(campaign_product=row_a)
    item_b = order.items.get(campaign_product=row_b)
    item_c = order.items.get(campaign_product=row_c)
    assert item_a.quantity == 4 and item_a.product_name == old_a_name
    assert item_b.quantity == 2 and item_b.product_name == old_b_name
    assert item_c.quantity == 0 and item_c.unit_price_cents == 300
    effective = {item.campaign_product_id: item.effective_quantity for item in apply_effective_quantities(
        [item_a, item_b, item_c],
    )}
    assert effective == {row_a.pk: 0, row_b.pk: 2, row_c.pk: 3}
    # Add more of the new position (correction on the audited new snapshot).
    add_quantities = {str(row_b.pk): 2, str(row_c.pk): 5}
    services.update_offline_order(
        admin_request, order.pk, order.revision, add_quantities,
        reason="C erhöht",
        preview_token=amendment_preview_token(
            admin_request, order, add_quantities, admin=True,
        ),
    )
    order.refresh_from_db()
    item_c.refresh_from_db()
    assert order.total_cents == 2 * 700 + 5 * 300
    assert item_c.quantity == 0
    assert apply_effective_quantities([item_c])[0].effective_quantity == 5
    # Replace B by removing it and reducing C.
    replace_quantities = {str(row_b.pk): 0, str(row_c.pk): 2}
    services.update_offline_order(
        admin_request, order.pk, order.revision, replace_quantities,
        reason="B entfernt, C reduziert",
        preview_token=amendment_preview_token(
            admin_request, order, replace_quantities, admin=True,
        ),
    )
    order.refresh_from_db()
    item_b.refresh_from_db()
    item_c.refresh_from_db()
    assert order.total_cents == 2 * 300
    assert apply_effective_quantities([item_b])[0].effective_quantity == 0
    assert apply_effective_quantities([item_c])[0].effective_quantity == 2
    assert item_b.product_name == old_b_name
    amendments = list(OrderAmendment.objects.filter(order=order).order_by("pk"))
    assert len(amendments) == 3
    assert sum(amendment.delta_cents for amendment in amendments) == order.total_cents - 3400
    assert OrderItemCorrection.objects.filter(
        order_item=item_a, quantity_delta=-4,
    ).count() == 1
    assert OrderItemCorrection.objects.filter(
        order_item=item_c, quantity_delta=3,
    ).count() == 1
    adjustments = ReceivableAdjustment.objects.filter(
        receivable=order.payment_receivable, source="orders:amend",
    )
    assert adjustments.count() == 3
    assert balances.liability(order.payment_receivable) == order.total_cents
    audit = OrderAudit.objects.filter(order=order, action="order_amended").order_by("-created_at", "-pk").first()
    assert audit.details["corrections"]
    rows = selectors.aggregation_rows(admin_request, campaign_id=str(campaign.pk))["rows"]
    quantities_by_product = {row["product_name"]: row["confirmed"] for row in rows}
    assert quantities_by_product[old_a_name] == 0
    assert quantities_by_product[old_b_name] == 0
    assert quantities_by_product[product_c.name] == 2
    assert member and integrity.scan() == {}


def test_amendment_and_correction_constraints_and_triggers_reject_invalid_rows(local_cms):
    manager, client, _admin_request = _admin("orders-third-constraints")
    _campaign_a, row_a, _ua, _ma, _mca, order_a = _fixed_order(
        manager, client, "orders-third-constraints-a", quantity=4, price=500,
    )
    _campaign_b, row_b, _ub, _mb, _mcb, order_b = _fixed_order(
        manager, client, "orders-third-constraints-b", quantity=2, price=500,
    )
    item_a = order_a.items.get()
    item_b = order_b.items.get()
    amendment = OrderAmendment.objects.create(
        order=order_a, actor=manager, source="verwaltung", reason="Testkorrektur",
        total_before_cents=order_a.total_cents, total_after_cents=order_a.total_cents,
        delta_cents=0,
    )
    with pytest.raises(ValueError, match="Betragsdifferenz"):
        OrderAmendment.objects.create(
            order=order_a, actor=manager, source="verwaltung", reason="Falsch",
            total_before_cents=order_a.total_cents,
            total_after_cents=order_a.total_cents - 500, delta_cents=0,
        )
    with transaction.atomic(), pytest.raises(IntegrityError):
        OrderAmendment.objects.bulk_create([OrderAmendment(
            order=order_a, actor=manager, source="verwaltung", reason="DB falsch",
            total_before_cents=order_a.total_cents,
            total_after_cents=order_a.total_cents - 500, delta_cents=0,
        )])
    # Wrong order (model and trigger).
    wrong_order = OrderItemCorrection(
        amendment=amendment, order_item=item_b, quantity_delta=1,
        before_quantity=2, after_quantity=3, unit_price_cents=500, amount_delta_cents=500,
    )
    with pytest.raises(ValueError, match="selben Bestellung"):
        wrong_order.save()
    with transaction.atomic(), pytest.raises(IntegrityError):
        OrderItemCorrection.objects.bulk_create([OrderItemCorrection(
            amendment=amendment, order_item=item_b, quantity_delta=1,
            before_quantity=2, after_quantity=3, unit_price_cents=500,
            amount_delta_cents=500,
        )])
    # Wrong snapshot price (model and trigger; DB amount constraint is satisfied).
    wrong_price = OrderItemCorrection(
        amendment=amendment, order_item=item_a, quantity_delta=1,
        before_quantity=4, after_quantity=5, unit_price_cents=600, amount_delta_cents=600,
    )
    with pytest.raises(ValueError, match="Snapshot"):
        wrong_price.save()
    with transaction.atomic(), pytest.raises(IntegrityError):
        OrderItemCorrection.objects.bulk_create([OrderItemCorrection(
            amendment=amendment, order_item=item_a, quantity_delta=1,
            before_quantity=4, after_quantity=5, unit_price_cents=600,
            amount_delta_cents=600,
        )])
    # Wrong amount (model and DB constraint).
    wrong_amount = OrderItemCorrection(
        amendment=amendment, order_item=item_a, quantity_delta=1,
        before_quantity=4, after_quantity=5, unit_price_cents=500, amount_delta_cents=600,
    )
    with pytest.raises(ValueError, match="Betragsdeltas"):
        wrong_amount.save()
    with transaction.atomic(), pytest.raises(IntegrityError):
        OrderItemCorrection.objects.bulk_create([OrderItemCorrection(
            amendment=amendment, order_item=item_a, quantity_delta=1,
            before_quantity=4, after_quantity=5, unit_price_cents=500,
            amount_delta_cents=600,
        )])
    # Negative and overshooting effective quantities.
    negative = OrderItemCorrection(
        amendment=amendment, order_item=item_a, quantity_delta=-5,
        before_quantity=4, after_quantity=-1, unit_price_cents=500, amount_delta_cents=-2500,
    )
    with pytest.raises(ValueError):
        negative.save()
    with transaction.atomic(), pytest.raises(IntegrityError):
        OrderItemCorrection.objects.bulk_create([OrderItemCorrection(
            amendment=amendment, order_item=item_a, quantity_delta=-5,
            before_quantity=4, after_quantity=-1, unit_price_cents=500,
            amount_delta_cents=-2500,
        )])
    overshoot_delta = MAX_QUANTITY
    overshoot = OrderItemCorrection(
        amendment=amendment, order_item=item_a, quantity_delta=overshoot_delta,
        before_quantity=4, after_quantity=4 + overshoot_delta,
        unit_price_cents=500,
        amount_delta_cents=overshoot_delta * 500,
    )
    with pytest.raises(ValueError):
        overshoot.save()
    with transaction.atomic(), pytest.raises(IntegrityError):
        OrderItemCorrection.objects.bulk_create([OrderItemCorrection(
            amendment=amendment, order_item=item_a, quantity_delta=overshoot_delta,
            before_quantity=4, after_quantity=4 + overshoot_delta,
            unit_price_cents=500, amount_delta_cents=overshoot_delta * 500,
        )])
    assert row_a and row_b and integrity.scan() == {}


def test_finalization_preview_has_no_locks_bounds_queries_and_token_covers_full_digest(local_cms):
    manager, client, admin_request = _admin("orders-third-finalize-preview")
    _, _, _, product = make_catalog(manager, client, suffix="-preview-lock")
    member_a, member_b = [], []
    for index in range(2):
        user, member, member_client = make_member(f"orders-third-preview-member-{index}")
        member_a.append((user, member, member_client))
    campaign = make_campaign(
        manager, client, title="Vorschau Sperre", product=product, price_mode="variable",
        tiers=((1, 1000),), max_quantity=20, suffix="-preview-lock",
    )
    row = CampaignProduct.objects.get(campaign=campaign)
    orders = []
    for user, member, member_client in member_a:
        orders.append(services.create_own_order(
            request_for(user, member_client), campaign.pk, {str(row.pk): 1},
            submission_id=uuid4(),
            preview_token=order_preview_token(campaign, member, {str(row.pk): 1}),
        ))
    campaign.refresh_from_db()
    services.close_campaign(admin_request, campaign.pk, campaign.revision)
    campaign.refresh_from_db()
    with patch(
        "accounts.role_admin.lock_control",
        side_effect=AssertionError("RoleControl lock must not be acquired in GET preview"),
    ), CaptureQueriesContext(connection) as captured:
        preview = services.finalize_campaign_preview(
            admin_request, campaign.pk, campaign.revision,
        )
    assert preview["preview_token"]
    assert not any("FOR UPDATE" in query["sql"].upper() for query in captured)
    assert preview["orders_total_count"] == 2
    # Display truncation still binds the complete order digest into the token.
    with patch.object(services, "FINALIZATION_PREVIEW_ORDER_LIMIT", 1):
        limited = services.finalize_campaign_preview(
            admin_request, campaign.pk, campaign.revision,
        )
    assert len(limited["orders"]) == 1 and limited["orders_total_count"] == 2
    assert limited["orders_truncated"] is True
    hidden_order = orders[1]
    OrderItem.objects.filter(order=hidden_order).update(quantity=4)
    with pytest.raises(ValidationError, match="veraltet|inzwischen geändert"):
        services.finalize_campaign_prices(
            admin_request, campaign.pk, campaign.revision,
            preview_token=limited["preview_token"],
        )
    campaign.refresh_from_db()
    row.refresh_from_db()
    assert campaign.prices_finalized_at is None
    assert row.final_unit_price_cents is None and row.final_total_quantity is None
    assert not Receivable.objects.filter(reference__in=[o.order_number for o in orders]).exists()
    assert not OrderAudit.objects.filter(
        campaign=campaign, action__in={"campaign_prices_finalized", "order_confirmed"},
    ).exists()
    assert member_b is not None


def test_finalization_query_count_stays_bounded_as_orders_grow(local_cms):
    manager, client, admin_request = _admin("orders-third-finalize-growth")
    _, _, _, product = make_catalog(manager, client, suffix="-preview-growth")

    def campaign_with_orders(name, count):
        users = [make_member(f"{name}-{index}") for index in range(count)]
        campaign = make_campaign(
            manager, client, title=name, product=product, price_mode="variable",
            tiers=((1, 1000),), max_quantity=20, suffix=f"-{name}",
        )
        row = CampaignProduct.objects.get(campaign=campaign)
        for user, member, member_client in users:
            services.create_own_order(
                request_for(user, member_client), campaign.pk, {str(row.pk): 1},
                submission_id=uuid4(),
                preview_token=order_preview_token(campaign, member, {str(row.pk): 1}),
            )
        campaign.refresh_from_db()
        services.close_campaign(admin_request, campaign.pk, campaign.revision)
        campaign.refresh_from_db()
        return campaign

    small = campaign_with_orders("orders-third-growth-small", 2)
    large = campaign_with_orders("orders-third-growth-large", 8)
    with CaptureQueriesContext(connection) as small_queries:
        services.finalize_campaign_preview(admin_request, small.pk, small.revision)
    with CaptureQueriesContext(connection) as large_queries:
        services.finalize_campaign_preview(admin_request, large.pk, large.revision)
    assert len(large_queries) == len(small_queries)
    assert len(large_queries) <= 45


@pytest.mark.django_db(transaction=True)
def test_finalization_stale_post_across_two_postgresql_connections(local_cms):
    manager, client, admin_request = _admin("orders-third-finalize-stale")
    user, member, member_client = make_member("orders-third-finalize-stale-member")
    campaign = make_campaign(
        manager, client, title="Stale Finalisierung", price_mode="variable",
        tiers=((1, 1000),), max_quantity=20,
    )
    row = CampaignProduct.objects.get(campaign=campaign)
    order = services.create_own_order(
        request_for(user, member_client), campaign.pk, {str(row.pk): 2},
        submission_id=uuid4(),
        preview_token=order_preview_token(campaign, member, {str(row.pk): 2}),
    )
    campaign.refresh_from_db()
    services.close_campaign(admin_request, campaign.pk, campaign.revision)
    campaign.refresh_from_db()
    preview = services.finalize_campaign_preview(admin_request, campaign.pk, campaign.revision)
    token = preview["preview_token"]
    item_pk = order.items.get().pk

    def change_order_in_own_connection():
        close_old_connections()
        try:
            with transaction.atomic():
                OrderItem.objects.filter(pk=item_pk).update(quantity=4)
            return "changed"
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=1) as pool:
        assert pool.submit(change_order_in_own_connection).result() == "changed"
    with pytest.raises(ValidationError, match="veraltet|inzwischen geändert"):
        services.finalize_campaign_prices(
            admin_request, campaign.pk, campaign.revision,
            preview_token=token,
        )
    campaign.refresh_from_db()
    row.refresh_from_db()
    order.refresh_from_db()
    assert campaign.prices_finalized_at is None
    assert row.final_unit_price_cents is None and row.final_total_quantity is None
    assert order.status == "reserved" and order.payment_receivable_id is None
    assert not Receivable.objects.filter(reference=order.order_number).exists()
    assert not OrderAudit.objects.filter(
        campaign=campaign, action__in={"campaign_prices_finalized", "order_confirmed"},
    ).exists()
    assert integrity.scan() == {}


def test_member_detail_audit_is_paginated_before_loading_all_rows(local_cms):
    manager, client = account("orders-third-member-audit", MEMBERS_MANAGE, MEMBERS_READ)
    _user, member, _member_client = make_member("orders-third-member-audit-member")
    for index in range(35):
        MemberChange.objects.create(
            member=member, actor=manager, action="contact",
            details={"fields": ["contact_email"], "changes": {"contact_email": {
                "before": f"old{index}@example.invalid",
                "after": f"new{index}@example.invalid",
            }}},
        )
    url = reverse("member_admin:detail", kwargs={"key": member.pk})
    with CaptureQueriesContext(connection) as captured:
        page = client.get(url)
    assert page.status_code == HTTPStatus.OK
    assert page.context["audit_page"].paginator.count == 35
    assert len(page.context["audit"]) == 20
    assert any("LIMIT 20" in query["sql"].upper() for query in captured)
    second = client.get(url, {"audit_page": 2})
    assert second.status_code == HTTPStatus.OK
    assert len(second.context["audit"]) == 15


def test_scope_invoices_after_price_finalization_and_reject_legacy_unpriced(local_cms):
    manager, client, admin_request = _admin("orders-third-invoice")
    member_user, member, member_client = make_member("orders-third-invoice-member")
    _, _, _, product = make_catalog(manager, client, suffix="-invoice")
    campaign = make_campaign(
        manager, client, title="Rechnung", product=product, price_mode="variable",
        tiers=((1, 1200), (5, 1000)), max_quantity=20,
        due_mode="fixed_date", due_on=timezone.localdate() + timedelta(days=9),
        suffix="-invoice",
    )
    row = CampaignProduct.objects.get(campaign=campaign)
    quantities = {str(row.pk): 5}
    order = services.create_own_order(
        request_for(member_user, member_client), campaign.pk, quantities,
        submission_id=uuid4(),
        preview_token=order_preview_token(campaign, member, quantities),
    )
    member_url = reverse("orders:invoice", kwargs={"order_id": order.pk})
    admin_url = reverse("orders_admin:invoice", kwargs={"order_id": order.pk})
    assert member_client.get(member_url).status_code == HTTPStatus.FORBIDDEN
    assert client.get(admin_url).status_code == HTTPStatus.FORBIDDEN
    campaign.refresh_from_db()
    services.close_campaign(admin_request, campaign.pk, campaign.revision)
    campaign.refresh_from_db()
    services.finalize_campaign_prices(
        admin_request, campaign.pk, campaign.revision,
        preview_token=finalization_preview_token(admin_request, campaign),
    )
    order.refresh_from_db()
    assert order.status == "confirmed" and order.total_cents == 5000
    # Catalog changes do not rewrite established invoice values.
    services.update_catalog(admin_request, "product", product.pk, 0, {
        "name": "Geänderter Rechnungsname", "description": product.description,
        "category": product.category, "unit": product.unit,
        "supplier": product.supplier, "is_active": True,
    })
    invoice = member_client.get(member_url)
    assert invoice.status_code == HTTPStatus.OK
    html = invoice.content.decode()
    assert order.order_number in html and member.display_name in html
    assert product.name in html  # confirmed snapshot, not the later catalog name
    assert "Geänderter Rechnungsname" not in html
    assert "10,00 €" in html and "50,00 €" in html
    assert order.due_on.strftime("%d.%m.%Y") in html
    assert "unveränderlichen" in html
    assert client.get(admin_url).status_code == HTTPStatus.OK
    member_detail = member_client.get(
        reverse("orders:order_detail", kwargs={"order_id": order.pk}),
    ).content.decode()
    assert reverse("orders:invoice", kwargs={"order_id": order.pk}) in member_detail
    admin_detail = client.get(
        reverse("orders_admin:order_detail", kwargs={"order_id": order.pk}),
    ).content.decode()
    assert reverse("orders_admin:invoice", kwargs={"order_id": order.pk}) in admin_detail
    # Foreign member and campaign-only manager without member scope are denied.
    _other_user, _other_member, other_client = make_member("orders-third-invoice-other")
    assert other_client.get(member_url).status_code == HTTPStatus.FORBIDDEN
    from django.test import Client

    assert Client().get(member_url).status_code == HTTPStatus.FORBIDDEN
    campaign_only, campaign_only_client = account(
        "orders-third-invoice-scoped", ORDERS_MANAGE,
        scope=("orders", str(campaign.pk)),
    )
    assert campaign_only_client.get(admin_url).status_code == HTTPStatus.FORBIDDEN
    scoped, scoped_client = account(
        "orders-third-invoice-scoped-member", ORDERS_MANAGE,
        scope=("orders", str(campaign.pk)),
    )
    DirectPermissionGrant.objects.create(
        user=scoped, permission=MEMBERS_READ, scope_resource="members",
        scope_id=str(member.pk),
    )
    assert scoped_client.get(admin_url).status_code == HTTPStatus.OK
    # Legacy unconfirmed reservation without final price is not an invoice.
    legacy = Order.objects.create(
        order_number="SB-LEGACY-INVOICE", member=member, campaign=campaign,
        status="reserved", pickup_status="not_ready", source="member", binding=False,
        created_by=manager, revision=0,
    )
    OrderItem.objects.create(
        order=legacy, campaign_product=row, product_name=row.product.name,
        category_name=row.product.category.name, supplier_name=row.product.supplier.name,
        unit_name=row.product.unit.name, unit_abbreviation=row.product.unit.abbreviation,
        quantity=1,
    )
    assert member_client.get(
        reverse("orders:invoice", kwargs={"order_id": legacy.pk}),
    ).status_code == HTTPStatus.FORBIDDEN
    assert scoped_client.get(
        reverse("orders_admin:invoice", kwargs={"order_id": legacy.pk}),
    ).status_code == HTTPStatus.FORBIDDEN
    assert campaign_only and member_user and integrity.scan() == {}
