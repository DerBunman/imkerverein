"""Regression tests for independent review findings on B05 collective orders."""
from http import HTTPStatus
from uuid import uuid4

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse
from django.utils import timezone

from accounts.models import DirectPermissionGrant
from accounts.permissions import PermissionCode
from orders import services
from orders.models import (
    MAX_CENTS,
    Campaign,
    CampaignProduct,
    Order,
    OrderAudit,
    OrderItem,
    OrderShortfallCredit,
    apply_effective_quantities,
)
from payments import balances, integrity, ledger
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


def _admin(name="orders-fix-admin"):
    manager, client = account(
        name, ORDERS_MANAGE, MEMBERS_READ, MEMBERS_MANAGE, PermissionCode.PAYMENTS_MANAGE,
    )
    approve_orders("ORDINARY", True, actor=manager)
    return manager, client, request_for(manager, client)


def _variable_campaign(manager, client, *, title="Variabel", tiers=((1, 1000),), max_quantity=20):
    return make_campaign(
        manager, client, title=title, price_mode="variable", tiers=tiers, max_quantity=max_quantity,
    )


def test_finalize_requires_member_scope_and_binds_campaign_revision(local_cms):
    manager, client, admin_request = _admin("orders-fix-finalize")
    member_user, member, member_client = make_member("orders-fix-finalize-member")
    campaign = _variable_campaign(manager, client, title="Finalisierung")
    row = CampaignProduct.objects.get(campaign=campaign)
    quantities = {str(row.pk): 2}
    token = order_preview_token(campaign, member, quantities)
    order = services.create_own_order(
        request_for(member_user, member_client), campaign.pk, quantities,
        submission_id=uuid4(), preview_token=token,
    )
    campaign = Campaign.objects.get(pk=campaign.pk)
    services.close_campaign(admin_request, campaign.pk, campaign.revision)
    campaign.refresh_from_db()
    campaign_only, campaign_only_client = account(
        "orders-fix-finalize-campaign-only", ORDERS_MANAGE, scope=("orders", str(campaign.pk)),
    )
    with pytest.raises(PermissionDenied):
        services.finalize_campaign_prices(
            request_for(campaign_only, campaign_only_client), campaign.pk, campaign.revision,
        )
    campaign.refresh_from_db()
    row.refresh_from_db()
    order.refresh_from_db()
    assert campaign.prices_finalized_at is None
    assert row.final_unit_price_cents is None and row.final_total_quantity is None
    assert order.status == "reserved" and order.payment_receivable_id is None
    assert not Receivable.objects.exists()
    assert not OrderAudit.objects.filter(action__in={"campaign_prices_finalized", "order_confirmed"}).exists()
    # A stale finalization expected revision fails after another admin changes the order.
    stale_revision = campaign.revision
    admin2, admin2_client = account(
        "orders-fix-finalize-admin2", ORDERS_MANAGE, MEMBERS_READ, MEMBERS_MANAGE,
    )
    admin2_request = request_for(admin2, admin2_client)
    admin2_quantities = {str(row.pk): 3}
    services.update_offline_order(
        admin2_request, order.pk, order.revision,
        admin2_quantities, reason="Mengenänderung vor Preisfeststellung",
        preview_token=amendment_preview_token(
            admin2_request, order, admin2_quantities, admin=True,
        ),
    )
    campaign.refresh_from_db()
    assert campaign.revision > stale_revision
    stale_token = finalization_preview_token(admin_request, campaign)
    with pytest.raises(ValidationError, match="inzwischen geändert"):
        services.finalize_campaign_prices(
            admin_request, campaign.pk, stale_revision, preview_token=stale_token,
        )
    campaign.refresh_from_db()
    row.refresh_from_db()
    order.refresh_from_db()
    assert campaign.prices_finalized_at is None and order.status == "reserved"
    assert not Receivable.objects.exists()
    assert not OrderAudit.objects.filter(action__in={"campaign_prices_finalized", "order_confirmed"}).exists()
    services.finalize_campaign_prices(
        admin_request, campaign.pk, campaign.revision,
        preview_token=finalization_preview_token(admin_request, campaign),
    )
    campaign.refresh_from_db()
    row.refresh_from_db()
    order.refresh_from_db()
    assert campaign.prices_finalized_at is not None
    assert row.final_total_quantity == 3
    assert order.status == "confirmed"
    assert order.total_cents == 3 * row.final_unit_price_cents
    assert Receivable.objects.count() == 1
    assert OrderAudit.objects.filter(order=order, action="order_confirmed").count() == 1


