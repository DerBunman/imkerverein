"""PostgreSQL integration tests for supplier ordering, aggregation, export and audit (#64)."""
import csv
import io
import re
from http import HTTPStatus
from types import SimpleNamespace
from uuid import uuid4

import pytest
from django.core.exceptions import ValidationError
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from accounts.models import DirectPermissionGrant
from accounts.permissions import PermissionCode
from fulfillment import aggregation, export, selectors, services
from fulfillment.models import (
    FulfillmentAudit,
    FulfillmentExportRun,
    SupplierOrder,
    SupplierOrderCorrection,
    SupplierOrderLine,
)
from orders import selectors as order_selectors
from orders import services as order_services
from orders.models import CampaignProduct

from .fulfillment_helpers import (
    close_campaign,
    correct_receipt,
    correct_supplier_order,
    create_supplier_order,
    fixed_order_scenario,
    make_supplier_campaign,
    new_product,
    pay_order,
    place_order,
    record_receipt,
    request_for,
    setup_manager,
    supplier_preview,
)
from .helpers import account
from .orders_helpers import (
    MEMBERS_READ,
    ORDERS_MANAGE,
    make_member,
    make_member_for_existing_user,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]

QUANTITY_NOTE = "Bestellmenge ist die bestätigte Menge inklusive offener Zahlungen"
ORDERED_PRODUCT_ONE = 5
ORDERED_PRODUCT_TWO = 2
SECOND_VERSION = 2
VERSION_COUNT_TWO = 2
CORRECTION_QUANTITY = 2
EFFECTIVE_QUANTITY_THREE = 3
EXPORT_ORDER_LINES = 1
PREVIEW_DIGEST_LENGTH = 64
ORDER_NUMBER_MAX_LENGTH = 40


def csv_rows(response):
    return list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig")), delimiter=";"))


def assert_csv_columns(row, expected):
    for column, value in expected.items():
        assert row[column] == value, (column, row[column], value)


def ids(content):
    return re.findall(r'\bid="([^"]+)"', content)


def _aggregation_scenario(local_cms):
    manager, client, request = setup_manager("supplier-orders-manager")
    _, _, supplier_one, product_one = new_product(manager, client, label="Futter")
    _, _, supplier_two, product_two = new_product(manager, client, label="Glas")
    campaign = make_supplier_campaign(
        manager, client, title="Lieferantenkampagne",
        products=[
            {"product": product_one, "price": 500, "max_quantity": 50},
            {"product": product_two, "price": 700, "max_quantity": 50},
        ],
    )
    row_one = CampaignProduct.objects.get(campaign=campaign, product=product_one)
    row_two = CampaignProduct.objects.get(campaign=campaign, product=product_two)
    user_a, member_a, client_a = make_member("supplier-order-a")
    user_b, member_b, client_b = make_member("supplier-order-b")
    user_c, member_c, client_c = make_member("supplier-order-c")
    user_d, member_d, client_d = make_member("supplier-order-d")
    order_a = place_order(user_a, client_a, campaign, {str(row_one.pk): 4})
    order_b = place_order(user_b, client_b, campaign, {str(row_two.pk): 2})
    order_c = place_order(user_c, client_c, campaign, {str(row_one.pk): 3})
    order_d = place_order(user_d, client_d, campaign, {str(row_one.pk): 1})
    order_services.cancel_offline_order(request_for(manager, client), order_c.pk, 0, "Storniert")
    pay_order(manager, order_b, member_b, reference="supplier-order-paid")
    close_campaign(manager, client, campaign)
    product_one.refresh_from_db()
    order_services.update_catalog(request, "product", product_one.pk, product_one.revision, {
        "name": "Neuer Produktname", "description": product_one.description,
        "category": product_one.category, "unit": product_one.unit,
        "supplier": product_one.supplier, "is_active": True,
    })
    supplier_one.refresh_from_db()
    order_services.update_catalog(request, "supplier", supplier_one.pk, supplier_one.revision, {
        "name": "Neuer Lieferantenname", "note": supplier_one.note, "is_active": True,
    })
    return {
        "manager": manager, "client": client, "request": request,
        "campaign": campaign, "row_one": row_one, "row_two": row_two,
        "supplier_one": supplier_one.name, "supplier_two": supplier_two.name,
        "product_one": product_one, "product_two": product_two,
        "order_a": order_a, "order_b": order_b, "order_c": order_c, "order_d": order_d,
        "member_a": member_a, "member_b": member_b,
    }


def _assert_preview_aggregation(manager, client, campaign, ctx):
    preview_one = supplier_preview(manager, client, campaign, ctx["supplier_one"])
    assert preview_one["campaign"].pk == campaign.pk
    assert len(preview_one["selected_lines"]) == 1
    line = preview_one["selected_lines"][0]
    assert (line["product_name"], line["ordered_quantity"], line["paid_quantity"],
            line["unpaid_quantity"]) == ("Produkt Futter", ORDERED_PRODUCT_ONE, 0, ORDERED_PRODUCT_ONE)
    preview_two = supplier_preview(manager, client, campaign, ctx["supplier_two"])
    line_two = preview_two["selected_lines"][0]
    assert (line_two["product_name"], line_two["ordered_quantity"], line_two["paid_quantity"],
            line_two["unpaid_quantity"]) == ("Produkt Glas", ORDERED_PRODUCT_TWO, ORDERED_PRODUCT_TWO, 0)
    assert preview_one["preview_digest"] != preview_two["preview_digest"]


