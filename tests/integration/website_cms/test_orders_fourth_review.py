"""Regression tests for the fourth independent review round on B05 collective orders."""
from http import HTTPStatus
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts import mfa
from accounts.permissions import PermissionCode
from fulfillment.models import OrderNotice
from orders import services
from orders.models import (
    CampaignProduct,
    Order,
    OrderAmendment,
    OrderAudit,
    OrderItemCorrection,
    OrderShortfallCredit,
    allow_pending_amendment,
    apply_effective_quantities,
)
from payments import balances, integrity
from payments.models import ReceivableAdjustment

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


def _admin(name="orders-fourth-admin"):
    manager, client = account(
        name, ORDERS_MANAGE, MEMBERS_READ, MEMBERS_MANAGE, PAYMENTS_MANAGE,
    )
    approve_orders("ORDINARY", True, actor=manager)
    return manager, client, request_for(manager, client)


def _two_product_order(manager, client, name, *, quantities=None):
    member_user, member, member_client = make_member(name)
    catalog_a = make_catalog(manager, client, suffix=f"-{name}-a")
    _, _, _, product_b = make_catalog(manager, client, suffix=f"-{name}-b")
    product_a = catalog_a[3]
    campaign = make_campaign(
        manager, client, title=f"Mehr {name}", product=product_a, fixed_price_cents=500,
        max_quantity=20, publish=False, suffix=f"-{name}",
    )
    request = request_for(manager, client)
    services.add_campaign_product(request, campaign.pk, campaign.revision, {
        "product": product_b, "fixed_unit_price_cents": 700, "min_quantity": 1,
        "max_quantity": 20, "position": 1, "tiers": [],
    })
    campaign.refresh_from_db()
    services.publish_campaign(request, campaign.pk, campaign.revision)
    campaign.refresh_from_db()
    row_a = CampaignProduct.objects.get(campaign=campaign, product=product_a)
    row_b = CampaignProduct.objects.get(campaign=campaign, product=product_b)
    values = quantities or {str(row_a.pk): 2, str(row_b.pk): 2}
    order = services.create_own_order(
        request_for(member_user, member_client), campaign.pk, values, submission_id=uuid4(),
    )
    return campaign, row_a, row_b, member_user, member, member_client, order


def _fixed_order(manager, client, name, *, quantity=2, price=500, title_prefix="Fourth"):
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


def _evidence(reference="Lieferschein fourth"):
    return {"short_delivery_reference": reference, "final_short_delivery_confirmed": True}


def _credit(
    request, order, quantities, submission=None, reason="Fehlmenge", *,
    reference="Lieferschein fourth",
):
    submission = submission or uuid4()
    token = shortfall_preview_token(
        request, order, quantities, submission, reason, reference=reference, confirmed=True,
    )
    return services.credit_shortfall(
        request, order.pk, order.revision, quantities, submission, reason,
        release_token=token, short_delivery_reference=reference,
        final_short_delivery_confirmed=True,
    )


def _set_mfa_age(client, age, fixed_now):
    session = client.session
    marker = dict(session[mfa.MARKER])
    marker["at"] = int(fixed_now.timestamp()) - age
    session[mfa.MARKER] = marker
    session.save()