def test_variable_and_fixed_amount_limits_on_create_and_changes(local_cms):
    manager, client, admin_request = _admin("orders-fix-limits")
    member_user, member, member_client = make_member("orders-fix-limits-member")
    _, _, _, product = make_catalog(manager, client, suffix="-limits")
    campaign = make_campaign(
        manager, client, title="Grosslimit variabel", product=product, price_mode="variable",
        tiers=((1, 600_000_000_000),), max_quantity=5,
    )
    row = CampaignProduct.objects.get(campaign=campaign)
    with pytest.raises(ValidationError, match="Limit"):
        services.issue_order_preview_token(campaign, member, "member", {str(row.pk): 2})
    with pytest.raises(ValidationError, match="Limit"):
        services.create_own_order(
            request_for(member_user, member_client), campaign.pk, {str(row.pk): 2},
            submission_id=uuid4(),
        )
    token = order_preview_token(campaign, member, {str(row.pk): 1})
    order = services.create_own_order(
        request_for(member_user, member_client), campaign.pk, {str(row.pk): 1},
        submission_id=uuid4(), preview_token=token,
    )
    with pytest.raises(ValidationError, match="Limit"):
        services.update_own_order(
            request_for(member_user, member_client), order.pk, order.revision, {str(row.pk): 2},
            reason="Zu viel",
        )
    with pytest.raises(ValidationError, match="Limit"):
        services.update_offline_order(
            admin_request, order.pk, order.revision, {str(row.pk): 2}, reason="Zu viel Verwaltung",
        )
    order.refresh_from_db()
    assert order.items.get().quantity == 1 and order.revision == 0

    _, _, _, fixed_product = make_catalog(manager, client, suffix="-limits-fixed")
    fixed = make_campaign(
        manager, client, title="Grosslimit fix", product=fixed_product, price_mode="fixed",
        fixed_price_cents=MAX_CENTS, max_quantity=2,
    )
    fixed_row = CampaignProduct.objects.get(campaign=fixed)
    with pytest.raises(ValidationError, match="Limit"):
        services.create_own_order(
            request_for(member_user, member_client), fixed.pk, {str(fixed_row.pk): 2},
            submission_id=uuid4(),
        )
    fixed_order = services.create_own_order(
        request_for(member_user, member_client), fixed.pk, {str(fixed_row.pk): 1},
        submission_id=uuid4(),
    )
    with pytest.raises(ValidationError, match="Limit"):
        services.update_own_order(
            request_for(member_user, member_client), fixed_order.pk, fixed_order.revision,
            {str(fixed_row.pk): 2}, reason="Zu viel fix",
        )
    fixed_order.refresh_from_db()
    assert fixed_order.total_cents == MAX_CENTS and fixed_order.items.get().quantity == 1


def test_preview_token_required_bound_and_expiring(local_cms):
    manager, client, admin_request = _admin("orders-fix-preview")
    member_user, member, member_client = make_member("orders-fix-preview-member")
    campaign = _variable_campaign(manager, client, title="Vorschau binden", tiers=((1, 1000), (5, 800)))
    row = CampaignProduct.objects.get(campaign=campaign)
    url = reverse("orders:campaign_detail", kwargs={"campaign_id": campaign.pk})
    quantities = {f"qty_{row.pk.hex}": "2"}
    missing = member_client.post(url, {"action": "order", "submission_id": str(uuid4()), **quantities})
    assert missing.status_code == HTTPStatus.BAD_REQUEST
    assert Order.objects.count() == 0
    preview = member_client.post(url, {
        "action": "preview", "submission_id": str(uuid4()), **quantities,
    }, HTTP_X_ORDER_PREVIEW="1")
    assert preview.status_code == HTTPStatus.OK
    data = preview.json()
    assert data["total_label"] == "von 16,00 € bis 20,00 €"
    token = data["preview_token"]
    assert token
    wrong = member_client.post(url, {
        "action": "order", "submission_id": str(uuid4()), **quantities,
        "preview_token": token + "x",
    })
    assert wrong.status_code == HTTPStatus.BAD_REQUEST and Order.objects.count() == 0
    changed = member_client.post(url, {
        "action": "order", "submission_id": str(uuid4()), f"qty_{row.pk.hex}": "3",
        "preview_token": token,
    })
    assert changed.status_code == HTTPStatus.BAD_REQUEST and Order.objects.count() == 0
    original_max_age = services.ORDER_PREVIEW_MAX_AGE
    services.ORDER_PREVIEW_MAX_AGE = -1
    try:
        expired = member_client.post(url, {
            "action": "order", "submission_id": str(uuid4()), **quantities,
            "preview_token": token,
        })
    finally:
        services.ORDER_PREVIEW_MAX_AGE = original_max_age
    assert expired.status_code == HTTPStatus.BAD_REQUEST and Order.objects.count() == 0
    created = member_client.post(url, {
        "action": "order", "submission_id": str(uuid4()), **quantities, "preview_token": token,
    })
    assert created.status_code == HTTPStatus.FOUND and Order.objects.count() == 1
    # Offline capture uses the same preview token requirement.
    offline = make_member("orders-fix-preview-offline", online=False)[1]
    admin_url = reverse("orders_admin:order_create") + f"?campaign={campaign.pk}&member={offline.pk}"
    offline_missing = client.post(admin_url, {
        "action": "order", "submission_id": str(uuid4()), **quantities, "reason": "Papier",
    })
    assert offline_missing.status_code == HTTPStatus.BAD_REQUEST
    offline_preview = client.post(admin_url, {
        "action": "preview", "submission_id": str(uuid4()), **quantities,
    }, HTTP_X_ORDER_PREVIEW="1")
    assert offline_preview.status_code == HTTPStatus.OK
    offline_token = offline_preview.json()["preview_token"]
    assert offline_token
    offline_created = client.post(admin_url, {
        "action": "order", "submission_id": str(uuid4()), **quantities,
        "reason": "Papier", "preview_token": offline_token,
    })
    assert offline_created.status_code == HTTPStatus.FOUND
    assert Order.objects.filter(member=offline).count() == 1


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


