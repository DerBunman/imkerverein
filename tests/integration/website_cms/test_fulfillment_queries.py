"""Navigation, task and query-growth tests for fulfillment routes (#64/#65)."""
from http import HTTPStatus
from uuid import uuid4

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import DirectPermissionGrant
from fulfillment import selectors, services
from fulfillment.models import OrderNotice, SupplierOrder
from orders.models import CampaignProduct
from website import portal

from .fulfillment_helpers import (
    close_campaign,
    correct_receipt,
    create_supplier_order,
    make_supplier_campaign,
    mark_ready,
    new_product,
    place_order,
    record_receipt,
    request_for,
    setup_manager,
)
from .helpers import account
from .orders_helpers import MEMBERS_READ, ORDERS_MANAGE, make_member

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]

DASHBOARD_BUDGET = 140
EXTRA_NOTICE_COUNT = 3
TOTAL_NOTICE_COUNT = 4


def dashboard_tasks(response):
    return {item.title: item.task_count for section in response.context["dashboard_sections"]
            for item in section.items if item.task_count}


def assert_task_contract(page, expected_count):
    source = portal.TASKS["fulfillment-notices"]
    assert source.navigation_key == "fulfillment-admin"
    assert source.title == "Offene Abholmitteilungen"
    assert source.route == "fulfillment_admin:notice_list"
    assert source.description == "Manuelle Abholmitteilungen dokumentieren."
    assert source.count is portal.pending_fulfillment_notice_count
    assert reverse(source.route) == reverse("fulfillment_admin:notice_list")
    assert "fulfillment-notices" not in portal.DASHBOARD
    titles = [item.title for section in page.context["dashboard_sections"] for item in section.items]
    assert titles.count("Offene Abholmitteilungen") == (1 if expected_count else 0)
    navigation = {item["label"]: item for group in page.context["portal_groups"]
                  for item in group["items"]}
    assert navigation["Bestellabwicklung"]["task_count"] == expected_count


def _task_scenario(local_cms):
    manager, client, request = setup_manager("fulfillment-query-manager")
    _, _, _, product = new_product(manager, client, label="fulfillment-query")
    campaign = make_supplier_campaign(
        manager, client, title="Abfragekampagne",
        products=[{"product": product, "price": 500, "max_quantity": 20}],
    )
    row = CampaignProduct.objects.get(campaign=campaign, product=product)
    user, member, member_client = make_member("fulfillment-query-member")
    order = place_order(user, member_client, campaign, {str(row.pk): 2})
    mark_ready(manager, client, order)
    order.refresh_from_db()
    close_campaign(manager, client, campaign)
    supplier_order = create_supplier_order(manager, client, campaign, "Lieferant fulfillment-query")
    return {
        "manager": manager, "client": client, "request": request,
        "campaign": campaign, "row": row, "user": user, "member": member,
        "member_client": member_client, "order": order,
        "supplier_order": supplier_order,
    }


def test_fulfillment_navigation_task_scope_and_notice_completion(local_cms):
    ctx = _task_scenario(local_cms)
    manager, client, order = ctx["manager"], ctx["client"], ctx["order"]
    notice = OrderNotice.objects.get(order=order)
    home = reverse("accounts:home")
    page = client.get(home)
    assert page.status_code == HTTPStatus.OK
    assert "Bestellabwicklung" in page.content.decode()
    assert reverse("fulfillment_admin:index").encode() in page.content
    assert "Offene Abholmitteilungen" in page.content.decode()
    assert reverse("fulfillment_admin:notice_list").encode() in page.content
    tasks = dashboard_tasks(page)
    assert tasks.get("Offene Abholmitteilungen") == 1
    assert_task_contract(page, 1)
    assert portal.pending_fulfillment_notice_count(
        request_for(manager, client, method="get"),
    ) == 1
    with CaptureQueriesContext(connection) as captured:
        assert client.get(home).status_code == HTTPStatus.OK
    assert len(captured) <= DASHBOARD_BUDGET
    # Ordinary member, finance-only and foreign-scope managers never see the task/nav entry.
    assert b"Bestellabwicklung" not in ctx["member_client"].get(home).content
    _, finance_client = account("fulfillment-query-finance", "payments.manage")
    finance_home = finance_client.get(home)
    assert b"Bestellabwicklung" not in finance_home.content
    assert "Offene Abholmitteilungen" not in finance_home.content.decode()
    foreign, foreign_client = account(
        "fulfillment-query-foreign", ORDERS_MANAGE, scope=("orders", str(uuid4())),
    )
    DirectPermissionGrant.objects.create(user=foreign, permission=MEMBERS_READ)
    foreign_home = foreign_client.get(home)
    assert dashboard_tasks(foreign_home).get("Offene Abholmitteilungen") is None
    # Campaign + member scope sees the task only for its own order.
    scoped, scoped_client = account(
        "fulfillment-query-scoped", ORDERS_MANAGE, scope=("orders", str(ctx["campaign"].pk)),
    )
    grant = DirectPermissionGrant.objects.create(
        user=scoped, permission=MEMBERS_READ, scope_resource="members", scope_id=str(ctx["member"].pk),
    )
    scoped_home = scoped_client.get(home)
    assert dashboard_tasks(scoped_home).get("Offene Abholmitteilungen") == 1
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    assert dashboard_tasks(scoped_client.get(home)).get("Offene Abholmitteilungen") is None
    # Completing the manual task clears the count/filtered page.
    services.complete_manual_notice(
        request_for(manager, client), notice.pk, notice.revision, "Persönlich informiert",
    )
    after = client.get(home)
    assert dashboard_tasks(after).get("Offene Abholmitteilungen") is None
    assert_task_contract(after, 0)
    assert portal.pending_fulfillment_notice_count(
        request_for(manager, client, method="get"),
    ) == 0
    notice_list = client.get(reverse("fulfillment_admin:notice_list"))
    assert notice_list.status_code == HTTPStatus.OK
    assert order.order_number.encode() not in notice_list.content
    assert ctx["member"].display_name  # visible only to authorized scopes