def test_confirmed_edit_preview_and_write_normalize_cleared_fields_identically(local_cms):
    manager, client, admin_request = _admin("orders-fourth-edit")
    campaign, row_a, row_b, member_user, member, member_client, order = _two_product_order(
        manager, client, "fourth-edit-a",
    )
    edit_url = reverse("orders_admin:order_edit", kwargs={"order_id": order.pk})
    preview = client.post(edit_url, {
        "action": "preview", "expected": order.revision,
        f"qty_{row_a.pk.hex}": "", f"qty_{row_b.pk.hex}": "3",
        "reason": "A entfernt, B erhöht",
    })
    assert preview.status_code == HTTPStatus.OK, preview.content.decode()
    preview_data = preview.context["preview"]
    assert preview_data["total_cents"] == 3 * 700
    assert [row["product"].name for row in preview_data["rows"]] == [row_b.product.name]
    token = preview.context["preview_token"]
    direct_preview = services.confirmed_order_preview(
        order, {str(row_a.pk): None, str(row_b.pk): 3},
    )
    assert direct_preview["total_cents"] == preview_data["total_cents"]
    assert [
        (row["product"].name, row["quantity"], row["line_total_cents"])
        for row in direct_preview["rows"]
    ] == [
        (row["product"].name, row["quantity"], row["line_total_cents"])
        for row in preview_data["rows"]
    ]
    saved = client.post(edit_url, {
        "action": "save", "expected": order.revision,
        f"qty_{row_a.pk.hex}": "", f"qty_{row_b.pk.hex}": "3",
        "reason": "A entfernt, B erhöht", "preview_token": token,
    })
    assert saved.status_code == HTTPStatus.FOUND
    order.refresh_from_db()
    assert order.total_cents == 3 * 700
    item_a = order.items.get(campaign_product=row_a)
    item_b = order.items.get(campaign_product=row_b)
    assert apply_effective_quantities([item_a])[0].effective_quantity == 0
    assert apply_effective_quantities([item_b])[0].effective_quantity == 3
    assert ReceivableAdjustment.objects.get(
        receivable=order.payment_receivable, source="orders:amend",
    ).delta_cents == 3 * 700 - (2 * 500 + 2 * 700)
    assert balances.liability(order.payment_receivable) == order.total_cents
    # Only clearing A keeps B unchanged and books the previewed total.
    _campaign2, row_a2, row_b2, _u2, _m2, _mc2, order2 = _two_product_order(
        manager, client, "fourth-edit-b",
    )
    edit_url2 = reverse("orders_admin:order_edit", kwargs={"order_id": order2.pk})
    preview2 = client.post(edit_url2, {
        "action": "preview", "expected": order2.revision,
        f"qty_{row_a2.pk.hex}": "", f"qty_{row_b2.pk.hex}": "2",
        "reason": "Nur A entfernt",
    })
    assert preview2.status_code == HTTPStatus.OK
    assert preview2.context["preview"]["total_cents"] == 2 * 700
    saved2 = client.post(edit_url2, {
        "action": "save", "expected": order2.revision,
        f"qty_{row_a2.pk.hex}": "", f"qty_{row_b2.pk.hex}": "2",
        "reason": "Nur A entfernt", "preview_token": preview2.context["preview_token"],
    })
    assert saved2.status_code == HTTPStatus.FOUND
    order2.refresh_from_db()
    assert order2.total_cents == 2 * 700
    assert apply_effective_quantities([
        order2.items.get(campaign_product=row_a2),
    ])[0].effective_quantity == 0
    # Adding a new position through the same preview/token/write path.
    add_user, add_member, add_client = make_member("fourth-edit-add")
    order3 = services.create_own_order(
        request_for(add_user, add_client), campaign.pk, {str(row_a.pk): 2},
        submission_id=uuid4(),
    )
    edit_url3 = reverse("orders_admin:order_edit", kwargs={"order_id": order3.pk})
    preview3 = client.post(edit_url3, {
        "action": "preview", "expected": order3.revision,
        f"qty_{row_a.pk.hex}": "2", f"qty_{row_b.pk.hex}": "3",
        "reason": "B hinzugefügt",
    })
    assert preview3.status_code == HTTPStatus.OK
    assert preview3.context["preview"]["total_cents"] == 2 * 500 + 3 * 700
    saved3 = client.post(edit_url3, {
        "action": "save", "expected": order3.revision,
        f"qty_{row_a.pk.hex}": "2", f"qty_{row_b.pk.hex}": "3",
        "reason": "B hinzugefügt", "preview_token": preview3.context["preview_token"],
    })
    assert saved3.status_code == HTTPStatus.FOUND
    order3.refresh_from_db()
    assert order3.total_cents == 2 * 500 + 3 * 700
    item_b3 = order3.items.get(campaign_product=row_b)
    assert item_b3.quantity == 0
    assert apply_effective_quantities([item_b3])[0].effective_quantity == 3
    assert order3.items.get(campaign_product=row_a).quantity == 2
    # Member HTTP flow clears A and increases B in one POST.
    _campaign4, row_a4, row_b4, user4, _m4, client4, order4 = _two_product_order(
        manager, client, "fourth-edit-d",
    )
    member_url = reverse("orders:order_edit", kwargs={"order_id": order4.pk})
    member_preview = client4.post(member_url, {
        "action": "preview", "expected": order4.revision,
        f"qty_{row_a4.pk.hex}": "", f"qty_{row_b4.pk.hex}": "3",
        "reason": "Mitglied entfernt A",
    })
    assert member_preview.status_code == HTTPStatus.OK, member_preview.content.decode()
    assert member_preview.context["preview"]["total_cents"] == 3 * 700
    member_saved = client4.post(member_url, {
        "action": "save", "expected": order4.revision,
        f"qty_{row_a4.pk.hex}": "", f"qty_{row_b4.pk.hex}": "3",
        "reason": "Mitglied entfernt A",
        "preview_token": member_preview.context["preview_token"],
    })
    assert member_saved.status_code == HTTPStatus.FOUND
    order4.refresh_from_db()
    assert order4.total_cents == 3 * 700
    assert balances.liability(order4.payment_receivable) == 3 * 700
    # A preview token is bound to the normalized result.
    stale = client.post(edit_url, {
        "action": "save", "expected": order.revision,
        f"qty_{row_a.pk.hex}": "0", f"qty_{row_b.pk.hex}": "4",
        "reason": "Abweichend", "preview_token": token,
    })
    assert stale.status_code == HTTPStatus.BAD_REQUEST
    order.refresh_from_db()
    assert order.total_cents == 3 * 700
    assert integrity.scan() == {}
    assert campaign and member and member_client and member_user and add_member
    assert row_a2 and row_b2 and row_a4 and row_b4 and user4 and _two_product_order

