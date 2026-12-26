"""PostgreSQL integration tests for #56/#57 overviews, CSV, UI, tasks and query growth."""
import csv
import io
import re
from datetime import timedelta
from http import HTTPStatus
from uuid import uuid4

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import DirectPermissionGrant
from members.models import MembershipStatusPeriod
from orders import audit_history, export, selectors, services
from orders.models import Campaign, CampaignProduct, Order, OrderAudit, OrderExportRun
from payments import ledger
from website import portal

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

PREVIEW_QUANTITY = 6
EDITED_QUANTITY = 8
CONFIRMED_TOTAL_CENTS = 8000
DASHBOARD_QUERY_BUDGET = 95
PAGINATION_PAGE_SIZE = 25
EXPECTED_TIER_COUNT = 2
EDITED_MAX_QUANTITY = 25
ADMIN_CORRECTED_QUANTITY = 5


def _assert_preview_csrf_and_create(member_client, user, campaign, row):
    detail_url = reverse("orders:campaign_detail", kwargs={"campaign_id": campaign.pk})
    page = member_client.get(detail_url)
    assert page.status_code == HTTPStatus.OK
    html = page.content.decode()
    assert 'data-order-preview-form' in html and 'data-order-preview-result' in html
    assert f'name="qty_{row.pk.hex}"' in html
    assert 'name="submission_id"' in html
    assert "Verbindliche Bestellung" in html
    assert "Unverbindliche Reservierung" not in html and "Unverbindlich reservieren" not in html
    field_ids = ids(html)
    assert len(field_ids) == len(set(field_ids))
    assert order_count() == 0
    # Read-only live preview returns server-computed JSON and never creates an order.
    preview = member_client.post(detail_url, {
        "action": "preview", "submission_id": str(uuid4()), f"qty_{row.pk.hex}": str(PREVIEW_QUANTITY),
    }, HTTP_X_ORDER_PREVIEW="1")
    assert preview.status_code == HTTPStatus.OK and preview["X-Order-Preview"] == "1"
    data = preview.json()
    assert data["variable_pending"] is True and data["has_errors"] is False
    assert data["rows"][0]["quantity"] == PREVIEW_QUANTITY
    assert data["rows"][0]["unit_price"] == "von 8,00 € bis 10,00 €"
    assert data["rows"][0]["line_total"] == "von 48,00 € bis 60,00 €"
    assert data["total_label"] == "von 48,00 € bis 60,00 €"
    preview_token = data["preview_token"]
    assert preview_token
    assert order_count() == 0
    invalid = member_client.post(detail_url, {
        "action": "preview", "submission_id": str(uuid4()), f"qty_{row.pk.hex}": "21",
    }, HTTP_X_ORDER_PREVIEW="1")
    assert invalid.status_code == HTTPStatus.OK
    assert invalid.json()["has_errors"] is True
    assert invalid.json()["errors"]
    # Ordinary preview POST stays usable without JavaScript and creates no order.
    rendered = member_client.post(detail_url, {
        "action": "preview", "submission_id": str(uuid4()), f"qty_{row.pk.hex}": str(PREVIEW_QUANTITY),
    })
    assert rendered.status_code == HTTPStatus.OK and b"Vorschau" in rendered.content
    assert order_count() == 0
    # CSRF is mandatory for writes.
    strict = Client(enforce_csrf_checks=True)
    strict.force_login(user)
    sub = uuid4()
    assert strict.post(detail_url, {
        "action": "order", "submission_id": str(sub), f"qty_{row.pk.hex}": str(PREVIEW_QUANTITY),
        "preview_token": preview_token,
    }).status_code == HTTPStatus.FORBIDDEN
    assert order_count() == 0
    # Invalid order input returns 400 and no order.
    bad = member_client.post(detail_url, {
        "action": "order", "submission_id": str(uuid4()), f"qty_{row.pk.hex}": "0",
        "preview_token": preview_token,
    })
    assert bad.status_code == HTTPStatus.BAD_REQUEST and order_count() == 0
    created = member_client.post(detail_url, {
        "action": "order", "submission_id": str(sub), f"qty_{row.pk.hex}": str(PREVIEW_QUANTITY),
        "preview_token": preview_token,
    })
    assert created.status_code == HTTPStatus.FOUND
    order = Order.objects.get()
    assert order.status == "reserved" and order.total_cents is None
    order_url = reverse("orders:order_detail", kwargs={"order_id": order.pk})
    assert created.url == order_url
    # Double submit with identical submission id is idempotent (same redirect, no duplicate).
    again = member_client.post(detail_url, {
        "action": "order", "submission_id": str(sub), f"qty_{row.pk.hex}": str(PREVIEW_QUANTITY),
    })
    assert again.status_code == HTTPStatus.FOUND and again.url == created.url
    assert order_count() == 1
    return order, order_url