def _assert_supplier_immutable(supplier_order, order_line):
    with pytest.raises(ValueError, match="unveränderlich"):
        SupplierOrder.objects.filter(pk=supplier_order.pk).update(version=99)
    with pytest.raises(ValueError, match="unveränderlich"):
        SupplierOrder.objects.filter(pk=supplier_order.pk).delete()
    with pytest.raises(ValueError, match="unveränderlich"):
        supplier_order.delete()
    supplier_order.version = 99
    with pytest.raises(ValueError, match="unveränderlich"):
        supplier_order.save()
    with pytest.raises(ValueError, match="unveränderlich"):
        SupplierOrderLine.objects.filter(pk=order_line.pk).update(ordered_quantity=99)
    with pytest.raises(ValueError, match="unveränderlich"):
        SupplierOrderLine.objects.filter(pk=order_line.pk).delete()
    order_line.ordered_quantity = 99
    with pytest.raises(ValueError, match="unveränderlich"):
        order_line.save()
    with pytest.raises(ValueError, match="unveränderlich"):
        SupplierOrderLine.objects.bulk_update([order_line], ["ordered_quantity"])


def test_supplier_order_aggregation_idempotent_creation_and_immutability(local_cms):
    ctx = _aggregation_scenario(local_cms)
    manager, client = ctx["manager"], ctx["client"]
    campaign = ctx["campaign"]
    _assert_preview_aggregation(manager, client, campaign, ctx)
    submission = uuid4()
    supplier_order = create_supplier_order(
        manager, client, campaign, ctx["supplier_one"], submission_id=submission,
    )
    assert supplier_order.version == 1
    assert supplier_order.supplier_name == "Lieferant Futter"
    assert supplier_order.version_reason == ""
    order_line = supplier_order.lines.get()
    assert order_line.product_name == "Produkt Futter"
    assert order_line.ordered_quantity == ORDERED_PRODUCT_ONE
    assert order_line.paid_quantity == 0 and order_line.unpaid_quantity == ORDERED_PRODUCT_ONE
    assert order_line.supplier_name == "Lieferant Futter"
    audit = FulfillmentAudit.objects.get(supplier_order=supplier_order)
    assert audit.action == "supplier_order_created"
    assert audit.details["order_number"] == supplier_order.order_number
    assert audit.details["lines"][0]["ordered_quantity"] == ORDERED_PRODUCT_ONE
    replay = create_supplier_order(
        manager, client, campaign, ctx["supplier_one"], submission_id=submission,
    )
    assert replay.pk == supplier_order.pk and SupplierOrder.objects.count() == EXPORT_ORDER_LINES
    with pytest.raises(ValidationError, match="anderen Angaben"):
        create_supplier_order(
            manager, client, campaign, ctx["supplier_two"], submission_id=submission,
        )
    with pytest.raises(ValidationError, match="unverändert"):
        create_supplier_order(manager, client, campaign, ctx["supplier_one"])
    _assert_supplier_immutable(supplier_order, order_line)


def test_supplier_order_versions_and_append_only_correction(local_cms):
    ctx = _aggregation_scenario(local_cms)
    manager, client = ctx["manager"], ctx["client"]
    campaign = ctx["campaign"]
    supplier_order = create_supplier_order(manager, client, campaign, ctx["supplier_one"])
    order_services.cancel_offline_order(
        request_for(manager, client), ctx["order_a"].pk, ctx["order_a"].revision,
        "Nachbestellung storniert",
    )
    with pytest.raises(ValidationError, match=f"Version {supplier_order.version}"):
        create_supplier_order(manager, client, campaign, ctx["supplier_one"])
    version_two = create_supplier_order(
        manager, client, campaign, ctx["supplier_one"], reason="Nach Storno angepasst",
    )
    assert version_two.version == SECOND_VERSION and version_two.pk != supplier_order.pk
    assert version_two.version_reason == "Nach Storno angepasst"
    assert version_two.lines.get().ordered_quantity == 1
    supplier_order.refresh_from_db()
    supplier_order.lines.get().refresh_from_db()
    assert supplier_order.version == 1
    assert supplier_order.lines.get().ordered_quantity == ORDERED_PRODUCT_ONE
    assert SupplierOrder.objects.filter(
        campaign=campaign, supplier_name=ctx["supplier_one"],
    ).count() == VERSION_COUNT_TWO
    with pytest.raises(ValidationError, match="unverändert"):
        create_supplier_order(
            manager, client, campaign, ctx["supplier_one"], reason="Nochmal",
        )
    correction_entry = {str(version_two.lines.get().pk): CORRECTION_QUANTITY}
    correction = services.correct_supplier_order(
        request_for(manager, client), version_two.pk, correction_entry,
        reason="Zusätzliche Bestätigung", submission_id=uuid4(),
    )
    assert correction.lines.get().quantity_delta == CORRECTION_QUANTITY
    assert FulfillmentAudit.objects.filter(
        supplier_order=version_two, action="supplier_order_correction_recorded",
    ).exists()
    replay_correction = services.correct_supplier_order(
        request_for(manager, client), version_two.pk, correction_entry,
        reason="Zusätzliche Bestätigung", submission_id=correction.submission_id,
    )
    assert replay_correction.pk == correction.pk
    with pytest.raises(ValidationError, match="negativ"):
        services.correct_supplier_order(
            request_for(manager, client), version_two.pk,
            {str(version_two.lines.get().pk): -10}, reason="Zu viel", submission_id=uuid4(),
        )
    with pytest.raises(ValueError, match="unveränderlich"):
        SupplierOrderCorrection.objects.filter(pk=correction.pk).delete()
    detail = selectors.supplier_order_detail(
        request_for(manager, client, method="get"), version_two.pk,
    )
    corrected_line = detail["lines"][0]
    assert corrected_line.ordered_quantity == 1
    assert corrected_line.correction_delta == CORRECTION_QUANTITY
    assert corrected_line.effective_ordered == EFFECTIVE_QUANTITY_THREE
    assert detail["totals"]["effective_ordered"] == EFFECTIVE_QUANTITY_THREE