def test_invoice_separates_original_corrections_credits_cancellation_and_ledger(local_cms):
    manager, client, admin_request = _admin("orders-fourth-invoice")
    # Unpaid.
    _c, row, member_user, member, member_client, unpaid = _fixed_order(
        manager, client, "orders-fourth-invoice-unpaid", quantity=2, price=500,
    )
    due = unpaid.due_on.strftime("%d.%m.%Y")
    invoice_url = reverse("orders:invoice", kwargs={"order_id": unpaid.pk})
    page = member_client.get(invoice_url)
    assert page.status_code == HTTPStatus.OK
    context = page.context
    assert context["status_key"] == "open" and context["status_label"] == "Offen / unbezahlt"
    assert context["outstanding_cents"] == 1000 and context["current_due_label"] == due
    assert context["original_total_cents"] == 1000 and context["total_cents"] == 1000
    assert "Offen / unbezahlt" in page.content.decode()
    # Partially paid.
    from payments import ledger

    payment = ledger.record_manual_payment(
        member=member, source="synthetic", reference="fourth-invoice-part",
        amount_cents=400, method="bank", reason="Teilzahlung", actor=manager,
    )
    ledger.allocate(
        payment=payment, receivable=unpaid.payment_receivable, source="synthetic",
        reference="fourth-invoice-part-alloc", amount_cents=400, reason="Teilzahlung",
        actor=manager,
    )
    partial_page = member_client.get(invoice_url)
    assert partial_page.status_code == HTTPStatus.OK
    assert partial_page.context["status_label"] == "Teilweise bezahlt"
    assert partial_page.context["assigned_cents"] == 400
    assert partial_page.context["outstanding_cents"] == 600
    assert "Teilweise bezahlt" in partial_page.content.decode()

    # Cancelled order keeps the original receipt, no due date is shown as currently due.
    _cc, _crow, _cu, _cm, cancelled_client, cancelled = _fixed_order(
        manager, client, "orders-fourth-invoice-cancelled", quantity=2, price=500,
    )
    services.cancel_offline_order(
        admin_request, cancelled.pk, cancelled.revision, "Storno",
    )
    cancelled_page = cancelled_client.get(
        reverse("orders:invoice", kwargs={"order_id": cancelled.pk}),
    )
    assert cancelled_page.status_code == HTTPStatus.OK
    cancelled_ctx = cancelled_page.context
    assert cancelled_ctx["status_key"] == "cancelled"
    assert cancelled_ctx["status_label"] == "Storniert"
    assert cancelled_ctx["document_label"] == "Stornierter Rechnungsbeleg"
    assert cancelled_ctx["original_total_cents"] == 1000
    assert cancelled_ctx["liability_cents"] == 0 and cancelled_ctx["outstanding_cents"] == 0
    assert "Keine Zahlungsfälligkeit" in cancelled_ctx["current_due_label"]
    assert cancelled_ctx["other_adjustment_cents"] == -1000
    cancelled_html = cancelled_page.content.decode()
    assert "Storniert" in cancelled_html and "Stornierter Rechnungsbeleg" in cancelled_html
    assert "10,00 €" in cancelled_html and "Keine Zahlungsfälligkeit (storniert)" in cancelled_html

    # Fully credited order.
    full_campaign, full_row, _fu, _fm, full_client, full_credit_order = _fixed_order(
        manager, client, "orders-fourth-invoice-full", quantity=2, price=500,
    )
    full_campaign = advance_to_fulfilling(admin_request, full_campaign)
    full_credit_order.refresh_from_db()
    _credit(admin_request, full_credit_order, {str(full_row.pk): 2}, reason="Voll gutgeschrieben")
    full_page = full_client.get(
        reverse("orders:invoice", kwargs={"order_id": full_credit_order.pk}),
    )
    assert full_page.status_code == HTTPStatus.OK
    full_ctx = full_page.context
    assert full_ctx["status_key"] == "credited"
    assert full_ctx["status_label"] == "Durch Gutschrift ausgeglichen"
    assert full_ctx["document_label"] == "Rechnungsbeleg (durch Gutschrift ausgeglichen)"
    assert full_ctx["liability_cents"] == 0 and full_ctx["outstanding_cents"] == 0
    assert full_ctx["credits_total_cents"] == 1000
    assert "Keine Zahlungsfälligkeit (durch Gutschrift ausgeglichen)" in full_ctx["current_due_label"]
    full_html = full_page.content.decode()
    assert "Durch Gutschrift ausgeglichen" in full_html
    assert "Gutschriften gesamt: -10,00 €" in full_html

    # Partially credited order remains payable with its due date.
    part_campaign, part_row, _pu, _pm, part_client, part_order = _fixed_order(
        manager, client, "orders-fourth-invoice-partcredit", quantity=2, price=500,
    )
    part_campaign = advance_to_fulfilling(admin_request, part_campaign)
    part_order.refresh_from_db()
    _credit(admin_request, part_order, {str(part_row.pk): 1}, reason="Teil gutgeschrieben")
    part_ctx = part_client.get(
        reverse("orders:invoice", kwargs={"order_id": part_order.pk}),
    ).context
    assert "Teilweise gutgeschrieben" in part_ctx["status_label"]
    assert part_ctx["credits_total_cents"] == 500
    assert part_ctx["liability_cents"] == 500 and part_ctx["outstanding_cents"] == 500
    assert part_ctx["current_due_label"] == part_ctx["due_on_label"]

    # Corrected order: original receipt and amendments are separated.
    amended_campaign, row_a, row_b, _au, amended_member, amended_client, amended = _two_product_order(
        manager, client, "fourth-invoice-amend",
    )
    quantities = {str(row_a.pk): 2, str(row_b.pk): 3}
    services.update_offline_order(
        admin_request, amended.pk, amended.revision, quantities,
        reason="B erhöht",
        preview_token=amendment_preview_token(admin_request, amended, quantities, admin=True),
    )
    amended.refresh_from_db()
    amended_page = amended_client.get(
        reverse("orders:invoice", kwargs={"order_id": amended.pk}),
    )
    assert amended_page.status_code == HTTPStatus.OK
    amended_ctx = amended_page.context
    assert amended_ctx["original_total_cents"] == 2 * 500 + 2 * 700
    assert amended_ctx["total_cents"] == 2 * 500 + 3 * 700
    assert amended_ctx["amendments_delta_cents"] == 700
    assert amended_ctx["liability_cents"] == amended_ctx["total_cents"]
    assert amended_ctx["outstanding_cents"] == amended_ctx["total_cents"]
    assert [row["quantity"] for row in amended_ctx["original_items"]] == [2, 2]
    assert [row["quantity"] for row in amended_ctx["items"]] == [2, 3]
    assert len(amended_ctx["amendments"]) == 1
    amended_html = amended_page.content.decode()
    assert amended_html.index("Ursprungsbeleg") < amended_html.index("Korrekturen / Nachtrag")
    assert "24,00 €" in amended_html and "31,00 €" in amended_html
    assert "7,00 €" in amended_html and "B erhöht" in amended_html
    assert "unveränderlicher Stand zum Bestätigungszeitpunkt" in amended_html
    assert "Aktueller Bestellstand nach Korrekturen" in amended_html
    assert integrity.scan() == {}
    assert member_user and member and amended_member and amended_campaign