def _assert_order_detail_edit_and_cancel(member_client, user, campaign, row, order):
    # GET order detail is read-only; cancel requires CSRF + explicit confirmation.
    order_url = reverse("orders:order_detail", kwargs={"order_id": order.pk})
    order_page = member_client.get(order_url)
    assert order_page.status_code == HTTPStatus.OK
    assert len(ids(order_page.content.decode())) == len(set(ids(order_page.content.decode())))
    order_html = order_page.content.decode()
    assert 'name="action" value="cancel"' in order_html
    assert "Verbindlich bestellt (Preis ausstehend)" in order_html
    assert "Voraussichtlicher Rechnungsbetrag" in order_html
    assert "von 48,00 € bis 60,00 €" in order_html
    assert "Reservierung" not in order_html
    assert Order.objects.get(pk=order.pk).status == "reserved"
    strict = Client(enforce_csrf_checks=True)
    strict.force_login(user)
    assert strict.post(order_url, {"action": "cancel", "expected": 0, "confirm": "on"}).status_code == HTTPStatus.FORBIDDEN
    assert Order.objects.get(pk=order.pk).status == "reserved"
    missing_confirm = member_client.post(order_url, {"action": "cancel", "expected": 0})
    assert missing_confirm.status_code == HTTPStatus.BAD_REQUEST
    assert Order.objects.get(pk=order.pk).status == "reserved"
    # Edit page also uses unique ids and stale revision protection.
    edit_url = reverse("orders:order_edit", kwargs={"order_id": order.pk})
    edit_page = member_client.get(edit_url)
    assert edit_page.status_code == HTTPStatus.OK
    assert len(ids(edit_page.content.decode())) == len(set(ids(edit_page.content.decode())))
    edit_quantities = {str(row.pk): str(EDITED_QUANTITY)}
    edit_token = amendment_preview_token(
        request_for(user, member_client), order, edit_quantities,
    )
    edited = member_client.post(edit_url, {
        "expected": 0, f"qty_{row.pk.hex}": str(EDITED_QUANTITY), "reason": "Mehr",
        "preview_token": edit_token,
    })
    assert edited.status_code == HTTPStatus.FOUND
    order.refresh_from_db()
    assert order.revision == 1 and order.items.get().quantity == EDITED_QUANTITY
    stale = member_client.post(edit_url, {"expected": 0, f"qty_{row.pk.hex}": "9"})
    assert stale.status_code == HTTPStatus.BAD_REQUEST
    assert order.items.get().quantity == EDITED_QUANTITY
    # Own unconfirmed reservation can be cancelled through the portal form (another member,
    # because one member cannot hold two active self-service orders for the same campaign).
    second_user, second_member, second_client = make_member("orders-http-second-member")
    second_reservation = services.create_own_order(
        request_for(second_user, second_client), campaign.pk, {str(row.pk): 2}, submission_id=uuid4(),
        preview_token=order_preview_token(campaign, second_member, {str(row.pk): 2}),
    )
    second_url = reverse("orders:order_detail", kwargs={"order_id": second_reservation.pk})
    cancelled = second_client.post(second_url, {
        "action": "cancel", "expected": 0, "confirm": "on", "reason": "Doch nicht",
    })
    assert cancelled.status_code == HTTPStatus.FOUND
    second_reservation.refresh_from_db()
    assert second_reservation.status == "cancelled"
    assert second_reservation.cancellation_reason == "Doch nicht"
    assert OrderAudit.objects.filter(order=second_reservation, action="order_cancelled").count() == 1


def make_fixed_order(manager, client, member_user, member_client, **options):
    allowed = {"price", "quantity", "title"}
    if not set(options) <= allowed:
        raise TypeError("Unbekannte Bestelloption.")
    price = options.get("price", 1000)
    quantity = options.get("quantity", 1)
    title = options.get("title", "Kampagne")
    campaign = make_campaign(
        manager, client, title=title, fixed_price_cents=price, max_quantity=50,
        suffix=f"-{uuid4().hex[:4]}",
    )
    row = CampaignProduct.objects.get(campaign=campaign)
    order = services.create_own_order(
        request_for(member_user, member_client), campaign.pk, {str(row.pk): quantity},
        submission_id=uuid4(),
    )
    return campaign, row, order


def admin_ctx(name="orders-ui-admin"):
    manager, client = account(name, ORDERS_MANAGE, MEMBERS_READ, MEMBERS_MANAGE)
    approve_orders("ORDINARY", True, actor=manager)
    return manager, client, request_for(manager, client)


def csv_rows(response):
    return list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig")), delimiter=";"))


def ids(content):
    return re.findall(r'\bid="([^"]+)"', content)


def test_member_history_and_admin_order_scope_negative_authorization(local_cms):
    manager, client, admin_request = admin_ctx("orders-scope-admin")
    user_a, member_a, client_a = make_member("orders-scope-a")
    user_b, member_b, client_b = make_member("orders-scope-b")
    campaign, row, order_a = make_fixed_order(manager, client, user_a, client_a, title="Scope A")
    order_b = services.create_own_order(
        request_for(user_b, client_b), campaign.pk, {str(row.pk): 1}, submission_id=uuid4(),
    )
    # Member sees only own orders, never foreign order pages or actions.
    own = client_a.get(reverse("orders:my_orders"))
    assert own.status_code == HTTPStatus.OK
    assert order_a.order_number.encode() in own.content
    assert order_b.order_number.encode() not in own.content
    detail_a = client_a.get(reverse("orders:order_detail", kwargs={"order_id": order_a.pk}))
    assert detail_a.status_code == HTTPStatus.OK
    assert order_a.order_number.encode() in detail_a.content
    assert order_b.order_number.encode() not in detail_a.content
    assert client_a.get(reverse("orders:order_detail", kwargs={"order_id": order_b.pk})).status_code == HTTPStatus.FORBIDDEN
    assert client_a.get(reverse("orders:order_edit", kwargs={"order_id": order_b.pk})).status_code == HTTPStatus.FORBIDDEN
    assert client_a.post(reverse("orders:order_detail", kwargs={"order_id": order_b.pk}), {
        "action": "cancel", "expected": 0, "confirm": "on",
    }).status_code == HTTPStatus.FORBIDDEN
    # Unbound synthetic admin session cannot act as member.
    assert client.get(reverse("orders:my_orders")).status_code == HTTPStatus.FORBIDDEN

    # Admin list requires orders.manage + fresh member scope.
    campaign_only, campaign_only_client = account(
        "orders-scope-campaign-only", ORDERS_MANAGE, scope=("orders", str(campaign.pk)),
    )
    assert campaign_only_client.get(reverse("orders_admin:campaign_list")).status_code == HTTPStatus.OK
    assert campaign_only_client.get(reverse("orders_admin:order_list")).status_code == HTTPStatus.FORBIDDEN
    assert campaign_only_client.get(reverse("orders_admin:order_detail", kwargs={"order_id": order_a.pk})).status_code == HTTPStatus.FORBIDDEN
    member_scoped, member_scoped_client = account(
        "orders-scope-campaign-member", ORDERS_MANAGE, scope=("orders", str(campaign.pk)),
    )
    grant = DirectPermissionGrant.objects.create(
        user=member_scoped, permission=MEMBERS_READ, scope_resource="members", scope_id=str(member_a.pk),
    )
    listing = member_scoped_client.get(reverse("orders_admin:order_list"))
    assert listing.status_code == HTTPStatus.OK
    assert order_a.order_number.encode() in listing.content
    assert order_b.order_number.encode() not in listing.content
    assert member_scoped_client.get(
        reverse("orders_admin:order_detail", kwargs={"order_id": order_a.pk}),
    ).status_code == HTTPStatus.OK
    assert member_scoped_client.get(
        reverse("orders_admin:order_detail", kwargs={"order_id": order_b.pk}),
    ).status_code == HTTPStatus.FORBIDDEN
    # Revocation removes access immediately; MFA loss removes privileged access.
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    assert member_scoped_client.get(reverse("orders_admin:order_list")).status_code == HTTPStatus.FORBIDDEN
    assert member_scoped_client.get(
        reverse("orders_admin:order_detail", kwargs={"order_id": order_a.pk}),
    ).status_code == HTTPStatus.FORBIDDEN
    grant.revoked_at = None
    grant.save(update_fields=["revoked_at"])
    assert member_scoped_client.get(reverse("orders_admin:order_list")).status_code == HTTPStatus.OK
    manager.mfa_device.delete()
    assert client.get(reverse("orders_admin:order_list")).status_code == HTTPStatus.FORBIDDEN
    assert client.get(reverse("orders_admin:campaign_list")).status_code == HTTPStatus.FORBIDDEN
    # Member membership end removes member portal access.
    MembershipStatusPeriod.objects.filter(member=member_a).update(status="ended")
    assert client_a.get(reverse("orders:my_orders")).status_code == HTTPStatus.FORBIDDEN
    assert client_a.get(reverse("orders:campaign_detail", kwargs={"campaign_id": campaign.pk})).status_code == HTTPStatus.FORBIDDEN