def _fixed_confirmed_order(manager, client, creator_name, *, price=500, quantity=4):
    user, member, member_client = make_member(creator_name)
    campaign = make_campaign(
        manager, client, title=f"Fehlmenge {creator_name}", fixed_price_cents=price, max_quantity=20,
        suffix=f"-{creator_name}",
    )
    row = CampaignProduct.objects.get(campaign=campaign)
    order = services.create_own_order(
        request_for(user, member_client), campaign.pk, {str(row.pk): quantity}, submission_id=uuid4(),
    )
    campaign = advance_to_fulfilling(request_for(manager, client), campaign)
    return campaign, row, user, member, member_client, order


def test_shortfall_credit_unpaid_replay_overcredit_and_immutability(local_cms):
    manager, client, admin_request = _admin("orders-fix-shortfall")
    campaign, row, user, member, member_client, order = _fixed_confirmed_order(
        manager, client, "orders-fix-shortfall-member", quantity=4,
    )
    widget = order.items.get()
    assert order.total_cents == 2000
    submission = uuid4()
    credit = _credit_shortfall(
        admin_request, order.pk, order.revision, {str(row.pk): 2}, submission, "Fehllieferung",
        release_token=shortfall_preview_token(
            admin_request, order, {str(row.pk): 2}, submission, "Fehllieferung",
        ),
    )
    assert credit.total_cents == 1000 and credit.submission_id == submission
    assert credit.reason == "Fehllieferung"
    assert credit.positions[0]["quantity"] == 2
    assert credit.positions[0]["unit_price_cents"] == 500
    adjustment = ReceivableAdjustment.objects.get(receivable=order.payment_receivable, source="orders:shortfall")
    assert adjustment.delta_cents == -1000
    assert adjustment.reference == f"{order.order_number}:{submission}"
    assert str(credit.adjustment_id) == str(adjustment.pk)
    assert balances.liability(order.payment_receivable) == 1000
    assert balances.outstanding(order.payment_receivable) == 1000
    order.refresh_from_db()
    widget.refresh_from_db()
    assert order.total_cents == 2000 and order.status == "confirmed"
    assert widget.quantity == 4 and widget.unit_price_cents == 500 and widget.line_total_cents == 2000
    audit = OrderAudit.objects.get(order=order, action="order_shortfall_credited")
    assert audit.details["total_cents"] == 1000 and audit.details["reason"] == "Fehllieferung"
    assert audit.details["adjustment_id"] == str(adjustment.pk)
    with pytest.raises(ValueError, match="unveränderlich"):
        OrderShortfallCredit.objects.filter(pk=credit.pk).update(reason="geändert")
    with pytest.raises(ValueError, match="unveränderlich"):
        credit.reason = "geändert"
        credit.save()
    with pytest.raises(ValueError, match="unveränderlich"):
        credit.delete()
    # Idempotent replay returns the same credit without duplicate booking/audit.
    replay = _credit_shortfall(
        admin_request, order.pk, order.revision, {str(row.pk): 2}, submission, "Fehllieferung",
    )
    assert replay.pk == credit.pk
    assert OrderShortfallCredit.objects.count() == 1
    assert ReceivableAdjustment.objects.filter(source="orders:shortfall").count() == 1
    assert OrderAudit.objects.filter(order=order, action="order_shortfall_credited").count() == 1
    with pytest.raises(ValidationError, match="anderen Angaben"):
        _credit_shortfall(
            admin_request, order.pk, order.revision, {str(row.pk): 1}, submission, "Fehllieferung",
        )
    with pytest.raises(ValidationError, match="anderen Angaben"):
        _credit_shortfall(
            admin_request, order.pk, order.revision, {str(row.pk): 2}, submission, "Anderer Grund",
        )
    with pytest.raises(ValidationError, match="überschreitet|noch offene Menge"):
        _credit_shortfall(
            admin_request, order.pk, order.revision, {str(row.pk): 3}, uuid4(), "Zu viel",
        )
    rest_submission = uuid4()
    second = _credit_shortfall(
        admin_request, order.pk, order.revision, {str(row.pk): 2}, rest_submission, "Rest",
        release_token=shortfall_preview_token(
            admin_request, order, {str(row.pk): 2}, rest_submission, "Rest",
        ),
    )
    assert second.total_cents == 1000
    order.refresh_from_db()
    assert balances.liability(order.payment_receivable) == 0
    with pytest.raises(ValidationError, match="überschreitet|vollständig"):
        _credit_shortfall(
            admin_request, order.pk, order.revision, {str(row.pk): 1}, uuid4(), "Noch mehr",
        )
    # Cancellation after a credit is fail-closed and never creates a second adjustment.
    adjustments_before = ReceivableAdjustment.objects.filter(receivable=order.payment_receivable).count()
    with pytest.raises(ValidationError, match="Gutschrift"):
        services.cancel_offline_order(admin_request, order.pk, order.revision, "Doch storniert")
    order.refresh_from_db()
    assert order.status == "confirmed"
    assert ReceivableAdjustment.objects.filter(receivable=order.payment_receivable).count() == adjustments_before
    assert not OrderAudit.objects.filter(order=order, action="order_cancelled").exists()
    assert integrity.scan() == {}