def test_invoice_hides_campaign_title_for_board_or_ineligible_member(local_cms):
    manager, client, admin_request = _admin("orders-fourth-invoice-scope")
    member_user, member, member_client = make_member("orders-fourth-board-member")
    board = make_campaign(
        manager, client, title="Geheime Vorstandskampagne", visibility="board",
        fixed_price_cents=500, max_quantity=10, suffix="-board-invoice",
    )
    board_row = CampaignProduct.objects.get(campaign=board)
    board_order = services.create_offline_order(
        admin_request, board.pk, member.pk, {str(board_row.pk): 1},
        reason="Vorstand", submission_id=uuid4(),
    )
    detail = member_client.get(
        reverse("orders:order_detail", kwargs={"order_id": board_order.pk}),
    )
    assert detail.status_code == HTTPStatus.OK
    assert board.title not in detail.content.decode()
    invoice = member_client.get(
        reverse("orders:invoice", kwargs={"order_id": board_order.pk}),
    )
    assert invoice.status_code == HTTPStatus.OK
    invoice_html = invoice.content.decode()
    assert board.title not in invoice_html
    assert "Geschützte Kampagne" in invoice_html
    assert board_order.order_number in invoice_html and member.display_name in invoice_html
    admin_invoice = client.get(
        reverse("orders_admin:invoice", kwargs={"order_id": board_order.pk}),
    )
    assert admin_invoice.status_code == HTTPStatus.OK
    assert board.title in admin_invoice.content.decode()
    campaign_only, campaign_only_client = account(
        "orders-fourth-invoice-campaign-only", ORDERS_MANAGE,
        scope=("orders", str(board.pk)),
    )
    assert campaign_only_client.get(
        reverse("orders_admin:invoice", kwargs={"order_id": board_order.pk}),
    ).status_code == HTTPStatus.FORBIDDEN
    # Lost collective-order eligibility also hides campaign metadata for members.
    visible_campaign = make_campaign(
        manager, client, title="Sichtbare Kampagne vorher", fixed_price_cents=500,
        max_quantity=10, suffix="-eligible-invoice",
    )
    visible_row = CampaignProduct.objects.get(campaign=visible_campaign)
    order = services.create_own_order(
        request_for(member_user, member_client), visible_campaign.pk,
        {str(visible_row.pk): 1}, submission_id=uuid4(),
    )
    assert "Sichtbare Kampagne vorher" in member_client.get(
        reverse("orders:invoice", kwargs={"order_id": order.pk}),
    ).content.decode()
    member.rights_suspended = True
    member.save(update_fields=["rights_suspended"])
    hidden_invoice = member_client.get(
        reverse("orders:invoice", kwargs={"order_id": order.pk}),
    )
    assert hidden_invoice.status_code == HTTPStatus.OK
    hidden_html = hidden_invoice.content.decode()
    assert "Sichtbare Kampagne vorher" not in hidden_html
    assert "Geschützte Kampagne" in hidden_html
    assert order.order_number in hidden_html
    assert client.get(
        reverse("orders_admin:invoice", kwargs={"order_id": order.pk}),
    ).status_code == HTTPStatus.OK
    assert campaign_only and member_user and board_order and integrity.scan() == {}