def test_fulfillment_route_query_growth_and_budgets(local_cms):
    ctx = _task_scenario(local_cms)
    manager, client = ctx["manager"], ctx["client"]
    supplier_order = ctx["supplier_order"]
    line = supplier_order.lines.get()
    record_receipt(manager, client, supplier_order, {str(line.pk): 1}, note="Start")
    detail_url = reverse("fulfillment_admin:supplier_order_detail", kwargs={
        "supplier_order_id": supplier_order.pk,
    })
    create_url = reverse("fulfillment_admin:supplier_order_create")
    routes = [
        (client, reverse("fulfillment_admin:index"), 125),
        (client, reverse("fulfillment_admin:supplier_order_list"), 105),
        (client, detail_url, 105),
        (client, create_url + f"?campaign={ctx['campaign'].pk}&supplier=Lieferant+fulfillment-query", 120),
        (client, reverse("fulfillment_admin:notice_list"), 110),
        (client, reverse("orders_admin:order_detail", kwargs={"order_id": ctx["order"].pk}), 125),
        (ctx["member_client"], reverse("orders:order_detail", kwargs={"order_id": ctx["order"].pk}), 105),
        (client, reverse("accounts:home"), DASHBOARD_BUDGET),
    ]

    def counts():
        result = []
        for browser, url, _budget in routes:
            with CaptureQueriesContext(connection) as captured:
                response = browser.get(url)
                assert response.status_code == HTTPStatus.OK, url
            result.append(len(captured))
        return result

    small = counts()
    for index in range(4):
        record_receipt(manager, client, supplier_order, {str(line.pk): 1}, note=f"Nachtrag {index}")
        correct_receipt(manager, client, supplier_order, {str(line.pk): -1}, reason=f"Korrektur {index}")
    # Additional manual notices and supplier orders in scope must not grow per-row queries.
    for index in range(EXTRA_NOTICE_COUNT):
        _, _, _, extra_product = new_product(manager, client, label=f"fulfillment-extra-{index}")
        extra_campaign = make_supplier_campaign(
            manager, client, title=f"Extra {index}",
            products=[{"product": extra_product, "price": 500, "max_quantity": 20}],
        )
        extra_row = CampaignProduct.objects.get(campaign=extra_campaign, product=extra_product)
        user, _, member_client = make_member(f"fulfillment-extra-member-{index}")
        place_order(user, member_client, extra_campaign, {str(extra_row.pk): 1})
        mark_ready(manager, client, extra_campaign.orders.get())
        close_campaign(manager, client, extra_campaign)
        create_supplier_order(
            manager, client, extra_campaign, f"Lieferant fulfillment-extra-{index}",
        )
    large = counts()
    assert large == small, (small, large)
    assert all(
        count <= budget for count, (_browser, _url, budget) in zip(large, routes, strict=True)
    ), (large, [budget for _b, _u, budget in routes])
    # Pagination remains bounded at 25.
    list_page = client.get(reverse("fulfillment_admin:supplier_order_list"))
    assert len(list_page.context["page"]) == SupplierOrder.objects.count()
    assert len(selectors.visible_manual_notices(ctx["request"])) == TOTAL_NOTICE_COUNT
    assert "Bestellabwicklung" in client.get(reverse("accounts:home")).content.decode()
    assert "fulfillment-admin" in portal.NAVIGATION