def test_http_checkout_preview_csrf_confirm_cancel_and_unique_ids(local_cms):
    manager, client, admin_request = admin_ctx("orders-http-admin")
    user, member, member_client = make_member("orders-http-member")
    _, _, _, product = make_catalog(manager, client, suffix="-http")
    campaign = make_campaign(
        manager, client, title="HTTP Bestellung", product=product, price_mode="variable",
        tiers=((1, 1250), (5, 1000), (20, 800)), max_quantity=20,
    )
    row = CampaignProduct.objects.get(campaign=campaign)
    order, order_url = _assert_preview_csrf_and_create(
        member_client, user, campaign, row,
    )
    _assert_order_detail_edit_and_cancel(member_client, user, campaign, row, order)
    # Close/finalize via admin HTTP: the open binding order is automatically confirmed.
    admin_ctx_detail = reverse("orders_admin:campaign_detail", kwargs={"campaign_id": campaign.pk})
    admin_page = client.get(admin_ctx_detail)
    assert admin_page.status_code == HTTPStatus.OK
    admin_html = admin_page.content.decode()
    assert len(ids(admin_html)) == len(set(ids(admin_html)))
    assert "Reservierung" not in admin_html
    campaign.refresh_from_db()
    closed = client.post(admin_ctx_detail, {
        "action": "close", "expected": campaign.revision, "confirm": "on",
    })
    assert closed.status_code == HTTPStatus.FOUND
    campaign.refresh_from_db()
    assert campaign.status == "closed"
    closed_page = client.get(admin_ctx_detail)
    closed_html = closed_page.content.decode()
    assert "automatisch bestätigt" in closed_html and "Reservierung" not in closed_html
    finalization_preview = closed_page.context["finalization_preview"]
    assert finalization_preview and finalization_preview["orders"]
    finalized = client.post(admin_ctx_detail, {
        "action": "finalize", "expected": campaign.revision, "confirm": "on",
        "preview_token": finalization_preview["preview_token"],
    })
    assert finalized.status_code == HTTPStatus.FOUND
    campaign.refresh_from_db()
    assert campaign.prices_finalized_at is not None
    order.refresh_from_db()
    assert order.status == "confirmed" and order.total_cents == EDITED_QUANTITY * 1000
    assert order.payment_receivable.amount_cents == CONFIRMED_TOTAL_CENTS
    detail_page = member_client.get(order_url)
    assert detail_page.status_code == HTTPStatus.OK
    assert b'name="action" value="confirm"' not in detail_page.content
    assert "80,00 €".encode() in detail_page.content
    # Legacy confirmation POST is fail-closed and never creates a second receivable.
    legacy_confirm = member_client.post(order_url, {
        "action": "confirm", "expected": order.revision, "confirm": "on",
    })
    assert legacy_confirm.status_code == HTTPStatus.BAD_REQUEST
    assert order.payment_receivable.reference == order.order_number
    assert order.payment_receivable.__class__.objects.filter(
        source="orders:order", reference=order.order_number,
    ).count() == 1
    # Cancel is no longer offered to members for binding orders after the ordering phase.
    assert b'name="action" value="cancel"' not in member_client.get(order_url).content
    # Audit history is paginated and rendered in German.
    history = audit_history.paginated_entries(
        request_for(user, member_client, method="get"), selectors.order_audit(order), member_view=True,
    )[1]
    assert any(entry["title"] == "Bestellung bestätigt" for entry in history)

def order_count():
    return Order.objects.count()


def _aggregation_context():
    manager, client, admin_request = admin_ctx("orders-agg-admin")
    user_a, member_a, client_a = make_member("orders-agg-a")
    user_b, member_b, client_b = make_member("orders-agg-b")
    return {
        "manager": manager, "client": client, "admin_request": admin_request,
        "user_a": user_a, "member_a": member_a, "client_a": client_a,
        "user_b": user_b, "member_b": member_b, "client_b": client_b,
    }


def _seed_variable_aggregation(ctx):
    manager = ctx["manager"]
    client = ctx["client"]
    admin_request = ctx["admin_request"]
    user_a, member_a, client_a = ctx["user_a"], ctx["member_a"], ctx["client_a"]
    user_b, member_b, client_b = ctx["user_b"], ctx["member_b"], ctx["client_b"]
    # Variable campaign: reserved, confirmed paid, cancelled.
    _, _, _, product_var = make_catalog(manager, client, suffix="-agg-var")
    product_var = services.update_catalog(request_for(manager, client), "product", product_var.pk, 0, {
        "name": "=SUM(A1)", "description": product_var.description, "category": product_var.category,
        "unit": product_var.unit, "supplier": product_var.supplier, "is_active": True,
    })
    variable = make_campaign(
        manager, client, title="Agg Var", product=product_var, price_mode="variable",
        tiers=((1, 500),), max_quantity=20,
    )
    row_var = CampaignProduct.objects.get(campaign=variable)
    services.create_own_order(
        request_for(user_a, client_a), variable.pk, {str(row_var.pk): 2}, submission_id=uuid4(),
        preview_token=order_preview_token(variable, member_a, {str(row_var.pk): 2}),
    )
    to_confirm = services.create_own_order(
        request_for(user_b, client_b), variable.pk, {str(row_var.pk): 5}, submission_id=uuid4(),
        preview_token=order_preview_token(variable, member_b, {str(row_var.pk): 5}),
    )
    user_c, member_c, client_c = make_member("orders-agg-c")
    to_cancel = services.create_own_order(
        request_for(user_c, client_c), variable.pk, {str(row_var.pk): 3}, submission_id=uuid4(),
        preview_token=order_preview_token(variable, member_c, {str(row_var.pk): 3}),
    )
    services.cancel_own_order(request_for(user_c, client_c), to_cancel.pk, 0, reason="Storno")
    variable.refresh_from_db()
    services.close_campaign(admin_request, variable.pk, variable.revision)
    variable.refresh_from_db()
    services.finalize_campaign_prices(
        admin_request, variable.pk, variable.revision,
        preview_token=finalization_preview_token(admin_request, variable),
    )
    variable.refresh_from_db()
    to_confirm.refresh_from_db()
    assert to_confirm.status == "confirmed"
    confirmed_paid = to_confirm
    pay = ledger.record_manual_payment(
        member=member_b, source="synthetic", reference="agg-pay", amount_cents=2500,
        method="bank", reason="Test", actor=manager,
    )
    ledger.allocate(
        payment=pay, receivable=confirmed_paid.payment_receivable, source="synthetic",
        reference="agg-allocation", amount_cents=2500, reason="Test", actor=manager,
    )
    return variable, product_var