def test_mfa_freshness_is_enforced_for_finalization_admin_correction_and_cancel(local_cms):
    manager, client, _admin_request = _admin("orders-fourth-mfa")
    # Finalization (new receivables).
    variable = make_campaign(
        manager, client, title="MFA Finalisierung", price_mode="variable",
        tiers=((1, 1000),), max_quantity=20,
    )
    user, member, member_client = make_member("orders-fourth-mfa-member")
    row = CampaignProduct.objects.get(campaign=variable)
    services.create_own_order(
        request_for(user, member_client), variable.pk, {str(row.pk): 2},
        submission_id=uuid4(),
        preview_token=order_preview_token(variable, member, {str(row.pk): 2}),
    )
    variable.refresh_from_db()
    services.close_campaign(request_for(manager, client), variable.pk, variable.revision)
    variable.refresh_from_db()
    fixed_now = timezone.now()
    token = finalization_preview_token(request_for(manager, client), variable)
    for age in (mfa.RECENT_SECONDS, mfa.RECENT_SECONDS + 1):
        _set_mfa_age(client, age, fixed_now)
        with patch("accounts.mfa.timezone.now", return_value=fixed_now):
            with pytest.raises(PermissionDenied):
                services.finalize_campaign_prices(
                    request_for(manager, client), variable.pk, variable.revision,
                    preview_token=token,
                )
        variable.refresh_from_db()
        row.refresh_from_db()
        assert variable.prices_finalized_at is None
        assert row.final_unit_price_cents is None and row.final_total_quantity is None
        assert not OrderAudit.objects.filter(
            campaign=variable, action__in={"campaign_prices_finalized", "order_confirmed"},
        ).exists()
        assert not variable.orders.first().payment_receivable_id
    _set_mfa_age(client, mfa.RECENT_SECONDS - 1, fixed_now)
    with patch("accounts.mfa.timezone.now", return_value=fixed_now):
        services.finalize_campaign_prices(
            request_for(manager, client), variable.pk, variable.revision,
            preview_token=token,
        )
    variable.refresh_from_db()
    assert variable.prices_finalized_at is not None

    # Admin confirmed correction (receivable delta).
    campaign, order_row, _u, _m, _mc, order = _fixed_order(
        manager, client, "orders-fourth-mfa-correct", quantity=2, price=500,
    )
    order.refresh_from_db()
    quantities = {str(order_row.pk): 3}
    correction_token = amendment_preview_token(
        request_for(manager, client), order, quantities, admin=True,
    )
    for age in (mfa.RECENT_SECONDS, mfa.RECENT_SECONDS + 1):
        _set_mfa_age(client, age, fixed_now)
        with patch("accounts.mfa.timezone.now", return_value=fixed_now):
            with pytest.raises(PermissionDenied):
                services.update_offline_order(
                    request_for(manager, client), order.pk, order.revision, quantities,
                    reason="MFA Korrektur", preview_token=correction_token,
                )
        order.refresh_from_db()
        assert order.total_cents == 1000 and order.revision == 0
        assert not OrderAmendment.objects.filter(order=order).exists()
        assert not OrderItemCorrection.objects.filter(order_item__order=order).exists()
        assert not ReceivableAdjustment.objects.filter(
            receivable=order.payment_receivable, source="orders:amend",
        ).exists()
        assert not OrderAudit.objects.filter(order=order, action="order_amended").exists()
    _set_mfa_age(client, mfa.RECENT_SECONDS - 1, fixed_now)
    with patch("accounts.mfa.timezone.now", return_value=fixed_now):
        services.update_offline_order(
            request_for(manager, client), order.pk, order.revision, quantities,
            reason="MFA Korrektur", preview_token=correction_token,
        )
    order.refresh_from_db()
    assert order.total_cents == 1500
    assert OrderAmendment.objects.filter(order=order).exists()

    # Admin confirmed cancellation (cancel adjustment).
    cancel_campaign, cancel_row, _cu, _cm, _cmc, cancel_order = _fixed_order(
        manager, client, "orders-fourth-mfa-cancel", quantity=2, price=500,
    )
    for age in (mfa.RECENT_SECONDS, mfa.RECENT_SECONDS + 1):
        _set_mfa_age(client, age, fixed_now)
        with patch("accounts.mfa.timezone.now", return_value=fixed_now):
            with pytest.raises(PermissionDenied):
                services.cancel_offline_order(
                    request_for(manager, client), cancel_order.pk, cancel_order.revision,
                    "MFA Storno",
                )
        cancel_order.refresh_from_db()
        assert cancel_order.status == "confirmed"
        assert not ReceivableAdjustment.objects.filter(
            receivable=cancel_order.payment_receivable, source="orders:cancel",
        ).exists()
        assert not OrderAudit.objects.filter(order=cancel_order, action="order_cancelled").exists()
    _set_mfa_age(client, mfa.RECENT_SECONDS - 1, fixed_now)
    with patch("accounts.mfa.timezone.now", return_value=fixed_now):
        services.cancel_offline_order(
            request_for(manager, client), cancel_order.pk, cancel_order.revision, "MFA Storno",
        )
    cancel_order.refresh_from_db()
    assert cancel_order.status == "cancelled"
    assert ReceivableAdjustment.objects.filter(
        receivable=cancel_order.payment_receivable, source="orders:cancel",
    ).exists()
    assert row and campaign and cancel_campaign and cancel_row and order_row
    assert _u and _m and _mc and _cu and _cm and _cmc and integrity.scan() == {}