def test_shortfall_credit_releases_allocations_newest_first_and_preserves_credit(local_cms):
    manager, client, admin_request = _admin("orders-fix-shortfall-paid")
    campaign, row, user, member, member_client, order = _fixed_confirmed_order(
        manager, client, "orders-fix-shortfall-paid-member", quantity=4,
    )
    older_payment = ledger.record_manual_payment(
        member=member, source="synthetic", reference="shortfall-old-pay", amount_cents=600,
        method="bank", reason="Ältere Teilzahlung", actor=manager,
    )
    ledger.allocate(
        payment=older_payment, receivable=order.payment_receivable, source="synthetic",
        reference="shortfall-old-alloc", amount_cents=600, reason="Ältere Zuordnung", actor=manager,
    )
    newer_payment = ledger.record_manual_payment(
        member=member, source="synthetic", reference="shortfall-new-pay", amount_cents=900,
        method="bank", reason="Neuere Teilzahlung", actor=manager,
    )
    newer_allocation = ledger.allocate(
        payment=newer_payment, receivable=order.payment_receivable, source="synthetic",
        reference="shortfall-new-alloc", amount_cents=900, reason="Neuere Zuordnung", actor=manager,
    )
    assert balances.assigned(order.payment_receivable) == 1500
    submission = uuid4()
    _credit_shortfall(
        admin_request, order.pk, order.revision, {str(row.pk): 2}, submission, "Teilfehlmenge",
        release_token=shortfall_preview_token(
            admin_request, order, {str(row.pk): 2}, submission, "Teilfehlmenge",
        ),
    )
    order.refresh_from_db()
    assert balances.liability(order.payment_receivable) == 1000
    assert balances.assigned(order.payment_receivable) == 1000
    assert balances.outstanding(order.payment_receivable) == 0
    releases = list(AllocationRelease.objects.filter(source="orders:shortfall").order_by("pk"))
    assert len(releases) == 1
    assert releases[0].allocation_id == newer_allocation.pk
    assert releases[0].amount_cents == 500
    assert balances.credit(newer_payment) == 500 and balances.credit(older_payment) == 0
    assert str(newer_payment.pk) and str(older_payment.pk)
    second_submission = uuid4()
    _credit_shortfall(
        admin_request, order.pk, order.revision, {str(row.pk): 1}, second_submission, "Restfehlmenge",
        release_token=shortfall_preview_token(
            admin_request, order, {str(row.pk): 1}, second_submission, "Restfehlmenge",
        ),
    )
    order.refresh_from_db()
    assert balances.liability(order.payment_receivable) == 500
    assert balances.assigned(order.payment_receivable) == 500
    assert balances.outstanding(order.payment_receivable) == 0
    assert balances.credit(newer_payment) == 900 and balances.credit(older_payment) == 100
    assert AllocationRelease.objects.filter(source="orders:shortfall").count() == 3
    assert integrity.scan() == {}

    # Fully paid order releases the exact over-assigned amount and keeps the rest as payment credit.
    campaign2, row2, user2, member2, client2, order2 = _fixed_confirmed_order(
        manager, client, "orders-fix-shortfall-full", quantity=2,
    )
    payment = ledger.record_manual_payment(
        member=member2, source="synthetic", reference="shortfall-full-pay", amount_cents=1000,
        method="bank", reason="Vollzahlung", actor=manager,
    )
    ledger.allocate(
        payment=payment, receivable=order2.payment_receivable, source="synthetic",
        reference="shortfall-full-alloc", amount_cents=1000, reason="Vollzahlung", actor=manager,
    )
    full_submission = uuid4()
    _credit_shortfall(
        admin_request, order2.pk, order2.revision, {str(row2.pk): 1}, full_submission, "Voll bezahlt",
        release_token=shortfall_preview_token(
            admin_request, order2, {str(row2.pk): 1}, full_submission, "Voll bezahlt",
        ),
    )
    assert balances.liability(order2.payment_receivable) == 500
    assert balances.assigned(order2.payment_receivable) == 500
    assert balances.credit(payment) == 500
    assert integrity.scan() == {}