def test_supplier_order_requires_closed_or_fulfilling_and_finalized_prices(local_cms):
    manager, client, request = setup_manager("supplier-eligibility-manager")
    _, _, _, product = new_product(manager, client, label="Variabel")
    campaign = make_supplier_campaign(
        manager, client, title="Variabel offen",
        products=[{"product": product, "tiers": ((1, 500),), "max_quantity": 20}],
        price_mode="variable",
    )
    row = CampaignProduct.objects.get(campaign=campaign)
    user, _, member_client = make_member("supplier-eligibility-member")
    reservation = place_order(user, member_client, campaign, {str(row.pk): ORDERED_PRODUCT_TWO})
    with pytest.raises(ValidationError, match="geschlossene"):
        supplier_preview(manager, client, campaign, "Lieferant Variabel")
    campaign = close_campaign(manager, client, campaign)
    with pytest.raises(ValidationError, match="geschlossene"):
        supplier_preview(manager, client, campaign, "Lieferant Variabel")
    preview = order_services.finalize_campaign_preview(request, campaign.pk, campaign.revision)
    order_services.finalize_campaign_prices(
        request, campaign.pk, campaign.revision, preview_token=preview["preview_token"],
    )
    campaign.refresh_from_db()
    reservation.refresh_from_db()
    assert reservation.status == "confirmed"
    with pytest.raises(ValidationError, match="bereits bestätigt"):
        order_services.confirm_own_order(
            request_for(user, member_client), reservation.pk, reservation.revision,
        )
    preview = supplier_preview(manager, client, campaign, "Lieferant Variabel")
    assert preview["selected_lines"][0]["ordered_quantity"] == ORDERED_PRODUCT_TWO
    supplier_order = create_supplier_order(manager, client, campaign, "Lieferant Variabel")
    assert supplier_order.lines.get().ordered_quantity == ORDERED_PRODUCT_TWO
    open_campaign = make_supplier_campaign(
        manager, client, title="Noch offen",
        products=[{"product": product, "price": 500, "max_quantity": 20}],
    )
    with pytest.raises(ValidationError, match="geschlossene"):
        supplier_preview(manager, client, open_campaign, "Lieferant Variabel")