def _seed_fixed_aggregation(ctx):
    manager = ctx["manager"]
    client = ctx["client"]
    admin_request = ctx["admin_request"]
    user_a, _member_a, client_a = ctx["user_a"], ctx["member_a"], ctx["client_a"]
    user_b, member_b, client_b = ctx["user_b"], ctx["member_b"], ctx["client_b"]
    # Fixed campaign: unpaid confirmed, paid confirmed, fulfilled paid, confirmed-cancelled.
    campaign_fixed = make_campaign(
        manager, client, title="Agg Fix", fixed_price_cents=700, max_quantity=50,
        suffix="-agg-fix",
    )
    row_fixed = CampaignProduct.objects.get(campaign=campaign_fixed)
    services.create_own_order(
        request_for(user_a, client_a), campaign_fixed.pk, {str(row_fixed.pk): 4}, submission_id=uuid4(),
    )
    paid = services.create_own_order(
        request_for(user_b, client_b), campaign_fixed.pk, {str(row_fixed.pk): 2}, submission_id=uuid4(),
    )
    payment2 = ledger.record_manual_payment(
        member=member_b, source="synthetic", reference="agg-pay2", amount_cents=1400,
        method="cash", reason="Test", actor=manager,
    )
    ledger.allocate(
        payment=payment2, receivable=paid.payment_receivable, source="synthetic",
        reference="agg-alloc2", amount_cents=1400, reason="Test", actor=manager,
    )
    user_c, member_c, client_c = make_member("orders-agg-fix-c")
    fulfilled = services.create_own_order(
        request_for(user_c, client_c), campaign_fixed.pk, {str(row_fixed.pk): 1}, submission_id=uuid4(),
    )
    services.mark_pickup_ready(admin_request, fulfilled.pk, 0)
    fulfilled.refresh_from_db()
    services.mark_collected(admin_request, fulfilled.pk, fulfilled.revision, note="Abgeholt")
    payment3 = ledger.record_manual_payment(
        member=member_c, source="synthetic", reference="agg-pay3", amount_cents=700,
        method="bank", reason="Test", actor=manager,
    )
    ledger.allocate(
        payment=payment3, receivable=fulfilled.payment_receivable, source="synthetic",
        reference="agg-alloc3", amount_cents=700, reason="Test", actor=manager,
    )
    user_d, _member_d, client_d = make_member("orders-agg-fix-d")
    cancelled_confirmed = services.create_own_order(
        request_for(user_d, client_d), campaign_fixed.pk, {str(row_fixed.pk): 6}, submission_id=uuid4(),
    )
    services.cancel_offline_order(admin_request, cancelled_confirmed.pk, 0, "Storno bestätigt")
    return campaign_fixed


def _assert_aggregation_csv_export(client, manager, variable, product_var):
    # Formula protection, CSV layout, audit and access controls.
    assert product_var.name == "=SUM(A1)"
    response = client.post(reverse("orders_admin:aggregation_export"), {"campaign": str(variable.pk)})
    assert response.status_code == HTTPStatus.OK
    assert response["Content-Type"] == "text/csv; charset=utf-8"
    assert response["Content-Disposition"] == 'attachment; filename="sammelbestellungen-mengen.csv"'
    assert response["X-Content-Type-Options"] == "nosniff"
    assert "private" in response["Cache-Control"] and "no-store" in response["Cache-Control"]
    assert response.content.startswith(b"\xef\xbb\xbf")
    rows_csv = csv_rows(response)
    assert len(rows_csv) == 1
    assert rows_csv[0]["Produkt"] == "'=SUM(A1)"
    assert rows_csv[0]["Verbindlich bestellt (Preis ausstehend)"] == "0"
    assert rows_csv[0]["Unverbindlicher Altbestand (Preis ausstehend)"] == "0"
    run = OrderExportRun.objects.order_by("-pk").first()
    assert run.kind == "aggregation" and run.row_count == 1 and run.campaign_id == variable.pk
    assert run.actor_id == manager.pk and run.filtered is True
    assert "Produkt" in run.columns and "Agg Var" not in str(run.columns)
    return OrderExportRun.objects.count()


def _assert_aggregation_access_and_limits(client, manager, runs_before):
    url = reverse("orders_admin:aggregation")
    # Authorization boundaries: anonymous, non-finance and GET/CSRF rejected.
    assert Client().get(url).status_code == HTTPStatus.FORBIDDEN
    assert Client().post(reverse("orders_admin:aggregation_export")).status_code == HTTPStatus.FORBIDDEN
    reader, reader_client = account("orders-agg-reader", MEMBERS_READ)
    assert reader_client.get(url).status_code == HTTPStatus.FORBIDDEN
    assert reader_client.post(reverse("orders_admin:aggregation_export")).status_code == HTTPStatus.FORBIDDEN
    assert client.get(reverse("orders_admin:aggregation_export")).status_code == HTTPStatus.METHOD_NOT_ALLOWED
    strict = Client(enforce_csrf_checks=True)
    strict.force_login(manager)
    assert strict.post(reverse("orders_admin:aggregation_export"), {}).status_code == HTTPStatus.FORBIDDEN
    assert OrderExportRun.objects.count() == runs_before
    # Explicit limits instead of silent truncation.
    original_max = selectors.MAX_AGGREGATION_ROWS
    try:
        selectors.MAX_AGGREGATION_ROWS = 1
        limited = client.post(reverse("orders_admin:aggregation_export"), {})
        assert limited.status_code == HTTPStatus.BAD_REQUEST and b"Aggregationszeilen" in limited.content
        assert client.get(url).status_code == HTTPStatus.BAD_REQUEST
        assert OrderExportRun.objects.count() == runs_before
    finally:
        selectors.MAX_AGGREGATION_ROWS = original_max
    original_bytes = export.MAX_BYTES
    try:
        export.MAX_BYTES = 10
        too_large = client.post(reverse("orders_admin:aggregation_export"), {})
        assert too_large.status_code == HTTPStatus.BAD_REQUEST and b"256 KiB" in too_large.content
        assert OrderExportRun.objects.count() == runs_before
    finally:
        export.MAX_BYTES = original_bytes