def test_shortfall_credit_permissions_status_http_form_ui_and_fulfilled(local_cms):
    manager, client, admin_request = _admin("orders-fix-shortfall-http")
    campaign, row, user, member, member_client, order = _fixed_confirmed_order(
        manager, client, "orders-fix-shortfall-http-member", quantity=2,
    )
    campaign_only, campaign_only_client = account(
        "orders-fix-shortfall-campaign-only", ORDERS_MANAGE, scope=("orders", str(campaign.pk)),
    )
    with pytest.raises(PermissionDenied):
        _credit_shortfall(
            request_for(campaign_only, campaign_only_client), order.pk, order.revision,
            {str(row.pk): 1}, uuid4(), "Ohne Mitgliedsscope",
        )
    wrong_member, wrong_member_client = account("orders-fix-shortfall-wrong", ORDERS_MANAGE)
    DirectPermissionGrant.objects.create(
        user=wrong_member, permission=MEMBERS_READ, scope_resource="members", scope_id=str(uuid4()),
    )
    with pytest.raises(PermissionDenied):
        _credit_shortfall(
            request_for(wrong_member, wrong_member_client), order.pk, order.revision,
            {str(row.pk): 1}, uuid4(), "Falscher Scope",
        )
    with pytest.raises(PermissionDenied):
        _credit_shortfall(
            request_for(user, member_client), order.pk, order.revision,
            {str(row.pk): 1}, uuid4(), "Mitglied ohne Verwaltungsrecht",
        )
    url = reverse("orders_admin:order_detail", kwargs={"order_id": order.pk})
    page = client.get(url)
    assert page.status_code == HTTPStatus.OK
    html = page.content.decode()
    assert "Fehlmenge gutschreiben" in html and "Fehlmengen-Gutschrift" in html
    assert 'name="submission_id"' in html and 'name="confirm"' in html
    assert f'name="shortfall_{row.pk.hex}"' in html
    assert "Vorschau und Freigabeplan berechnen" in html
    assert OrderShortfallCredit.objects.count() == 0
    submission = uuid4()
    payload = {
        "action": "shortfall_credit", "expected": order.revision, "submission_id": str(submission),
        f"shortfall_{row.pk.hex}": "1", "reason": "Fehllieferung",
        "short_delivery_reference": "Lieferschein 9", "final_short_delivery_confirmed": "on",
    }
    assert client.post(url, payload).status_code == HTTPStatus.BAD_REQUEST
    assert client.post(url, {**payload, "confirm": "on", "reason": ""}).status_code == HTTPStatus.BAD_REQUEST
    assert client.post(url, {**payload, "confirm": "on", "expected": 99}).status_code == HTTPStatus.BAD_REQUEST
    assert client.post(url, {**payload, "confirm": "on"}).status_code == HTTPStatus.BAD_REQUEST
    assert OrderShortfallCredit.objects.count() == 0
    preview_payload = {
        "action": "shortfall_preview", "expected": order.revision,
        "submission_id": str(submission), f"shortfall_{row.pk.hex}": "1",
        "reason": "Fehllieferung", "short_delivery_reference": "Lieferschein 9",
        "final_short_delivery_confirmed": "on",
    }
    preview_page = client.post(url, preview_payload)
    assert preview_page.status_code == HTTPStatus.OK
    preview_context = preview_page.context["shortfall_preview"]
    assert preview_context["new_liability_label"] == "5,00 €"
    release_token = preview_page.context["shortfall_release_token"]
    assert release_token
    preview_html = preview_page.content.decode()
    assert "Gutschriftvorschau" in preview_html and "5,00 €" in preview_html
    assert "Fehlmengen-Gutschrift speichern" in preview_html
    created = client.post(url, {**payload, "confirm": "on", "release_token": release_token})
    assert created.status_code == HTTPStatus.FOUND
    assert OrderShortfallCredit.objects.count() == 1
    credit = OrderShortfallCredit.objects.get()
    replay = client.post(url, {**payload, "confirm": "on", "release_token": release_token})
    assert replay.status_code == HTTPStatus.FOUND
    assert OrderShortfallCredit.objects.filter(pk=credit.pk).count() == 1
    assert OrderAudit.objects.filter(order=order, action="order_shortfall_credited").count() == 1
    assert client.post(url, {
        **payload, "confirm": "on", f"shortfall_{row.pk.hex}": "2",
    }).status_code == HTTPStatus.BAD_REQUEST
    detail = client.get(url)
    detail_html = detail.content.decode()
    assert "Fehlmengen-Gutschriften" in detail_html and "Fehllieferung" in detail_html
    assert "5,00 €" in detail_html
    member_page = member_client.get(reverse("orders:order_detail", kwargs={"order_id": order.pk}))
    assert member_page.status_code == HTTPStatus.OK
    assert "Fehlmengen-Gutschriften" in member_page.content.decode()
    # Fully picked or fully accounted orders reject further shortfall credits.
    order.refresh_from_db()
    services.mark_pickup_ready(admin_request, order.pk, order.revision)
    order.refresh_from_db()
    services.mark_collected(admin_request, order.pk, order.revision, note="Abgeholt")
    order.refresh_from_db()
    assert order.status == "fulfilled"
    with pytest.raises(ValidationError, match="vollständig"):
        _credit_shortfall(
            admin_request, order.pk, order.revision, {str(row.pk): 1}, uuid4(), "Nach Abholung",
        )
    # Reserved orders are denied.
    variable = _variable_campaign(manager, client, title="Offen")
    vrow = CampaignProduct.objects.get(campaign=variable)
    vtoken = order_preview_token(variable, member, {str(vrow.pk): 1})
    reserved = services.create_own_order(
        request_for(user, member_client), variable.pk, {str(vrow.pk): 1},
        submission_id=uuid4(), preview_token=vtoken,
    )
    with pytest.raises(ValidationError, match="bestätigte oder abgeholte"):
        _credit_shortfall(
            admin_request, reserved.pk, reserved.revision, {str(vrow.pk): 1}, uuid4(), "Nicht bestätigt",
        )