def test_supplier_order_scope_mfa_member_scope_boundary_and_no_payment_access(local_cms):
    ctx = _aggregation_scenario(local_cms)
    manager, client, campaign = ctx["manager"], ctx["client"], ctx["campaign"]
    supplier_order = create_supplier_order(manager, client, campaign, ctx["supplier_one"])
    other = fixed_order_scenario(manager, client, title="Fremde Kampagne", label="Fremd")
    foreign_order = create_supplier_order(
        manager, client, other["campaign"], "Lieferant Fremd",
    )
    url_index = reverse("fulfillment_admin:index")
    url_list = reverse("fulfillment_admin:supplier_order_list")
    url_detail = reverse("fulfillment_admin:supplier_order_detail", kwargs={"supplier_order_id": supplier_order.pk})
    url_foreign = reverse("fulfillment_admin:supplier_order_detail", kwargs={"supplier_order_id": foreign_order.pk})
    url_preview = reverse("fulfillment_admin:supplier_order_create")
    url_export = reverse("fulfillment_admin:supplier_order_export", kwargs={"supplier_order_id": supplier_order.pk})
    url_print = reverse("fulfillment_admin:supplier_order_print", kwargs={"supplier_order_id": supplier_order.pk})

    assert Client().get(url_index).status_code == HTTPStatus.FORBIDDEN
    assert Client().get(url_detail).status_code == HTTPStatus.FORBIDDEN
    _, _, member_client = make_member("supplier-scope-member")
    assert member_client.get(url_index).status_code == HTTPStatus.FORBIDDEN
    assert member_client.get(url_detail).status_code == HTTPStatus.FORBIDDEN
    _, finance_client = account("supplier-scope-finance", PermissionCode.PAYMENTS_MANAGE)
    assert finance_client.get(url_index).status_code == HTTPStatus.FORBIDDEN
    assert finance_client.get(url_detail).status_code == HTTPStatus.FORBIDDEN
    assert finance_client.post(url_export).status_code == HTTPStatus.FORBIDDEN

    scoped, scoped_client = account(
        "supplier-scope-campaign", ORDERS_MANAGE, scope=("orders", str(campaign.pk)),
    )
    assert scoped_client.get(url_index).status_code == HTTPStatus.OK
    listing = scoped_client.get(url_list)
    assert listing.status_code == HTTPStatus.OK
    assert supplier_order.order_number.encode() in listing.content
    assert foreign_order.order_number.encode() not in listing.content
    assert scoped_client.get(url_detail).status_code == HTTPStatus.OK
    assert scoped_client.get(url_foreign).status_code == HTTPStatus.FORBIDDEN
    assert scoped_client.get(url_print).status_code == HTTPStatus.OK
    assert scoped_client.get(reverse("fulfillment_admin:supplier_order_print", kwargs={
        "supplier_order_id": foreign_order.pk,
    })).status_code == HTTPStatus.FORBIDDEN
    assert scoped_client.get(url_preview, {"campaign": str(campaign.pk)}).status_code == HTTPStatus.OK
    assert scoped_client.get(url_preview, {"campaign": str(other["campaign"].pk)}).status_code == HTTPStatus.FORBIDDEN
    assert scoped_client.get(reverse("orders_admin:order_detail", kwargs={
        "order_id": ctx["order_a"].pk,
    })).status_code == HTTPStatus.FORBIDDEN
    assert scoped_client.get(reverse("fulfillment_admin:notice_list")).status_code == HTTPStatus.FORBIDDEN
    _, member_scope_only = account(
        "supplier-scope-member-only", MEMBERS_READ, scope=("members", str(ctx["member_a"].pk)),
    )
    assert member_scope_only.get(url_index).status_code == HTTPStatus.FORBIDDEN
    assert member_scope_only.get(url_detail).status_code == HTTPStatus.FORBIDDEN
    grant = DirectPermissionGrant.objects.get(user=scoped, permission=ORDERS_MANAGE)
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    assert scoped_client.get(url_index).status_code == HTTPStatus.FORBIDDEN
    assert scoped_client.get(url_detail).status_code == HTTPStatus.FORBIDDEN
    grant.revoked_at = None
    grant.save(update_fields=["revoked_at"])
    assert scoped_client.get(url_index).status_code == HTTPStatus.OK
    manager.mfa_device.delete()
    assert client.get(url_index).status_code == HTTPStatus.FORBIDDEN
    assert ctx["order_a"].payment_receivable.adjustments.count() == 0


def _http_formula_scenario(local_cms, name):
    manager, client, request = setup_manager(f"{name}-manager")
    _, _, _, formula_product = new_product(manager, client, label="Formel")
    order_services.update_catalog(request, "product", formula_product.pk, 0, {
        "name": "=SUM(A1)", "description": "Formelschutz", "category": formula_product.category,
        "unit": formula_product.unit, "supplier": formula_product.supplier, "is_active": True,
    })
    campaign = make_supplier_campaign(
        manager, client, title="HTTP Lieferantenbestellung",
        products=[{"product": formula_product, "price": 500, "max_quantity": 20}],
    )
    row = CampaignProduct.objects.get(campaign=campaign, product=formula_product)
    order_user, _, order_client = make_member(f"{name}-member")
    order = place_order(order_user, order_client, campaign, {str(row.pk): 3})
    close_campaign(manager, client, campaign)
    return {
        "manager": manager, "client": client, "campaign": campaign,
        "create_url": reverse("fulfillment_admin:supplier_order_create"),
        "supplier_name": "Lieferant Formel", "row": row, "order": order,
    }