def test_pickup_ready_is_blocked_without_open_pickup_and_notice_uses_shortfall_reason(local_cms):
    manager, client, admin_request = _admin("orders-fourth-pickup")
    campaign, row, _u, _m, _mc, order = _fixed_order(
        manager, client, "orders-fourth-pickup-member", quantity=2, price=500,
    )
    campaign = advance_to_fulfilling(admin_request, campaign)
    order.refresh_from_db()
    _credit(admin_request, order, {str(row.pk): 2}, reason="Voll gutgeschrieben")
    order.refresh_from_db()
    with pytest.raises(ValidationError, match="abholbar"):
        services.mark_pickup_ready(admin_request, order.pk, order.revision)
    order.refresh_from_db()
    assert order.status == "confirmed" and order.pickup_status == "not_ready"
    assert not OrderNotice.objects.filter(order=order).exists()
    detail = client.get(reverse("orders_admin:order_detail", kwargs={"order_id": order.pk}))
    assert detail.status_code == HTTPStatus.OK
    assert "Abholbereit markieren" not in detail.content.decode()

    # A ready order with a stored notice: final shortfall completion uses its own reason.
    _c2, row2, _u2, _m2, _mc2, order2 = _fixed_order(
        manager, client, "orders-fourth-pickup-member2", quantity=2, price=500,
    )
    _c2 = advance_to_fulfilling(admin_request, _c2)
    order2.refresh_from_db()
    services.mark_pickup_ready(admin_request, order2.pk, order2.revision)
    order2.refresh_from_db()
    assert order2.pickup_status == "ready"
    assert OrderNotice.objects.filter(order=order2).exists()
    _credit(admin_request, order2, {str(row2.pk): 2}, reason="Voll gutgeschrieben")
    order2.refresh_from_db()
    services.mark_collected(admin_request, order2.pk, order2.revision, note="Fehlmenge")
    order2.refresh_from_db()
    assert order2.status == "fulfilled" and order2.pickup_status == "shortfall"
    notice = OrderNotice.objects.get(order=order2)
    assert notice.state == "done"
    assert notice.close_reason == "shortfall"
    assert notice.note == "Fehlmenge ausgeglichen"
    notice_audit = OrderAudit.objects.get(order=order2, action="order_pickup_notice_closed")
    assert notice_audit.details["reason"] == "shortfall"
    assert notice_audit.details["reason_label"] == "Fehlmenge ausgeglichen"
    order_audit = OrderAudit.objects.get(order=order2, action="order_shortfall_settled")
    assert order_audit.details["completion_reason"] == "shortfall"
    assert row and integrity.scan() == {}