def test_admin_confirmed_variable_correction_after_finalization(local_cms):
    manager, client, admin_request = _admin("orders-fix-correction")
    member_user, member, member_client = make_member("orders-fix-correction-member")
    campaign = _variable_campaign(
        manager, client, title="Korrektur nach Finalisierung",
        tiers=((1, 1200), (5, 1000), (10, 800)), max_quantity=20,
    )
    row = CampaignProduct.objects.get(campaign=campaign)
    quantities = {str(row.pk): 5}
    token = order_preview_token(campaign, member, quantities)
    order = services.create_own_order(
        request_for(member_user, member_client), campaign.pk, quantities,
        submission_id=uuid4(), preview_token=token,
    )
    campaign.refresh_from_db()
    services.close_campaign(admin_request, campaign.pk, campaign.revision)
    campaign.refresh_from_db()
    services.finalize_campaign_prices(
        admin_request, campaign.pk, campaign.revision,
        preview_token=finalization_preview_token(admin_request, campaign),
    )
    campaign.refresh_from_db()
    row.refresh_from_db()
    order.refresh_from_db()
    assert row.final_unit_price_cents == 1000 and row.final_total_quantity == 5
    assert order.status == "confirmed" and order.total_cents == 5000
    detail_url = reverse("orders_admin:order_detail", kwargs={"order_id": order.pk})
    edit_url = reverse("orders_admin:order_edit", kwargs={"order_id": order.pk})
    detail = client.get(detail_url)
    assert detail.status_code == HTTPStatus.OK and "Bestellung korrigieren" in detail.content.decode()
    editor = client.get(edit_url)
    assert editor.status_code == HTTPStatus.OK
    reason_missing = client.post(edit_url, {
        "expected": order.revision, f"qty_{row.pk.hex}": "4", "reason": "",
    })
    assert reason_missing.status_code == HTTPStatus.BAD_REQUEST
    order.refresh_from_db()
    assert order.total_cents == 5000 and order.revision == 1
    correction_quantities = {str(row.pk): "4"}
    correction_token = amendment_preview_token(
        admin_request, order, correction_quantities, admin=True,
    )
    corrected = client.post(edit_url, {
        "expected": order.revision, f"qty_{row.pk.hex}": "4",
        "reason": "Menge telefonisch korrigiert", "preview_token": correction_token,
    })
    assert corrected.status_code == HTTPStatus.FOUND
    order.refresh_from_db()
    row.refresh_from_db()
    campaign.refresh_from_db()
    assert order.total_cents == 4 * 1000  # established final price, no tier recalculation
    original_item = order.items.get()
    assert original_item.quantity == 5 and original_item.unit_price_cents == 1000
    assert apply_effective_quantities([original_item])[0].effective_quantity == 4
    assert row.final_unit_price_cents == 1000 and row.final_total_quantity == 5
    adjustment = ReceivableAdjustment.objects.get(
        receivable=order.payment_receivable, source="orders:amend",
    )
    assert adjustment.reference == f"{order.order_number}:{order.revision}"
    assert adjustment.delta_cents == 4000 - 5000
    audit = OrderAudit.objects.get(order=order, action="order_amended")
    assert audit.details["source"] == "verwaltung"
    assert audit.details["reason"] == "Menge telefonisch korrigiert"
    assert audit.details["total_after"] == 4000 and len(audit.details["before"]) == 1
    assert campaign.revision >= 1
    # An assigned receivable blocks correction; pickup readiness also blocks it.
    second_campaign = _variable_campaign(
        manager, client, title="Korrektur gesperrt", tiers=((1, 1000),), max_quantity=10,
    )
    second_row = CampaignProduct.objects.get(campaign=second_campaign)
    second_token = order_preview_token(second_campaign, member, {str(second_row.pk): 2})
    second_order = services.create_own_order(
        request_for(member_user, member_client), second_campaign.pk, {str(second_row.pk): 2},
        submission_id=uuid4(), preview_token=second_token,
    )
    second_campaign.refresh_from_db()
    services.close_campaign(admin_request, second_campaign.pk, second_campaign.revision)
    second_campaign.refresh_from_db()
    services.finalize_campaign_prices(
        admin_request, second_campaign.pk, second_campaign.revision,
        preview_token=finalization_preview_token(admin_request, second_campaign),
    )
    second_order.refresh_from_db()
    payment = ledger.record_manual_payment(
        member=member, source="synthetic", reference="correction-pay", amount_cents=500,
        method="bank", reason="Teilzahlung", actor=manager,
    )
    ledger.allocate(
        payment=payment, receivable=second_order.payment_receivable, source="synthetic",
        reference="correction-alloc", amount_cents=500, reason="Teilzahlung", actor=manager,
    )
    with pytest.raises(ValidationError, match="zugeordnet"):
        services.update_offline_order(
            admin_request, second_order.pk, second_order.revision, {str(second_row.pk): 1},
            reason="Trotz Zahlung",
        )
    second_order.refresh_from_db()
    assert second_order.total_cents == 2000
    third_campaign = _variable_campaign(
        manager, client, title="Korrektur Abholung", tiers=((1, 1000),), max_quantity=10,
    )
    third_row = CampaignProduct.objects.get(campaign=third_campaign)
    third_token = order_preview_token(third_campaign, member, {str(third_row.pk): 2})
    third_order = services.create_own_order(
        request_for(member_user, member_client), third_campaign.pk, {str(third_row.pk): 2},
        submission_id=uuid4(), preview_token=third_token,
    )
    third_campaign.refresh_from_db()
    services.close_campaign(admin_request, third_campaign.pk, third_campaign.revision)
    third_campaign.refresh_from_db()
    services.finalize_campaign_prices(
        admin_request, third_campaign.pk, third_campaign.revision,
        preview_token=finalization_preview_token(admin_request, third_campaign),
    )
    third_order.refresh_from_db()
    services.mark_pickup_ready(admin_request, third_order.pk, third_order.revision)
    third_order.refresh_from_db()
    with pytest.raises(ValidationError, match="Abholung"):
        services.update_offline_order(
            admin_request, third_order.pk, third_order.revision, {str(third_row.pk): 1},
            reason="Nach Abholbereit",
        )
    assert client.get(
        reverse("orders_admin:order_edit", kwargs={"order_id": third_order.pk}),
    ).status_code == HTTPStatus.FORBIDDEN