def test_supplier_order_http_create_preview_detail_print_and_csrf(local_cms):
    ctx = _http_formula_scenario(local_cms, "supplier-http")
    manager, client, campaign = ctx["manager"], ctx["client"], ctx["campaign"]
    create_url = ctx["create_url"]
    preview = client.get(create_url, {
        "campaign": str(campaign.pk), "supplier": ctx["supplier_name"],
    })
    assert preview.status_code == HTTPStatus.OK
    html = preview.content.decode()
    assert "=SUM(A1)" in html
    assert len(ids(html)) == len(set(ids(html)))
    assert client.get(create_url, {"campaign": "not-a-uuid"}).status_code == HTTPStatus.BAD_REQUEST
    _, finance_client = account(
        "supplier-http-finance", PermissionCode.PAYMENTS_MANAGE,
    )
    assert finance_client.get(create_url).status_code == HTTPStatus.FORBIDDEN
    strict = Client(enforce_csrf_checks=True)
    strict.force_login(manager)
    submission = uuid4()
    post_data = {
        "campaign": str(campaign.pk), "supplier": ctx["supplier_name"],
        "expected_campaign_revision": campaign.revision,
        "preview_digest": preview.context["preview_digest"],
        "submission_id": str(submission), "reason": "", "confirm": "on",
    }
    assert strict.post(create_url, post_data).status_code == HTTPStatus.FORBIDDEN
    assert SupplierOrder.objects.count() == 0
    assert client.post(create_url, {**post_data, "confirm": ""}).status_code == HTTPStatus.BAD_REQUEST
    assert client.post(create_url, {
        **post_data, "preview_digest": "0" * 64,
    }).status_code == HTTPStatus.BAD_REQUEST
    missing_digest = {key: value for key, value in post_data.items() if key != "preview_digest"}
    missing_response = client.post(create_url, missing_digest)
    assert missing_response.status_code == HTTPStatus.BAD_REQUEST
    fresh_form = missing_response.context["form"]
    assert len(str(fresh_form.initial["preview_digest"])) == PREVIEW_DIGEST_LENGTH
    assert str(fresh_form.initial["submission_id"]) != str(submission)
    assert SupplierOrder.objects.count() == 0
    created = client.post(create_url, post_data)
    assert created.status_code == HTTPStatus.FOUND
    supplier_order = SupplierOrder.objects.get()
    detail_url = reverse("fulfillment_admin:supplier_order_detail", kwargs={
        "supplier_order_id": supplier_order.pk,
    })
    assert created.url == detail_url
    repeat = client.post(create_url, post_data)
    assert repeat.status_code == HTTPStatus.FOUND and repeat.url == detail_url
    assert SupplierOrder.objects.count() == EXPORT_ORDER_LINES
    again_preview = client.get(create_url, {
        "campaign": str(campaign.pk), "supplier": ctx["supplier_name"],
    })
    assert again_preview.status_code == HTTPStatus.OK
    assert supplier_order.order_number.encode() in again_preview.content
    detail = client.get(detail_url)
    assert detail.status_code == HTTPStatus.OK
    detail_html = detail.content.decode()
    assert len(ids(detail_html)) == len(set(ids(detail_html)))
    assert "Lieferant Formel" in detail_html and "=SUM(A1)" in detail_html
    assert QUANTITY_NOTE in detail_html
    assert "Lieferantenbestellung bestätigt" in detail_html
    print_page = client.get(reverse("fulfillment_admin:supplier_order_print", kwargs={
        "supplier_order_id": supplier_order.pk,
    }))
    assert print_page.status_code == HTTPStatus.OK
    assert "=SUM(A1)" in print_page.content.decode()


def test_supplier_order_export_csv_formula_limits_audit_and_scope(local_cms):
    ctx = _http_formula_scenario(local_cms, "supplier-export")
    manager, client, campaign = ctx["manager"], ctx["client"], ctx["campaign"]
    supplier_order = create_supplier_order(manager, client, campaign, ctx["supplier_name"])
    detail_url = reverse("fulfillment_admin:supplier_order_detail", kwargs={
        "supplier_order_id": supplier_order.pk,
    })
    export_url = reverse("fulfillment_admin:supplier_order_export", kwargs={
        "supplier_order_id": supplier_order.pk,
    })
    strict = Client(enforce_csrf_checks=True)
    strict.force_login(manager)
    assert client.get(export_url).status_code == HTTPStatus.METHOD_NOT_ALLOWED
    assert strict.post(export_url, {}).status_code == HTTPStatus.FORBIDDEN
    assert FulfillmentExportRun.objects.count() == 0
    exported = client.post(export_url, {})
    assert exported.status_code == HTTPStatus.OK
    assert exported["Content-Type"] == "text/csv; charset=utf-8"
    assert exported["Content-Disposition"] == 'attachment; filename="lieferantenbestellung.csv"'
    assert exported["X-Content-Type-Options"] == "nosniff"
    assert "private" in exported["Cache-Control"] and "no-store" in exported["Cache-Control"]
    assert exported.content.startswith(b"\xef\xbb\xbf")
    rows = csv_rows(exported)
    assert len(rows) == EXPORT_ORDER_LINES
    assert rows[0]["Produkt"] == "'=SUM(A1)"
    assert rows[0]["Lieferant"] == "Lieferant Formel"
    assert_csv_columns(rows[0], {
        "Bestellt (Original)": "3",
        "Korrektur Bestellmenge": "0",
        "Maßgeblich bestellt": "3",
        "Kundenbestellungen bezahlt (Stand Bestätigung)": "0",
        "Kundenbestellungen offen/unbezahlt (Stand Bestätigung)": "3",
        "Geliefert": "0",
        "Offen/Fehlmenge": "3",
        "Überlieferung": "0",
    })
    run = FulfillmentExportRun.objects.get()
    assert run.kind == "supplier_order" and run.row_count == EXPORT_ORDER_LINES
    assert run.supplier_order_id == supplier_order.pk and run.actor_id == manager.pk
    assert "Produkt" in run.columns and "=SUM(A1)" not in str(run.columns)
    original_max_rows = export.MAX_ROWS
    original_max_bytes = export.MAX_BYTES
    try:
        export.MAX_ROWS = 0
        limited = client.post(export_url, {})
        assert limited.status_code == HTTPStatus.BAD_REQUEST and b"Positionen" in limited.content
        assert FulfillmentExportRun.objects.count() == EXPORT_ORDER_LINES
        export.MAX_ROWS = original_max_rows
        export.MAX_BYTES = 10
        too_large = client.post(export_url, {})
        assert too_large.status_code == HTTPStatus.BAD_REQUEST and b"256 KiB" in too_large.content
        assert FulfillmentExportRun.objects.count() == EXPORT_ORDER_LINES
    finally:
        export.MAX_ROWS = original_max_rows
        export.MAX_BYTES = original_max_bytes
    _, scoped_client = account(
        "supplier-http-foreign", ORDERS_MANAGE, scope=("orders", str(uuid4())),
    )
    assert scoped_client.get(detail_url).status_code == HTTPStatus.FORBIDDEN
    assert scoped_client.post(export_url).status_code == HTTPStatus.FORBIDDEN
    assert scoped_client.get(reverse("fulfillment_admin:supplier_order_print", kwargs={
        "supplier_order_id": supplier_order.pk,
    })).status_code == HTTPStatus.FORBIDDEN