def test_aggregation_buckets_csv_formula_limits_scope_and_audit(local_cms):
    ctx = _aggregation_context()
    manager, client, admin_request = ctx["manager"], ctx["client"], ctx["admin_request"]
    variable, product_var = _seed_variable_aggregation(ctx)
    campaign_fixed = _seed_fixed_aggregation(ctx)

    projection = selectors.aggregation_rows(admin_request)
    rows = {row["campaign"].pk: row for row in projection["rows"]}
    var_row = rows[variable.pk]
    assert (var_row["reserved"], var_row["confirmed"], var_row["paid"], var_row["unpaid"],
            var_row["cancelled"]) == (0, 7, 5, 2, 3)
    fix_row = rows[campaign_fixed.pk]
    # confirmed = 4 unpaid + 2 paid + 1 fulfilled paid = 7; paid=3, unpaid=4; cancelled=6.
    assert (fix_row["reserved"], fix_row["confirmed"], fix_row["paid"], fix_row["unpaid"],
            fix_row["cancelled"]) == (0, 7, 3, 4, 6)
    assert fix_row["supplier"].name and fix_row["unit"].name and fix_row["product"].name

    url = reverse("orders_admin:aggregation")
    page = client.get(url)
    assert page.status_code == HTTPStatus.OK
    assert b"Verbindlich bestellt (Preis ausstehend)" in page.content and b"Preisfeststellung" in page.content
    assert b"Agg Fix" in page.content
    # Scope: scoped manager sees only its campaign.
    scoped, scoped_client = account("orders-agg-scoped", ORDERS_MANAGE, scope=("orders", str(variable.pk)))
    scoped_page = scoped_client.get(url)
    assert b"Agg Var" in scoped_page.content and b"Agg Fix" not in scoped_page.content
    scoped_export = scoped_client.post(reverse("orders_admin:aggregation_export"), {})
    assert scoped_export.status_code == HTTPStatus.OK
    scoped_rows = csv_rows(scoped_export)
    assert {row["Kampagne"] for row in scoped_rows} == {"Agg Var"}
    foreign_filter = scoped_client.post(reverse("orders_admin:aggregation_export"), {
        "campaign": str(campaign_fixed.pk),
    })
    assert foreign_filter.status_code == HTTPStatus.OK and csv_rows(foreign_filter) == []
    # Invalid filter -> explicit 400, no silent partial data.
    assert client.get(url, {"campaign": "not-a-uuid"}).status_code == HTTPStatus.BAD_REQUEST
    assert client.post(reverse("orders_admin:aggregation_export"), {"campaign": "not-a-uuid"}).status_code == HTTPStatus.BAD_REQUEST

    runs_before = _assert_aggregation_csv_export(client, manager, variable, product_var)
    _assert_aggregation_access_and_limits(client, manager, runs_before)

def test_tasks_navigation_dashboard_fresh_scope_and_bound_queries(local_cms):
    manager, client, admin_request = admin_ctx("orders-task-admin")
    user, member, member_client = make_member("orders-task-member")
    _, _, _, product = make_catalog(manager, client, suffix="-task")
    campaign = make_campaign(
        manager, client, title="Task Kampagne", product=product, price_mode="variable",
        tiers=((1, 900),), max_quantity=10,
    )
    row = CampaignProduct.objects.get(campaign=campaign)
    order = services.create_own_order(
        request_for(user, member_client), campaign.pk, {str(row.pk): 2}, submission_id=uuid4(),
        preview_token=order_preview_token(campaign, member, {str(row.pk): 2}),
    )
    home = reverse("accounts:home")
    page = member_client.get(home)
    assert page.status_code == HTTPStatus.OK
    assert "Sammelbestellungen" in page.content.decode()
    assert reverse("orders:index").encode() in page.content
    # No member confirmation task exists before or after automatic price finalization (B05).
    assert "orders-member" not in {key for key, _, _ in portal.pending_tasks(page.wsgi_request)}
    assert all(item.task_count == 0 for section in page.context["dashboard_sections"]
               for item in section.items if "Bestellreservierungen" in item.title)
    campaign.refresh_from_db()
    services.close_campaign(admin_request, campaign.pk, campaign.revision)
    campaign.refresh_from_db()
    services.finalize_campaign_prices(
        admin_request, campaign.pk, campaign.revision,
        preview_token=finalization_preview_token(admin_request, campaign),
    )
    order.refresh_from_db()
    assert order.status == "confirmed"
    page = member_client.get(home)
    assert "Bestellreservierungen bestätigen" not in page.content.decode()
    assert "orders-member" not in {key for key, _, _ in portal.pending_tasks(page.wsgi_request)}
    assert member_client.get(reverse("orders:my_orders") + "?status=reserved").context["page"].paginator.count == 0
    assert member_client.get(reverse("orders:my_orders") + "?status=confirmed").context["page"].paginator.count == 1
    # A foreign member never sees this order or any task.
    other_user, _other_member, other_client = make_member("orders-task-other")
    other_page = other_client.get(home)
    assert b"orders:my_orders" not in other_page.content
    assert "Bestellreservierungen bestätigen" not in other_page.content.decode()
    # Admin action task for an expired open campaign; scoped visibility and clearing.
    expired = Campaign.objects.create(
        title="Überfälliger Schluss", visibility="members", status="open", price_mode="fixed",
        order_opens_at=timezone.now() - timedelta(days=2),
        order_closes_at=timezone.now() - timedelta(hours=1),
        payment_due_mode="days_after_confirmation", payment_due_days=7,
        created_by=manager, revision=1,
    )
    admin_page = client.get(home)
    assert "Bestellkampagnen mit Handlungsbedarf" in admin_page.content.decode()
    assert (reverse("orders_admin:campaign_list") + "?action=1").encode() in admin_page.content
    assert admin_page.context["dashboard_sections"][0].title == "Offene Aufgaben"
    filtered = client.get(reverse("orders_admin:campaign_list") + "?action=1")
    assert [row.pk for row in filtered.context["page"]] == [expired.pk]
    scoped, scoped_client = account("orders-task-scoped", ORDERS_MANAGE, scope=("orders", str(campaign.pk)))
    scoped_page = scoped_client.get(home)
    scoped_links = [item.url for section in scoped_page.context["dashboard_sections"]
                    if section.title == "Offene Aufgaben" for item in section.items]
    assert not any("action=1" in url for url in scoped_links)
    assert "Bestellkampagnen mit Handlungsbedarf" not in scoped_page.content.decode()
    services.close_campaign(admin_request, expired.pk, 1)
    after = client.get(home)
    assert "Bestellkampagnen mit Handlungsbedarf" not in after.content.decode()
    # Dashboard query counts stay bounded.
    with CaptureQueriesContext(connection) as captured:
        assert client.get(home).status_code == HTTPStatus.OK
    assert len(captured) <= DASHBOARD_QUERY_BUDGET