def test_amendment_header_delta_and_adjustment_link_are_checked(local_cms):
    manager, client, _admin_request = _admin("orders-fourth-amendment-db")
    _ca, row_a, _ua, _ma, _mca, order_a = _fixed_order(
        manager, client, "orders-fourth-amendment-a", quantity=4, price=500,
    )
    _cb, _row_b, _ub, _mb, _mcb, order_b = _fixed_order(
        manager, client, "orders-fourth-amendment-b", quantity=2, price=500,
    )
    _cx, _row_x, _ux, _mx, _mcx, order_x = _fixed_order(
        manager, client, "orders-fourth-amendment-x", quantity=4, price=500,
    )
    item_x = order_x.items.get()
    header_adjustment = ReceivableAdjustment.objects.create(
        receivable=order_x.payment_receivable, source="fourth-test", reference="header-1000",
        delta_cents=1000, reason="Kopfdelta", actor=manager,
    )
    # Header delta must equal the sum of correction deltas (model path).
    with pytest.raises(ValueError, match="Gesamtdelta"):
        with transaction.atomic():
            amendment = OrderAmendment.objects.create(
                order=order_x, actor=manager, source="verwaltung", reason="Falsche Summe",
                total_before_cents=order_x.total_cents,
                total_after_cents=order_x.total_cents + 1000, delta_cents=1000,
                adjustment=header_adjustment,
            )
            wrong_sum = OrderItemCorrection(
                amendment=amendment, order_item=item_x, quantity_delta=1,
                before_quantity=4, after_quantity=5, unit_price_cents=500,
                amount_delta_cents=500,
            )
            wrong_sum.save()
    # Foreign fee receivable adjustment is rejected by model and bulk path.
    foreign_adjustment = ReceivableAdjustment.objects.create(
        receivable=order_b.payment_receivable, source="fourth-test", reference="foreign",
        delta_cents=100, reason="Fremd", actor=manager,
    )
    with pytest.raises(ValueError, match="Forderungskorrektur"):
        with transaction.atomic():
            OrderAmendment.objects.create(
                order=order_a, actor=manager, source="verwaltung", reason="Fremde Forderung",
                total_before_cents=order_a.total_cents,
                total_after_cents=order_a.total_cents + 500, delta_cents=500,
                adjustment=foreign_adjustment,
            )
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            OrderAmendment.objects.bulk_create([OrderAmendment(
                order=order_a, actor=manager, source="verwaltung", reason="Fremde Forderung",
                total_before_cents=order_a.total_cents,
                total_after_cents=order_a.total_cents + 500, delta_cents=500,
                adjustment=foreign_adjustment,
            )])
    # Database deferred trigger rejects a persisted header/correction sum mismatch.
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            bad = OrderAmendment.objects.create(
                order=order_x, actor=manager, source="verwaltung", reason="DB falsche Summe",
                total_before_cents=order_x.total_cents,
                total_after_cents=order_x.total_cents + 1000, delta_cents=1000,
                adjustment=header_adjustment,
            )
            with allow_pending_amendment(bad.pk):
                OrderItemCorrection.objects.create(
                    amendment=bad, order_item=item_x, quantity_delta=1,
                    before_quantity=4, after_quantity=5, unit_price_cents=500,
                    amount_delta_cents=500,
                )
            with connection.cursor() as cursor:
                cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    # The rolled-back invalid header leaves no pending broken amendment.
    assert not OrderAmendment.objects.filter(order=order_x, reason="DB falsche Summe").exists()
    # A valid service amendment remains consistent and passes the deferred trigger.
    quantities = {str(row_a.pk): 5}
    services.update_offline_order(
        request_for(manager, client), order_a.pk, order_a.revision, quantities,
        reason="Gültige Korrektur",
        preview_token=amendment_preview_token(
            request_for(manager, client), order_a, quantities, admin=True,
        ),
    )
    assert OrderAmendment.objects.filter(order=order_a).count() == 1
    assert integrity.scan() == {}
    assert _ca and _ua and _ma and _mca and _cb and _ub and _mb and _mcb


def test_shortfall_credit_legacy_flag_and_new_proof_constraints(local_cms):
    manager, client, _admin_request = _admin("orders-fourth-credit-legacy")
    campaign, row, _u, _m, _mc, order = _fixed_order(
        manager, client, "orders-fourth-credit-legacy-member", quantity=2, price=500,
    )
    adjustment = ReceivableAdjustment.objects.create(
        receivable=order.payment_receivable, source="fourth-legacy", reference="legacy",
        delta_cents=-100, reason="Alt", actor=manager,
    )
    legacy = OrderShortfallCredit.objects.create(
        order=order, submission_id=uuid4(), reason="Altgutschrift", actor=manager,
        positions=[], total_cents=100, short_delivery_reference="",
        final_short_delivery_confirmed=False, legacy_without_evidence=True,
        payment_receivable=order.payment_receivable, adjustment=adjustment,
    )
    assert legacy.legacy_without_evidence is True
    assert legacy.final_short_delivery_confirmed is False
    assert legacy.short_delivery_reference == ""
    with pytest.raises(ValueError, match="Altgutschrift"):
        OrderShortfallCredit(
            order=order, submission_id=uuid4(), reason="Alt falsch", actor=manager,
            positions=[], total_cents=100, short_delivery_reference="LS",
            final_short_delivery_confirmed=True, legacy_without_evidence=True,
            payment_receivable=order.payment_receivable, adjustment=adjustment,
        ).save()
    with pytest.raises(ValueError, match="bestätigt"):
        OrderShortfallCredit(
            order=order, submission_id=uuid4(), reason="Neu ohne Nachweis", actor=manager,
            positions=[], total_cents=100, short_delivery_reference="",
            final_short_delivery_confirmed=False, legacy_without_evidence=False,
            payment_receivable=order.payment_receivable, adjustment=adjustment,
        ).save()
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            OrderShortfallCredit.objects.bulk_create([OrderShortfallCredit(
                order=order, submission_id=uuid4(), reason="DB ohne Nachweis", actor=manager,
                positions=[], total_cents=100, short_delivery_reference="",
                final_short_delivery_confirmed=False, legacy_without_evidence=False,
                payment_receivable=order.payment_receivable, adjustment=adjustment,
            )])
    # New service credits carry explicit proof and never legacy flags.
    campaign = advance_to_fulfilling(request_for(manager, client), campaign)
    order.refresh_from_db()
    credit = _credit(
        request_for(manager, client), order, {str(row.pk): 1},
        reason="Neu mit Nachweis", reference="Lieferschein 44",
    )
    assert credit.legacy_without_evidence is False
    assert credit.final_short_delivery_confirmed is True
    assert credit.short_delivery_reference == "Lieferschein 44"
    assert row