def test_supplier_order_requires_preview_digest_and_campaign_revision(local_cms):
    manager, client, _request = setup_manager("supplier-binding-manager")
    ctx = fixed_order_scenario(
        manager, client, title="Bindung", label="binding", quantity=ORDERED_PRODUCT_TWO,
    )
    campaign = ctx["campaign"]
    supplier_name = ctx["supplier"].name
    preview = supplier_preview(manager, client, campaign, supplier_name)
    request = request_for(manager, client)
    for digest in (None, "", "0" * 64, "not-a-digest"):
        with pytest.raises(ValidationError, match="Vorschau"):
            services.create_supplier_order(
                request, campaign.pk, supplier_name, preview_digest=digest,
                expected_campaign_revision=campaign.revision, submission_id=uuid4(),
            )
    with pytest.raises(ValidationError, match="Kampagnenstand"):
        services.create_supplier_order(
            request, campaign.pk, supplier_name, preview_digest=preview["preview_digest"],
            expected_campaign_revision=None, submission_id=uuid4(),
        )
    assert SupplierOrder.objects.count() == 0
    created = services.create_supplier_order(
        request, campaign.pk, supplier_name, preview_digest=preview["preview_digest"],
        expected_campaign_revision=campaign.revision, submission_id=uuid4(),
    )
    assert created.lines.get().ordered_quantity == ORDERED_PRODUCT_TWO


def test_supplier_order_stale_preview_returns_fresh_form_and_confirms(local_cms):
    manager, client, _request = setup_manager("stale-preview-manager")
    _, _, _, product = new_product(manager, client, label="stale-preview")
    campaign = make_supplier_campaign(
        manager, client, title="Stale Vorschau",
        products=[{"product": product, "price": 500, "max_quantity": 20}],
    )
    row = CampaignProduct.objects.get(campaign=campaign, product=product)
    user_a, _, client_a = make_member("stale-preview-a")
    user_b, _, client_b = make_member("stale-preview-b")
    order_a = place_order(user_a, client_a, campaign, {str(row.pk): 3})
    place_order(user_b, client_b, campaign, {str(row.pk): ORDERED_PRODUCT_TWO})
    close_campaign(manager, client, campaign)
    create_url = reverse("fulfillment_admin:supplier_order_create")
    preview = client.get(create_url, {
        "campaign": str(campaign.pk), "supplier": "Lieferant stale-preview",
    })
    assert preview.status_code == HTTPStatus.OK
    old_digest = preview.context["preview_digest"]
    old_submission = preview.context["form"].initial["submission_id"]
    order_services.cancel_offline_order(
        request_for(manager, client), order_a.pk, order_a.revision, "Vor Bestätigung storniert",
    )
    stale = client.post(create_url, {
        "campaign": str(campaign.pk), "supplier": "Lieferant stale-preview",
        "expected_campaign_revision": campaign.revision,
        "preview_digest": old_digest, "submission_id": str(old_submission),
        "reason": "", "confirm": "on",
    })
    assert stale.status_code == HTTPStatus.BAD_REQUEST
    assert SupplierOrder.objects.count() == 0
    fresh_form = stale.context["form"]
    assert fresh_form is not None
    fresh_digest = fresh_form.initial["preview_digest"]
    assert len(fresh_digest) == PREVIEW_DIGEST_LENGTH and fresh_digest != old_digest
    assert fresh_form.initial["preview_digest"] == stale.context["preview_digest"]
    assert fresh_form.initial["submission_id"] != old_submission
    assert old_digest.encode() not in stale.content
    created = client.post(create_url, {
        "campaign": str(campaign.pk), "supplier": "Lieferant stale-preview",
        "expected_campaign_revision": fresh_form.initial["expected_campaign_revision"],
        "preview_digest": fresh_digest,
        "submission_id": str(fresh_form.initial["submission_id"]),
        "reason": "", "confirm": "on",
    })
    assert created.status_code == HTTPStatus.FOUND
    supplier_order = SupplierOrder.objects.get()
    assert supplier_order.lines.get().ordered_quantity == ORDERED_PRODUCT_TWO