def test_orders_route_query_growth_and_pagination(local_cms):
    # Query growth: list/detail/aggregation routes stay constant as data grows.
    manager2, client2, admin_request2 = admin_ctx("orders-growth-admin")
    growth_user, growth_member, growth_client = make_member("orders-growth-member")
    _, _, _, product2 = make_catalog(manager2, client2, suffix="-growth")
    growth_campaign = make_campaign(manager2, client2, title="Growth", product=product2,
                                    price_mode="variable", tiers=((1, 500),), max_quantity=10)
    growth_row = CampaignProduct.objects.get(campaign=growth_campaign)
    pending = services.create_own_order(
        request_for(growth_user, growth_client), growth_campaign.pk, {str(growth_row.pk): 1},
        submission_id=uuid4(),
        preview_token=order_preview_token(growth_campaign, growth_member, {str(growth_row.pk): 1}),
    )
    growth_campaign.refresh_from_db()
    services.close_campaign(admin_request2, growth_campaign.pk, growth_campaign.revision)
    growth_campaign.refresh_from_db()
    services.finalize_campaign_prices(
        admin_request2, growth_campaign.pk, growth_campaign.revision,
        preview_token=finalization_preview_token(admin_request2, growth_campaign),
    )
    home = reverse("accounts:home")
    routes = [
        (growth_client, reverse("orders:index"), 70),
        (growth_client, reverse("orders:campaign_detail", kwargs={"campaign_id": growth_campaign.pk}), 85),
        (growth_client, reverse("orders:my_orders"), 70),
        (growth_client, reverse("orders:order_detail", kwargs={"order_id": pending.pk}), 85),
        (growth_client, home, 100),
        (client2, reverse("orders_admin:campaign_list"), 84),
        (client2, reverse("orders_admin:order_list"), 100),
        (client2, reverse("orders_admin:order_detail", kwargs={"order_id": pending.pk}), 110),
        (client2, reverse("orders_admin:aggregation"), 100),
        (client2, reverse("orders_admin:index"), 105),
        (client2, home, 120),
    ]

    def counts():
        result = []
        for browser, url, _budget in routes:
            with CaptureQueriesContext(connection) as captured:
                response = browser.get(url)
                assert response.status_code == HTTPStatus.OK, url
            result.append(len(captured))
        return result

    extra_campaign = make_campaign(
        manager2, client2, title="Growth Extra", price_mode="fixed", fixed_price_cents=500,
        max_quantity=10, suffix="-growthextra",
    )
    extra_row = CampaignProduct.objects.get(campaign=extra_campaign)
    services.create_own_order(
        request_for(growth_user, growth_client), extra_campaign.pk,
        {str(extra_row.pk): 1}, submission_id=uuid4(),
    )
    small = counts()
    extra2_campaign = make_campaign(
        manager2, client2, title="Growth Extra 2", price_mode="fixed", fixed_price_cents=500,
        max_quantity=10, suffix="-growthextra2",
    )
    extra2_row = CampaignProduct.objects.get(campaign=extra2_campaign)
    for _index in range(PAGINATION_PAGE_SIZE):
        services.create_offline_order(
            admin_request2, extra2_campaign.pk, growth_member.pk,
            {str(extra2_row.pk): 1}, submission_id=uuid4(), reason="Wachstumstest",
        )
    large = counts()
    assert large == small, (small, large)
    assert all(count <= budget for count, (_b, _u, budget) in zip(large, routes, strict=True)), (large, [budget for _b, _u, budget in routes])
    # Pagination is bounded at 25 orders per page.
    total_orders = Order.objects.count()
    assert total_orders > PAGINATION_PAGE_SIZE
    order_page = client2.get(reverse("orders_admin:order_list"))
    assert order_page.context["page"].paginator.count == total_orders
    assert len(order_page.context["page"]) == PAGINATION_PAGE_SIZE
    second_page = client2.get(reverse("orders_admin:order_list") + "?page=2")
    assert len(second_page.context["page"]) == total_orders - PAGINATION_PAGE_SIZE
    assert pending.pk


def _create_catalog_via_http(client):
    # Catalog via HTTP.
    catalog_url = reverse("orders_admin:catalog_list", kwargs={"kind": "category"})
    assert client.get(catalog_url).status_code == HTTPStatus.OK
    created = client.post(reverse("orders_admin:catalog_create", kwargs={"kind": "category"}), {
        "name": "HTTP Kategorie", "description": "Synthetisch", "is_active": "on",
    })
    assert created.status_code == HTTPStatus.FOUND
    assert client.get(catalog_url).content.count(b"HTTP Kategorie") >= 1
    category_id = client.get(catalog_url).context["page"][0].pk
    edit_url = reverse("orders_admin:catalog_edit", kwargs={"kind": "category", "entity_id": category_id})
    assert client.get(edit_url).status_code == HTTPStatus.OK
    updated = client.post(edit_url, {
        "name": "HTTP Kategorie neu", "description": "Neu", "is_active": "on", "expected": 0,
    })
    assert updated.status_code == HTTPStatus.FOUND
    stale = client.post(edit_url, {
        "name": "Alt", "description": "", "is_active": "on", "expected": 0,
    })
    assert stale.status_code == HTTPStatus.BAD_REQUEST
    for kind, data in (
        ("unit", {"name": "HTTP Einheit", "abbreviation": "HE", "is_active": "on"}),
        ("supplier", {"name": "HTTP Lieferant", "note": "Hinweis", "is_active": "on"}),
    ):
        assert client.post(reverse("orders_admin:catalog_create", kwargs={"kind": kind}), data).status_code == HTTPStatus.FOUND
    unit = client.get(reverse("orders_admin:catalog_list", kwargs={"kind": "unit"})).context["page"][0]
    supplier = client.get(reverse("orders_admin:catalog_list", kwargs={"kind": "supplier"})).context["page"][0]
    product_post = {
        "name": "HTTP Produkt", "description": "Produkt", "category": str(category_id),
        "unit": str(unit.pk), "supplier": str(supplier.pk), "is_active": "on",
    }
    product_response = client.post(reverse("orders_admin:catalog_create", kwargs={"kind": "product"}), product_post)
    assert product_response.status_code == HTTPStatus.FOUND, product_response.context["form"].errors
    return client.get(reverse("orders_admin:catalog_list", kwargs={"kind": "product"})).context["page"][0]