def test_full_finalization_preview_pages_csv_and_shared_digest(local_cms):
    manager, client, admin_request = _admin("orders-fourth-full-preview")
    _, _, _, product = make_catalog(manager, client, suffix="-full-preview")
    campaign = make_campaign(
        manager, client, title="Vollvorschau", product=product, price_mode="variable",
        tiers=((1, 1000),), max_quantity=10, suffix="-full-preview",
    )
    row = CampaignProduct.objects.get(campaign=campaign)
    orders = []
    for index in range(5):
        user, member, member_client = make_member(f"orders-fourth-full-preview-{index}")
        orders.append(services.create_own_order(
            request_for(user, member_client), campaign.pk, {str(row.pk): 1},
            submission_id=uuid4(),
            preview_token=order_preview_token(campaign, member, {str(row.pk): 1}),
        ))
    campaign.refresh_from_db()
    services.close_campaign(admin_request, campaign.pk, campaign.revision)
    campaign.refresh_from_db()
    with patch.object(services, "FINALIZATION_PREVIEW_ORDER_LIMIT", 2):
        summary = services.finalize_campaign_preview(
            admin_request, campaign.pk, campaign.revision,
        )
        assert summary["orders_total_count"] == 5
        assert len(summary["orders"]) == 2
        assert summary["orders_truncated"] is True
        assert summary["orders_page_count"] == 3
        page1 = services.finalization_preview_page(
            admin_request, campaign.pk, campaign.revision, page=1,
        )
        page2 = services.finalization_preview_page(
            admin_request, campaign.pk, campaign.revision, page=2,
        )
        page3 = services.finalization_preview_page(
            admin_request, campaign.pk, campaign.revision, page=3,
        )
        assert summary["snapshot"] == page1["snapshot"] == page2["snapshot"] == page3["snapshot"]
        seen = [
            row["order_number"]
            for page in (page1, page2, page3)
            for row in page["orders"]
        ]
        assert len(seen) == 5 and set(seen) == {order.order_number for order in orders}
        csv_data = services.finalization_preview_csv(
            admin_request, campaign.pk, campaign.revision,
        )
        assert csv_data["snapshot"] == summary["snapshot"]
        csv_text = csv_data["csv_content"].decode("utf-8-sig")
        assert all(order.order_number in csv_text for order in orders)
        assert csv_data["preview_token"]
    # HTTP full preview pages, CSV headers and no RoleControl lock in GET.
    preview_url = reverse(
        "orders_admin:campaign_finalization_preview", kwargs={"campaign_id": campaign.pk},
    )
    with patch(
        "accounts.role_admin.lock_control",
        side_effect=AssertionError("GET preview must not lock RoleControl"),
    ), CaptureQueriesContext(connection) as captured:
        first = client.get(preview_url, {"expected": campaign.revision})
        second = client.get(preview_url, {"expected": campaign.revision, "page": 2})
        third = client.get(preview_url, {"expected": campaign.revision, "page": 3})
    assert first.status_code == HTTPStatus.OK
    assert second.status_code == HTTPStatus.OK
    assert third.status_code == HTTPStatus.OK
    assert not any("FOR UPDATE" in query["sql"].upper() for query in captured)
    html_all = "".join(response.content.decode() for response in (first, second, third))
    assert all(order.order_number in html_all for order in orders)
    assert first.context["snapshot"]["orders_digest"]
    csv_response = client.get(preview_url, {
        "expected": campaign.revision, "format": "csv",
    })
    assert csv_response.status_code == HTTPStatus.OK
    assert csv_response["X-Finalization-Digest"] == first.context["snapshot"]["orders_digest"]
    csv_http = csv_response.content.decode("utf-8-sig")
    assert all(order.order_number in csv_http for order in orders)
    # Token from the full preview page finalizes all five orders.
    token = second.context["preview_token"]
    services.finalize_campaign_prices(
        admin_request, campaign.pk, campaign.revision, preview_token=token,
    )
    assert Order.objects.filter(campaign=campaign, status="confirmed").count() == 5
    assert integrity.scan() == {}
    assert campaign and orders