def test_supplier_order_csv_after_correction_and_receipt_is_consistent(local_cms):
    ctx = _aggregation_scenario(local_cms)
    manager, client = ctx["manager"], ctx["client"]
    campaign = ctx["campaign"]
    supplier_order = create_supplier_order(
        manager, client, campaign, ctx["supplier_two"],
    )
    line = supplier_order.lines.get()
    assert line.ordered_quantity == ORDERED_PRODUCT_TWO
    assert line.paid_quantity == ORDERED_PRODUCT_TWO and line.unpaid_quantity == 0
    correct_supplier_order(
        manager, client, supplier_order, {str(line.pk): CORRECTION_QUANTITY},
        reason="Nachbestellung", submission_id=uuid4(),
    )
    record_receipt(
        manager, client, supplier_order, {str(line.pk): 4}, note="Teillieferung",
        submission_id=uuid4(),
    )
    correct_receipt(
        manager, client, supplier_order, {str(line.pk): 1}, reason="Nachlieferung",
        submission_id=uuid4(),
    )
    export_url = reverse("fulfillment_admin:supplier_order_export", kwargs={
        "supplier_order_id": supplier_order.pk,
    })
    exported = client.post(export_url, {})
    assert exported.status_code == HTTPStatus.OK
    rows = csv_rows(exported)
    assert len(rows) == EXPORT_ORDER_LINES
    assert_csv_columns(rows[0], {
        "Bestellt (Original)": "2",
        "Korrektur Bestellmenge": "2",
        "Maßgeblich bestellt": "4",
        "Kundenbestellungen bezahlt (Stand Bestätigung)": "2",
        "Kundenbestellungen offen/unbezahlt (Stand Bestätigung)": "0",
        "Geliefert": "5",
        "Offen/Fehlmenge": "0",
        "Überlieferung": "1",
    })
    detail = client.get(reverse("fulfillment_admin:supplier_order_detail", kwargs={
        "supplier_order_id": supplier_order.pk,
    }))
    assert detail.status_code == HTTPStatus.OK
    detail_html = detail.content.decode()
    assert "Bestellt (Original)" in detail_html
    assert "Korrektur Bestellmenge" in detail_html
    assert "Maßgeblich bestellt" in detail_html
    assert "Kunden bezahlt" in detail_html
    assert "Kunden offen/unbezahlt" in detail_html
    print_page = client.get(reverse("fulfillment_admin:supplier_order_print", kwargs={
        "supplier_order_id": supplier_order.pk,
    }))
    assert print_page.status_code == HTTPStatus.OK
    assert "Maßgeblich bestellt" in print_page.content.decode()


def test_supplier_order_number_fallback_respects_max_length(local_cms, monkeypatch):
    manager, client, _request = setup_manager("order-number-manager")
    ctx = fixed_order_scenario(
        manager, client, title="Nummernfallback", label="number-fallback", quantity=1,
    )
    now = timezone.now()
    local = timezone.localtime(now)
    token = "ab" * 16
    existing_number = f"LB-{local:%y%m%d}-{token[:10].upper()}"
    SupplierOrder.objects.create(
        campaign=ctx["campaign"], supplier=ctx["supplier"],
        supplier_name=ctx["supplier"].name, order_number=existing_number, version=1,
        version_reason="", submission_id=uuid4(), submission_digest=b"s" * 32,
        lines_digest=b"l" * 32, confirmed_by=manager, confirmed_at=now,
    )
    monkeypatch.setattr(services, "uuid4", lambda: SimpleNamespace(hex=token))
    number = services._supplier_order_number(now)
    max_length = SupplierOrder._meta.get_field("order_number").max_length
    assert max_length == ORDER_NUMBER_MAX_LENGTH
    assert len(number) == max_length
    assert number == f"LB-{local:%y%m%d}-{token[:30].upper()}"
    assert number != existing_number


def test_supplier_order_detail_uses_authorized_actor_labels(local_cms):
    manager, client, _request = setup_manager("supplier-actor-manager")
    ctx = fixed_order_scenario(
        manager, client, title="Akteur-Lieferant", label="supplier-actor", quantity=1,
    )
    visible_manager_member = make_member_for_existing_user(
        manager, "sichtbarer-lieferantenname",
    )
    supplier_order = create_supplier_order(
        manager, client, ctx["campaign"], ctx["supplier"].name,
    )
    detail_url = reverse("fulfillment_admin:supplier_order_detail", kwargs={
        "supplier_order_id": supplier_order.pk,
    })
    page = client.get(detail_url)
    assert page.status_code == HTTPStatus.OK
    html = page.content.decode()
    assert visible_manager_member.display_name in html
    assert f"Konto #{manager.pk}" not in html
    scoped, scoped_client = account(
        "supplier-actor-scoped", ORDERS_MANAGE,
        scope=("orders", str(ctx["campaign"].pk)),
    )
    scoped_page = scoped_client.get(detail_url)
    assert scoped_page.status_code == HTTPStatus.OK
    scoped_html = scoped_page.content.decode()
    assert f"Konto #{manager.pk}" in scoped_html
    assert visible_manager_member.display_name not in scoped_html