def _create_campaign_via_http(client, product):
    # Campaign via HTTP, including validity errors and product/staffel form.
    campaign_url = reverse("orders_admin:campaign_create")
    today = timezone.localdate()
    campaign_data = {
        "title": "HTTP Kampagne", "description": "Synthetisch", "visibility": "members",
        "price_mode": "variable",
        "opens_date": (today - timedelta(days=1)).isoformat(), "opens_time": "00:00",
        "opens_occurrence": "", "closes_date": (today + timedelta(days=5)).isoformat(),
        "closes_time": "23:59", "closes_occurrence": "",
        "payment_due_mode": "days_after_confirmation", "payment_due_on": "", "payment_due_days": "10",
    }
    created_campaign = client.post(campaign_url, campaign_data)
    assert created_campaign.status_code == HTTPStatus.FOUND
    campaign_id = created_campaign.url.rstrip("/").split("/")[-1]
    detail_url = reverse("orders_admin:campaign_detail", kwargs={"campaign_id": campaign_id})
    detail = client.get(detail_url)
    assert detail.status_code == HTTPStatus.OK and b"HTTP Kampagne" in detail.content
    campaign = Campaign.objects.get(pk=campaign_id)
    product_url = reverse("orders_admin:campaign_product_create", kwargs={"campaign_id": campaign.pk})
    bad_product = client.post(product_url, {
        "product": str(product.pk), "fixed_price": "12,50", "min_quantity": "1",
        "max_quantity": "", "position": "0", "tiers": "1; 12,50", "expected": campaign.revision,
    })
    assert bad_product.status_code == HTTPStatus.BAD_REQUEST
    added = client.post(product_url, {
        "product": str(product.pk), "fixed_price": "", "min_quantity": "1",
        "max_quantity": "20", "position": "0", "tiers": "1; 12,50\n5; 10,00", "expected": campaign.revision,
    })
    assert added.status_code == HTTPStatus.FOUND
    campaign.refresh_from_db()
    row = CampaignProduct.objects.get(campaign=campaign)
    assert row.final_unit_price_cents is None and row.tiers.count() == EXPECTED_TIER_COUNT
    row_url = reverse("orders_admin:campaign_product_edit", kwargs={"campaign_id": campaign.pk, "row_id": row.pk})
    assert client.get(row_url).status_code == HTTPStatus.OK
    edited = client.post(row_url, {
        "product": str(product.pk), "fixed_price": "", "min_quantity": "1",
        "max_quantity": str(EDITED_MAX_QUANTITY), "position": "1",
        "tiers": "1; 11,50\n5; 9,50", "expected": campaign.revision,
    })
    assert edited.status_code == HTTPStatus.FOUND
    campaign.refresh_from_db()
    assert CampaignProduct.objects.get(pk=row.pk).max_quantity == EDITED_MAX_QUANTITY
    campaign.refresh_from_db()
    assert client.post(detail_url, {
        "action": "publish", "expected": campaign.revision, "confirm": "on",
    }).status_code == HTTPStatus.FOUND
    campaign.refresh_from_db()
    assert campaign.status == "open"
    assert client.post(detail_url, {
        "action": "publish", "expected": campaign.revision, "confirm": "on",
    }).status_code == HTTPStatus.BAD_REQUEST
    return campaign, row, detail_url


def _create_offline_order_via_http(client, campaign, row, member):
    # Offline capture flow (campaign -> member -> cart) with preview.
    offline_url = reverse("orders_admin:order_create")
    assert client.get(offline_url).status_code == HTTPStatus.OK
    member_step = client.get(offline_url, {"campaign": campaign.pk})
    assert member_step.status_code == HTTPStatus.OK and member.display_name.encode() in member_step.content
    member_step_q = client.get(offline_url, {"campaign": campaign.pk, "q": member.member_number})
    assert member_step_q.status_code == HTTPStatus.OK
    cart_url = f"{offline_url}?campaign={campaign.pk}&member={member.pk}"
    cart_page = client.get(cart_url)
    assert cart_page.status_code == HTTPStatus.OK and f'name="qty_{row.pk.hex}"'.encode() in cart_page.content
    submission = uuid4()
    preview = client.post(cart_url, {
        "action": "preview", "submission_id": str(submission), f"qty_{row.pk.hex}": "6",
    }, HTTP_X_ORDER_PREVIEW="1")
    assert preview.status_code == HTTPStatus.OK and preview.json()["variable_pending"] is True
    preview_token = preview.json()["preview_token"]
    assert preview_token
    created_order = client.post(cart_url, {
        "action": "order", "submission_id": str(submission), f"qty_{row.pk.hex}": "6",
        "reason": "Papier", "preview_token": preview_token,
    })
    assert created_order.status_code == HTTPStatus.FOUND
    order = Order.objects.get()
    order_url = reverse("orders_admin:order_detail", kwargs={"order_id": order.pk})
    order_page = client.get(order_url)
    assert order_page.status_code == HTTPStatus.OK and order.member.display_name.encode() in order_page.content
    assert len(ids(order_page.content.decode())) == len(set(ids(order_page.content.decode())))
    return order