def _legacy_reserved_order(admin, campaign, row, member, number):
    order = Order.objects.create(
        order_number=number, member=member, campaign=campaign, status="reserved",
        pickup_status="not_ready", source="member", created_by=admin, revision=0,
    )
    OrderItem.objects.create(
        order=order, campaign_product=row, product_name=row.product.name,
        category_name=row.product.category.name, supplier_name=row.product.supplier.name,
        unit_name=row.product.unit.name, unit_abbreviation=row.product.unit.abbreviation,
        quantity=2,
    )
    return order


def test_legacy_reserved_order_confirmation_ui_member_and_admin(local_cms):
    manager, client, admin_request = _admin("orders-fix-legacy-ui")
    member_user, member, member_client = make_member("orders-fix-legacy-ui-member")
    admin2, admin2_client = account(
        "orders-fix-legacy-ui-admin", ORDERS_MANAGE, MEMBERS_READ, MEMBERS_MANAGE,
    )
    campaign = _variable_campaign(manager, client, title="Altbestand UI", tiers=((1, 500),))
    row = CampaignProduct.objects.get(campaign=campaign)
    now = timezone.now()
    row.final_total_quantity = 2
    row.final_unit_price_cents = 500
    row.save(update_fields=["final_total_quantity", "final_unit_price_cents", "updated_at"])
    campaign.status = "closed"
    campaign.prices_finalized_at = now
    campaign.revision = 1
    campaign.save(update_fields=["status", "prices_finalized_at", "revision", "updated_at"])
    member_order = _legacy_reserved_order(manager, campaign, row, member, "SB-LEG-UI-1")
    detail_url = reverse("orders:order_detail", kwargs={"order_id": member_order.pk})
    member_page = member_client.get(detail_url)
    assert member_page.status_code == HTTPStatus.OK
    html = member_page.content.decode()
    assert "Altbestellung verbindlich bestätigen" in html
    assert "Bestellung verbindlich bestätigen" in html
    assert "10,00 €" in html
    confirmed = member_client.post(detail_url, {
        "action": "confirm", "expected": member_order.revision, "confirm": "on",
        "reason": "Papierbestätigung",
    })
    assert confirmed.status_code == HTTPStatus.FOUND
    member_order.refresh_from_db()
    assert member_order.status == "confirmed" and member_order.total_cents == 1000
    assert member_order.payment_receivable.amount_cents == 1000
    assert b'name="action" value="confirm"' not in member_client.get(detail_url).content

    other_user, other_member, _other_client = make_member("orders-fix-legacy-ui-member2")
    admin_order = _legacy_reserved_order(manager, campaign, row, other_member, "SB-LEG-UI-2")
    admin_url = reverse("orders_admin:order_detail", kwargs={"order_id": admin_order.pk})
    admin_page = admin2_client.get(admin_url)
    assert admin_page.status_code == HTTPStatus.OK and "Bestellung verbindlich bestätigen" in admin_page.content.decode()
    confirmed_admin = admin2_client.post(admin_url, {
        "action": "confirm", "expected": admin_order.revision, "confirm": "on",
    })
    assert confirmed_admin.status_code == HTTPStatus.FOUND
    admin_order.refresh_from_db()
    assert admin_order.status == "confirmed" and admin_order.payment_receivable.amount_cents == 1000
    assert other_user.is_active and member_user.is_active