def test_supplier_order_payment_after_confirmation_creates_no_new_version(local_cms):
    manager, client, _request = setup_manager("payment-version-manager")
    ctx = fixed_order_scenario(
        manager, client, title="Zahlung nach Bestellung", label="payment-version",
        quantity=ORDERED_PRODUCT_TWO,
    )
    campaign = ctx["campaign"]
    supplier_name = ctx["supplier"].name
    supplier_order = create_supplier_order(manager, client, campaign, supplier_name)
    line = supplier_order.lines.get()
    assert line.ordered_quantity == ORDERED_PRODUCT_TWO
    assert line.paid_quantity == 0 and line.unpaid_quantity == ORDERED_PRODUCT_TWO
    before = supplier_preview(manager, client, campaign, supplier_name)
    pay_order(manager, ctx["order"], ctx["member"], reference="payment-after-order")
    after = supplier_preview(manager, client, campaign, supplier_name)
    assert after["preview_digest"] == before["preview_digest"]
    assert after["selected_lines"][0]["paid_quantity"] == ORDERED_PRODUCT_TWO
    assert after["selected_lines"][0]["unpaid_quantity"] == 0
    request = request_for(manager, client)
    for reason in ("", "Zahlung nach Bestätigung"):
        with pytest.raises(ValidationError, match="unverändert"):
            services.create_supplier_order(
                request, campaign.pk, supplier_name,
                preview_digest=after["preview_digest"],
                expected_campaign_revision=campaign.revision,
                submission_id=uuid4(), reason=reason,
            )
    assert SupplierOrder.objects.filter(campaign=campaign, supplier_name=supplier_name).count() == 1
    line.refresh_from_db()
    assert line.paid_quantity == 0 and line.unpaid_quantity == ORDERED_PRODUCT_TWO
    replay = services.create_supplier_order(
        request, campaign.pk, supplier_name,
        preview_digest=before["preview_digest"],
        expected_campaign_revision=campaign.revision,
        submission_id=supplier_order.submission_id, reason="",
    )
    assert replay.pk == supplier_order.pk
    assert SupplierOrder.objects.filter(campaign=campaign, supplier_name=supplier_name).count() == 1


def test_supplier_order_supplier_fk_requires_consistent_historical_name(local_cms):
    manager, client, request = setup_manager("supplier-fk-manager")
    consistent = fixed_order_scenario(
        manager, client, title="Lieferantenkonsistenz", label="supplier-fk-ok", quantity=1,
    )
    consistent_order = create_supplier_order(
        manager, client, consistent["campaign"], consistent["supplier"].name,
    )
    assert consistent_order.supplier_id == consistent["supplier"].pk
    reassigned = fixed_order_scenario(
        manager, client, title="Lieferantenumzuordnung", label="supplier-fk-move", quantity=1,
    )
    new_supplier = order_services.create_catalog(request, "supplier", {
        "name": "Lieferant Neu zugeordnet", "note": "Synthetisch", "is_active": True,
    })
    product = reassigned["product"]
    product.refresh_from_db()
    request = request_for(manager, client)
    order_services.update_catalog(request, "product", product.pk, product.revision, {
        "name": product.name, "description": product.description,
        "category": product.category, "unit": product.unit,
        "supplier": new_supplier, "is_active": True,
    })
    supplier_name = reassigned["supplier"].name
    reassigned_order = create_supplier_order(
        manager, client, reassigned["campaign"], supplier_name,
    )
    assert reassigned_order.supplier_name == supplier_name
    assert reassigned_order.supplier_id is None
    assert reassigned_order.lines.get().supplier_name == supplier_name


def test_supplier_order_aggregate_quantity_limit_fails_closed(local_cms):
    manager, client, _request = setup_manager("aggregate-limit-manager")
    _, _, _, product = new_product(manager, client, label="aggregate-limit")
    campaign = make_supplier_campaign(
        manager, client, title="Aggregatgrenze",
        products=[{"product": product, "price": 1, "max_quantity": 500001}],
    )
    row = CampaignProduct.objects.get(campaign=campaign, product=product)
    user_a, _, client_a = make_member("aggregate-limit-a")
    user_b, _, client_b = make_member("aggregate-limit-b")
    place_order(user_a, client_a, campaign, {str(row.pk): 500001})
    place_order(user_b, client_b, campaign, {str(row.pk): 500001})
    close_campaign(manager, client, campaign)
    supplier_name = "Lieferant aggregate-limit"
    with pytest.raises(ValidationError, match="Höchstmenge"):
        supplier_preview(manager, client, campaign, supplier_name)
    create_url = reverse("fulfillment_admin:supplier_order_create")
    preview_page = client.get(create_url, {
        "campaign": str(campaign.pk), "supplier": supplier_name,
    })
    assert preview_page.status_code == HTTPStatus.BAD_REQUEST
    assert "Höchstmenge" in preview_page.content.decode()
    projection = order_selectors.aggregation_rows(
        request_for(manager, client, method="get"), campaign_id=str(campaign.pk),
    )
    lines = aggregation.supplier_lines(projection["rows"], supplier_name)
    digest = aggregation.preview_digest(lines)
    with pytest.raises(ValidationError, match="Höchstmenge"):
        services.create_supplier_order(
            request_for(manager, client), campaign.pk, supplier_name,
            preview_digest=digest, expected_campaign_revision=campaign.revision,
            submission_id=uuid4(),
        )
    posted = client.post(create_url, {
        "campaign": str(campaign.pk), "supplier": supplier_name,
        "expected_campaign_revision": campaign.revision,
        "preview_digest": digest, "submission_id": str(uuid4()),
        "reason": "", "confirm": "on",
    })
    assert posted.status_code == HTTPStatus.BAD_REQUEST
    assert "Höchstmenge" in posted.content.decode()
    assert SupplierOrder.objects.filter(campaign=campaign).count() == 0