def _admin_edit_finalize_and_confirm(client, campaign, row, order, detail_url, admin_request):
    # Admin correction of the open binding order before price finalization via HTTP.
    admin_edit_url = reverse("orders_admin:order_edit", kwargs={"order_id": order.pk})
    assert client.get(admin_edit_url).status_code == HTTPStatus.OK
    admin_quantities = {str(row.pk): str(ADMIN_CORRECTED_QUANTITY)}
    admin_token = amendment_preview_token(
        admin_request, order, admin_quantities, admin=True,
    )
    admin_edit = client.post(admin_edit_url, {
        "expected": 0, f"qty_{row.pk.hex}": str(ADMIN_CORRECTED_QUANTITY),
        "reason": "Telefonische Korrektur", "preview_token": admin_token,
    })
    assert admin_edit.status_code == HTTPStatus.FOUND
    order.refresh_from_db()
    campaign.refresh_from_db()
    assert order.revision == 1 and order.items.get().quantity == ADMIN_CORRECTED_QUANTITY
    finalize_page = client.get(detail_url)
    finalize_preview = finalize_page.context["finalization_preview"]
    assert finalize_preview["orders"][0]["total_label"]
    assert client.post(detail_url, {
        "action": "finalize", "expected": campaign.revision, "confirm": "on",
        "preview_token": finalize_preview["preview_token"],
    }).status_code == HTTPStatus.FOUND
    campaign.refresh_from_db()
    assert campaign.prices_finalized_at is not None
    order.refresh_from_db()
    row.refresh_from_db()
    assert order.status == "confirmed"
    assert order.total_cents == ADMIN_CORRECTED_QUANTITY * row.final_unit_price_cents
    # Legacy admin confirmation form/action is removed and fail-closed after automatic confirmation.
    order_url = reverse("orders_admin:order_detail", kwargs={"order_id": order.pk})
    detail_page = client.get(order_url)
    assert detail_page.status_code == HTTPStatus.OK and b'name="action" value="confirm"' not in detail_page.content
    rejected = client.post(order_url, {
        "action": "confirm", "expected": order.revision, "confirm": "on", "reason": "Offline bestätigt",
    })
    assert rejected.status_code == HTTPStatus.BAD_REQUEST
    order.refresh_from_db()
    assert order.payment_receivable.reference == order.order_number


def _assert_second_order_cancel_and_fulfill(client, order, second_order):
    # Second binding order was automatically confirmed at finalization.
    second_url = reverse("orders_admin:order_detail", kwargs={"order_id": second_order.pk})
    second_order.refresh_from_db()
    assert second_order.status == "confirmed"
    assert client.post(second_url, {
        "action": "confirm", "expected": second_order.revision, "confirm": "on", "reason": "Offline bestätigt",
    }).status_code == HTTPStatus.BAD_REQUEST
    assert b'name="action" value="cancel"' in client.get(second_url).content
    assert client.post(second_url, {
        "action": "cancel", "expected": second_order.revision, "reason": "", "confirm": "on",
    }).status_code == HTTPStatus.BAD_REQUEST
    assert client.post(second_url, {
        "action": "cancel", "expected": second_order.revision, "reason": "Kunde storniert", "confirm": "on",
    }).status_code == HTTPStatus.FOUND
    second_order.refresh_from_db()
    assert second_order.status == "cancelled"
    assert second_order.payment_receivable.adjustments.filter(source="orders:cancel").count() == 1
    assert "Bestellung storniert".encode() in client.get(second_url).content
    # Ready then collected, with audit trail displayed.
    order.refresh_from_db()
    order_url = reverse("orders_admin:order_detail", kwargs={"order_id": order.pk})
    ready = client.post(order_url, {"action": "ready", "expected": order.revision, "confirm": "on"})
    assert ready.status_code == HTTPStatus.FOUND
    order.refresh_from_db()
    collected = client.post(order_url, {
        "action": "collected", "expected": order.revision, "confirm": "on", "note": "Synthetische Abholung",
    })
    assert collected.status_code == HTTPStatus.FOUND
    order.refresh_from_db()
    assert order.status == "fulfilled" and order.pickup_status == "collected"
    final_page = client.get(order_url)
    assert "Abholung dokumentiert".encode() in final_page.content
    # Action forms validate and reject stale revisions without side effects.
    assert client.post(order_url, {"action": "collected", "expected": 0, "confirm": "on"}).status_code == HTTPStatus.BAD_REQUEST


def test_admin_http_campaign_catalog_offline_and_order_actions(local_cms):
    manager, client, admin_request = admin_ctx("orders-admin-http")
    user, member, member_client = make_member("orders-admin-http-member")
    product = _create_catalog_via_http(client)
    campaign, row, detail_url = _create_campaign_via_http(client, product)
    order = _create_offline_order_via_http(client, campaign, row, member)
    second_user, _second_member, second_client = make_member("orders-admin-http-second")
    campaign.refresh_from_db()
    second_order = services.create_own_order(
        request_for(second_user, second_client), campaign.pk, {str(row.pk): 2}, submission_id=uuid4(),
        preview_token=order_preview_token(campaign, _second_member, {str(row.pk): 2}),
    )
    campaign.refresh_from_db()
    assert client.post(detail_url, {
        "action": "close", "expected": campaign.revision, "confirm": "on",
    }).status_code == HTTPStatus.FOUND
    campaign.refresh_from_db()
    _admin_edit_finalize_and_confirm(client, campaign, row, order, detail_url, admin_request)
    _assert_second_order_cancel_and_fulfill(client, order, second_order)
    # Campaign fulfillment/completion via HTTP.
    campaign.refresh_from_db()
    assert client.post(detail_url, {
        "action": "fulfilling", "expected": campaign.revision, "confirm": "on",
    }).status_code == HTTPStatus.FOUND
    campaign.refresh_from_db()
    assert client.post(detail_url, {
        "action": "complete", "expected": campaign.revision, "confirm": "on",
    }).status_code == HTTPStatus.FOUND
    campaign.refresh_from_db()
    assert campaign.status == "completed"
    # Cancel campaign via HTTP requires confirmation/reason and works only before price finalization.
    cancellation_campaign = make_campaign(manager, client, title="Storno HTTP", publish=False)
    cancel_url = reverse("orders_admin:campaign_detail", kwargs={"campaign_id": cancellation_campaign.pk})
    assert client.post(cancel_url, {
        "action": "cancel", "expected": cancellation_campaign.revision, "reason": "", "confirm": "on",
    }).status_code == HTTPStatus.BAD_REQUEST
    cancelled = client.post(cancel_url, {
        "action": "cancel", "expected": cancellation_campaign.revision, "reason": "Synthetisch beendet",
        "confirm": "on",
    })
    assert cancelled.status_code == HTTPStatus.FOUND
    cancellation_campaign.refresh_from_db()
    assert cancellation_campaign.status == "cancelled"
    assert b"Synthetisch beendet" in client.get(cancel_url).content