def test_suspended_member_rights_block_own_edit_cancel_but_admin_continues(local_cms):
    manager, client, admin_request = _admin("orders-fix-suspend")
    member_user, member, member_client = make_member("orders-fix-suspend-member")
    campaign = _variable_campaign(manager, client, title="Ruhen", tiers=((1, 500),))
    row = CampaignProduct.objects.get(campaign=campaign)
    token = order_preview_token(campaign, member, {str(row.pk): 2})
    order = services.create_own_order(
        request_for(member_user, member_client), campaign.pk, {str(row.pk): 2},
        submission_id=uuid4(), preview_token=token,
    )
    member.rights_suspended = True
    member.save(update_fields=["rights_suspended"])
    detail_url = reverse("orders:order_detail", kwargs={"order_id": order.pk})
    edit_url = reverse("orders:order_edit", kwargs={"order_id": order.pk})
    assert member_client.get(reverse("orders:my_orders")).status_code == HTTPStatus.OK
    detail = member_client.get(detail_url)
    assert detail.status_code == HTTPStatus.OK
    assert b'value="cancel"' not in detail.content
    assert member_client.get(edit_url).status_code == HTTPStatus.FORBIDDEN
    with pytest.raises(ValidationError, match="Mitgliedsrechte ruhen derzeit"):
        services.update_own_order(
            request_for(member_user, member_client), order.pk, order.revision, {str(row.pk): 1},
        )
    with pytest.raises(ValidationError, match="Mitgliedsrechte ruhen derzeit"):
        services.cancel_own_order(
            request_for(member_user, member_client), order.pk, order.revision, reason="Eigenes Storno",
        )
    cancelled_post = member_client.post(detail_url, {
        "action": "cancel", "expected": order.revision, "confirm": "on", "reason": "Eigenes Storno",
    })
    assert cancelled_post.status_code == HTTPStatus.BAD_REQUEST
    order.refresh_from_db()
    assert order.status == "reserved" and order.items.get().quantity == 2
    assert not OrderAudit.objects.filter(order=order, action__in={"order_updated", "order_cancelled"}).exists()
    # Administration continues to correct and cancel with reason/audit despite suspended rights.
    admin_quantities = {str(row.pk): 3}
    corrected = services.update_offline_order(
        admin_request, order.pk, order.revision, admin_quantities, reason="Verwaltung korrigiert",
        preview_token=amendment_preview_token(
            admin_request, order, admin_quantities, admin=True,
        ),
    )
    assert corrected.revision == 1 and corrected.items.get().quantity == 3
    cancelled = services.cancel_offline_order(admin_request, order.pk, corrected.revision, "Verwaltung storniert")
    assert cancelled.status == "cancelled" and cancelled.cancellation_reason == "Verwaltung storniert"
    assert OrderAudit.objects.filter(order=order, action="order_cancelled", details__source="verwaltung").count() == 1
    assert member_client.get(reverse("orders:my_orders")).status_code == HTTPStatus.OK
