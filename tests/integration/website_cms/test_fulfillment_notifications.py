"""PostgreSQL integration tests for pickup-ready notifications and outbox semantics (#65)."""
from datetime import timedelta
from http import HTTPStatus
from io import StringIO
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from accounts.models import DirectPermissionGrant
from accounts.permissions import PermissionCode
from fulfillment import notifications as fulfillment_notifications
from fulfillment import selectors, services
from fulfillment.models import OrderNotice
from notifications import outbox
from notifications.models import OutboxMessage, RestoreQuarantine
from orders import services as order_services
from orders.models import CampaignProduct, Order

from .fulfillment_helpers import (
    mark_ready,
    new_product,
    place_order,
    request_for,
    setup_manager,
    verify_email,
)
from .helpers import account
from .orders_helpers import MEMBERS_READ, ORDERS_MANAGE, make_member

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]


def _ready_scenario(local_cms, name, *, verified=True):
    manager, client, request = setup_manager(f"{name}-manager")
    _, _, _, product = new_product(manager, client, label=f"{name}-produkt")
    # The campaign can remain open; a fixed-price order is already confirmed.
    campaign = make_ready_campaign(manager, client, f"{name}-kampagne", product)
    row = CampaignProduct.objects.get(campaign=campaign, product=product)
    user, member, member_client = make_member(f"{name}-member")
    if verified:
        verify_email(user)
    order = place_order(user, member_client, campaign, {str(row.pk): 2})
    mark_ready(manager, client, order)
    order.refresh_from_db()
    return {
        "manager": manager, "client": client, "request": request,
        "user": user, "member": member, "member_client": member_client,
        "campaign": campaign, "order": order,
    }


def make_ready_campaign(manager, client, title, product):
    from .fulfillment_helpers import make_supplier_campaign

    return make_supplier_campaign(
        manager, client, title=title,
        products=[{"product": product, "price": 500, "max_quantity": 20}],
    )


def test_verified_member_receives_one_durable_pickup_ready_mail_with_canonical_link(
    local_cms, mailoutbox,
):
    ctx = _ready_scenario(local_cms, "mail-ok", verified=True)
    manager, client, order = ctx["manager"], ctx["client"], ctx["order"]
    notice = OrderNotice.objects.get(order=order)
    assert notice.kind == "pickup_ready" and notice.recipient_kind == "member"
    assert notice.mail_event is not None and notice.state == "pending"
    job = OutboxMessage.objects.get()
    assert job.pk == notice.mail_event and job.kind == "order_pickup_ready"
    payload = outbox.decode(job)
    assert payload["kind"] == "order_pickup_ready"
    assert payload["recipients"] == [ctx["user"].email]
    expected_path = reverse("orders:order_detail", kwargs={"order_id": order.pk})
    assert payload["context"] == {"path": expected_path, "order_number": order.order_number}
    assert outbox.delivery_allowed(job, payload)
    # Ready notification is not a manual task and is unique per order.
    assert not selectors.manual_order_notices().filter(pk=notice.pk).exists()
    assert selectors.manual_order_notices().count() == 0
    assert fulfillment_notifications.notify_pickup_ready(order, manager, None).pk == notice.pk
    assert OrderNotice.objects.filter(order=order).count() == 1
    assert OutboxMessage.objects.count() == 1
    # The existing global route marks ready only once.
    with pytest.raises(ValidationError, match="abholbereit"):
        order_services.mark_pickup_ready(
            request_for(manager, client), order.pk, order.revision,
        )
    assert mailoutbox == []
    counts = outbox.run_batch()
    assert counts == {"sent": 1}
    assert len(mailoutbox) == 1
    message = mailoutbox[0]
    assert message.to == [ctx["user"].email]
    assert message.subject == "Deine Bestellung ist abholbereit – Imkerverein"
    html = message.alternatives[0][0] if message.alternatives else ""
    text = message.body
    canonical = f"https://testserver{expected_path}"
    assert canonical in html and canonical in text
    assert order.order_number in html and order.order_number in text
    assert ctx["member"].contact_email not in message.bcc
    # Sent mail is no manual task; other members receive nothing or foreign data.
    assert selectors.manual_order_notices().count() == 0
    other_user, _, other_client = make_member("mail-ok-foreign")
    assert other_client.get(expected_path).status_code == HTTPStatus.FORBIDDEN
    assert other_user.email not in message.to
    # Terminal retention keeps mail state after outbox purge.
    OutboxMessage.objects.filter(pk=job.pk).update(updated_at=timezone.now() - timedelta(days=31))
    outbox.maintain()
    assert not OutboxMessage.objects.exists()
    notice.refresh_from_db()
    assert notice.mail_state == "sent"
    assert selectors.notice_status(selectors.notice_for_order(order))["key"] == "sent"


def test_worker_command_processes_pickup_ready_mail_and_reports_status(local_cms, mailoutbox):
    _ready_scenario(local_cms, "worker-mail", verified=True)
    output = StringIO()
    call_command("mail_outbox", stdout=output)
    assert "sent=1" in output.getvalue()
    assert len(mailoutbox) == 1
    assert mailoutbox[0].subject == "Deine Bestellung ist abholbereit – Imkerverein"
    status = StringIO()
    call_command("mail_outbox", "--status", stdout=status)
    assert "sent: 1" in status.getvalue()


def test_delivery_allowed_revalidates_recipient_order_and_state(local_cms):
    ctx = _ready_scenario(local_cms, "delivery-check", verified=True)
    order = ctx["order"]
    job = OutboxMessage.objects.get()
    payload = outbox.decode(job)
    assert outbox.delivery_allowed(job, payload)
    assert not outbox.delivery_allowed(job, {**payload, "recipients": ["fremd@example.invalid"]})
    assert not outbox.delivery_allowed(job, {**payload, "context": {"path": "/fremd/", "order_number": "X"}})
    assert not outbox.delivery_allowed(job, {**payload, "order_id": str(uuid4())})
    assert not outbox.delivery_allowed(job, {**payload, "event": str(uuid4())})
    assert not outbox.delivery_allowed(job, {**payload, "reply_to": ["x@example.invalid"]})
    # Order no longer ready: delivery is cancelled with a visible terminal state.
    order_services.cancel_offline_order(
        request_for(ctx["manager"], ctx["client"]), order.pk, order.revision, "Vor Versand storniert",
    )
    assert not outbox.delivery_allowed(job, payload)
    job.refresh_from_db()
    assert job.state == "cancelled" and job.error_code == "order_cancelled"
    assert not job.encrypted_payload and job.lease_until is None and job.lease_token is None
    notice = OrderNotice.objects.get(order=order)
    assert notice.state == "done" and notice.mail_state == "cancelled"
    assert notice.mail_error == "order_cancelled" and notice.note == "Bestellung storniert"
    assert outbox.run_batch() == {}
    assert not selectors.manual_order_notices().filter(order=order).exists()
    detail = ctx["client"].get(reverse("orders_admin:order_detail", kwargs={"order_id": order.pk}))
    assert detail.status_code == HTTPStatus.OK
    assert "Bestellung storniert – keine Abholmitteilung" in detail.content.decode()
    assert "Zur Abholmitteilung" not in detail.content.decode()
    # Address change after enqueue also blocks delivery.
    ctx2 = _ready_scenario(local_cms, "delivery-address", verified=True)
    job2 = OutboxMessage.objects.get(pk=OrderNotice.objects.get(order=ctx2["order"]).mail_event)
    payload2 = outbox.decode(job2)
    assert outbox.delivery_allowed(job2, payload2)
    ctx2["member"].contact_email = "changed@example.invalid"
    ctx2["member"].save(update_fields=["contact_email"])
    assert not outbox.delivery_allowed(job2, payload2)


def test_manual_task_fallback_for_unverified_member_and_completion(local_cms):
    ctx = _ready_scenario(local_cms, "fallback-unverified", verified=False)
    manager, client, order = ctx["manager"], ctx["client"], ctx["order"]
    notice = OrderNotice.objects.get(order=order)
    assert notice.mail_event is None and notice.recipient_kind == "manager"
    assert OutboxMessage.objects.count() == 0
    assert selectors.manual_order_notices().filter(pk=notice.pk).exists()
    url = reverse("fulfillment_admin:notice_list")
    page = client.get(url)
    assert page.status_code == HTTPStatus.OK
    assert order.order_number.encode() in page.content
    strict = Client(enforce_csrf_checks=True)
    strict.force_login(manager)
    post_data = {
        "notice": str(notice.pk), "expected": "0", "note": "Persönlich informiert", "confirm": "on",
    }
    assert strict.post(url, post_data).status_code == HTTPStatus.FORBIDDEN
    assert OrderNotice.objects.get(pk=notice.pk).state == "pending"
    assert client.post(url, {**post_data, "confirm": ""}).status_code == HTTPStatus.BAD_REQUEST
    assert client.post(url, {**post_data, "note": ""}).status_code == HTTPStatus.BAD_REQUEST
    assert client.post(url, {**post_data, "expected": "99"}).status_code == HTTPStatus.BAD_REQUEST
    completed = client.post(url, post_data)
    assert completed.status_code == HTTPStatus.FOUND
    notice.refresh_from_db()
    assert notice.state == "done" and notice.completed_by_id == manager.pk
    assert notice.revision == 1 and notice.note == "Persönlich informiert"
    assert order.audit_events.filter(action="order_pickup_notice_handled").exists()
    assert not selectors.manual_order_notices().exists()
    assert client.get(url).content.count(order.order_number.encode()) == 0


def test_manual_task_fallback_for_offline_member(local_cms):
    manager, client, _request = setup_manager("fallback-offline-manager")
    _, offline_member, _offline_client = make_member("fallback-offline", online=False)
    _, _, _, product = new_product(manager, client, label="fallback-offline-produkt")
    campaign = make_ready_campaign(manager, client, "Fallback Offline", product)
    row = CampaignProduct.objects.get(campaign=campaign, product=product)
    offline_order = order_services.create_offline_order(
        request_for(manager, client), campaign.pk, offline_member.pk,
        {str(row.pk): 1}, reason="Offline",
    )
    mark_ready(manager, client, offline_order)
    offline_notice = OrderNotice.objects.get(order=offline_order)
    assert offline_notice.mail_event is None and offline_notice.recipient_kind == "manager"
    assert OutboxMessage.objects.count() == 0
    assert selectors.manual_order_notices().filter(pk=offline_notice.pk).exists()


def _order_for_gate(manager, client, label):
    _, _, _, product = new_product(manager, client, label=f"{label}-produkt")
    campaign = make_ready_campaign(manager, client, label, product)
    row = CampaignProduct.objects.get(campaign=campaign, product=product)
    user, _, member_client = make_member(f"{label}-member")
    verify_email(user)
    return place_order(user, member_client, campaign, {str(row.pk): 1})


def test_manual_task_fallback_for_transport_and_queuefull(local_cms):
    manager, client, _request = setup_manager("fallback-gates-manager")
    order_transport = _order_for_gate(manager, client, "Fallback Transport")
    with patch("notifications.mail.transport_ready", return_value=False):
        mark_ready(manager, client, order_transport)
    notice_transport = OrderNotice.objects.get(order=order_transport)
    assert notice_transport.mail_event is None and notice_transport.recipient_kind == "manager"
    assert OutboxMessage.objects.count() == 0
    assert selectors.manual_order_notices().filter(pk=notice_transport.pk).exists()
    order_queue = _order_for_gate(manager, client, "Fallback Queue")
    with patch("notifications.outbox.MAX_QUEUE", 0):
        mark_ready(manager, client, order_queue)
    notice_queue = OrderNotice.objects.get(order=order_queue)
    assert notice_queue.mail_event is None and notice_queue.recipient_kind == "manager"
    assert OutboxMessage.objects.count() == 0
    assert selectors.manual_order_notices().filter(pk=notice_queue.pk).exists()


def test_manual_task_fallback_for_restore_fence(local_cms):
    manager, client, _request = setup_manager("fallback-restore-manager")
    order = _order_for_gate(manager, client, "Fallback Restore")
    outbox.quarantine_restored()
    try:
        assert outbox.restore_quarantine_active()
        mark_ready(manager, client, order)
        notice = OrderNotice.objects.get(order=order)
        assert notice.mail_event is None and notice.recipient_kind == "manager"
        assert OutboxMessage.objects.count() == 0
    finally:
        RestoreQuarantine.objects.filter(pk=1).update(active=False)


def test_retry_dead_and_uncertain_terminal_rules(local_cms, mailoutbox):
    ctx = _ready_scenario(local_cms, "retry-dead", verified=True)
    order = ctx["order"]
    notice = OrderNotice.objects.get(order=order)
    job = OutboxMessage.objects.get(pk=notice.mail_event)
    OutboxMessage.objects.filter(pk=job.pk).update(
        state="dead", error_code="connect", attempts=4, encrypted_payload=job.encrypted_payload,
        lease_until=None, lease_token=None,
    )
    job.refresh_from_db()
    outbox.retry_dead(job.pk)
    job.refresh_from_db()
    assert job.state == "pending" and job.attempts == 0 and job.manual_retries == 1
    assert outbox.run_batch() == {"sent": 1}
    assert len(mailoutbox) == 1

    ctx2 = _ready_scenario(local_cms, "retry-uncertain", verified=True)
    manager2, client2, order2 = ctx2["manager"], ctx2["client"], ctx2["order"]
    notice2 = OrderNotice.objects.get(order=order2)
    job2 = OutboxMessage.objects.get(pk=notice2.mail_event)
    OutboxMessage.objects.filter(pk=job2.pk).update(
        state="uncertain", error_code="send_unknown", encrypted_payload="",
        lease_until=None, lease_token=None,
    )
    with pytest.raises(ValidationError, match="nicht sicher wiederholbar"):
        outbox.retry_dead(job2.pk)
    assert selectors.manual_order_notices().filter(pk=notice2.pk).exists()
    assert selectors.notice_status(selectors.notice_for_order(order2))["key"] == "uncertain"
    assert selectors.notice_status(selectors.notice_for_order(order2))["actionable"] is True
    completed = services.complete_manual_notice(
        request_for(manager2, client2), notice2.pk, notice2.revision, "Telefonisch informiert",
    )
    assert completed.state == "done"
    notice2.refresh_from_db()
    assert notice2.mail_state == ""
    with pytest.raises(ValidationError, match="nicht mehr offen"):
        services.complete_manual_notice(
            request_for(manager2, client2), notice2.pk, notice2.revision,
            "Bereits erledigt",
        )


def test_manual_completion_cancels_dead_and_expired_jobs(local_cms):
    ctx3 = _ready_scenario(local_cms, "retry-active", verified=True)
    manager3, client3, order3 = ctx3["manager"], ctx3["client"], ctx3["order"]
    notice3 = OrderNotice.objects.get(order=order3)
    with pytest.raises(ValidationError, match="nicht mehr offen"):
        services.complete_manual_notice(
            request_for(manager3, client3), notice3.pk, notice3.revision, "Noch aktiv",
        )
    job3 = OutboxMessage.objects.get(pk=notice3.mail_event)
    OutboxMessage.objects.filter(pk=job3.pk).update(
        state="dead", error_code="connect", attempts=4,
        lease_until=None, lease_token=None,
    )
    assert selectors.manual_order_notices().filter(pk=notice3.pk).exists()
    services.complete_manual_notice(
        request_for(manager3, client3), notice3.pk, notice3.revision, "Manuell übergeben",
    )
    job3.refresh_from_db()
    assert job3.state == "cancelled" and job3.error_code == "manual_delivery"
    assert job3.encrypted_payload == ""
    notice3.refresh_from_db()
    assert notice3.state == "done" and notice3.mail_state == "cancelled"
    assert outbox.run_batch() == {}

    ctx4 = _ready_scenario(local_cms, "retry-expired", verified=True)
    manager4, client4, order4 = ctx4["manager"], ctx4["client"], ctx4["order"]
    notice4 = OrderNotice.objects.get(order=order4)
    job4 = OutboxMessage.objects.get(pk=notice4.mail_event)
    OutboxMessage.objects.filter(pk=job4.pk).update(expires_at=timezone.now() - timedelta(minutes=1))
    assert selectors.manual_order_notices().filter(pk=notice4.pk).exists()
    services.complete_manual_notice(
        request_for(manager4, client4), notice4.pk, notice4.revision, "Vor Ablauf informiert",
    )
    job4.refresh_from_db()
    assert job4.state == "cancelled" and job4.error_code == "manual_delivery"
    assert Order.objects.filter(pk=order4.pk, status="confirmed", pickup_status="ready").exists()


def test_notice_list_scope_member_scope_mfa_and_foreign_denial(local_cms):
    ctx = _ready_scenario(local_cms, "notice-scope", verified=False)
    manager, client, order = ctx["manager"], ctx["client"], ctx["order"]
    notice = OrderNotice.objects.get(order=order)
    url = reverse("fulfillment_admin:notice_list")
    # Anonymous, member and finance-only accounts are denied.
    assert Client().get(url).status_code == HTTPStatus.FORBIDDEN
    assert ctx["member_client"].get(url).status_code == HTTPStatus.FORBIDDEN
    _, finance_client = account("notice-scope-finance", PermissionCode.PAYMENTS_MANAGE)
    assert finance_client.get(url).status_code == HTTPStatus.FORBIDDEN
    # Campaign scope alone cannot list member-related notices.
    campaign_only, campaign_client = account(
        "notice-scope-campaign", ORDERS_MANAGE, scope=("orders", str(ctx["campaign"].pk)),
    )
    assert campaign_client.get(url).status_code == HTTPStatus.FORBIDDEN
    # Member scope alone cannot list notices either.
    _, member_only = account(
        "notice-scope-member-only-user", MEMBERS_READ, scope=("members", str(ctx["member"].pk)),
    )
    assert member_only.get(url).status_code == HTTPStatus.FORBIDDEN
    # Campaign + member scope sees only its order/member.
    scoped, scoped_client = account(
        "notice-scope-allowed", ORDERS_MANAGE, scope=("orders", str(ctx["campaign"].pk)),
    )
    grant = DirectPermissionGrant.objects.create(
        user=scoped, permission=MEMBERS_READ, scope_resource="members", scope_id=str(ctx["member"].pk),
    )
    page = scoped_client.get(url)
    assert page.status_code == HTTPStatus.OK
    assert order.order_number.encode() in page.content
    # Foreign order notice in another campaign/member is hidden and direct POST denied.
    other = _ready_scenario(local_cms, "notice-scope-foreign", verified=False)
    other_notice = OrderNotice.objects.get(order=other["order"])
    assert other["order"].order_number.encode() not in page.content
    with pytest.raises(PermissionDenied):
        services.complete_manual_notice(
            request_for(scoped, scoped_client), other_notice.pk, other_notice.revision,
            "Fremd",
        )
    # Revoked member scope applies fresh; MFA loss denies privileged access.
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    assert scoped_client.get(url).status_code == HTTPStatus.FORBIDDEN
    grant.revoked_at = None
    grant.save(update_fields=["revoked_at"])
    assert scoped_client.get(url).status_code == HTTPStatus.OK
    manager.mfa_device.delete()
    assert client.get(url).status_code == HTTPStatus.FORBIDDEN
    assert notice.state == "pending" and campaign_only is not None

def test_full_pickup_closes_pending_notice_job(local_cms):
    ctx_pending = _ready_scenario(local_cms, "full-close-pending", verified=True)
    manager, client, order = ctx_pending["manager"], ctx_pending["client"], ctx_pending["order"]
    notice = OrderNotice.objects.get(order=order)
    job = OutboxMessage.objects.get(pk=notice.mail_event)
    item = order.items.get()
    pending_status = selectors.notice_status(selectors.notice_for_order(order))
    assert pending_status["key"] == "pending" and pending_status["actionable"] is False
    assert not selectors.manual_order_notices().filter(order=order).exists()
    services.record_pickup(
        request_for(manager, client), order.pk, order.revision,
        {str(item.pk): item.quantity}, submission_id=uuid4(),
    )
    order.refresh_from_db()
    job.refresh_from_db()
    notice.refresh_from_db()
    assert order.status == "fulfilled" and order.pickup_status == "collected"
    assert job.state == "cancelled" and job.error_code == "pickup_completed"
    assert not job.encrypted_payload and job.lease_token is None and job.lease_until is None
    assert notice.state == "done" and notice.note == "Abholung abgeschlossen"
    assert notice.mail_state == "cancelled" and notice.mail_error == "pickup_completed"
    closed = order.audit_events.get(action="order_pickup_notice_closed")
    assert closed.details["reason"] == "pickup_completed"
    assert closed.details["job_state"] == "cancelled"
    assert not selectors.manual_order_notices().filter(order=order).exists()
    assert selectors.notice_status(selectors.notice_for_order(order))["actionable"] is False
    detail = client.get(reverse("orders_admin:order_detail", kwargs={"order_id": order.pk}))
    detail_html = detail.content.decode()
    assert "Abholung erfolgt – Mitteilung beendet" in detail_html
    assert "Zur Abholmitteilung" not in detail_html
    assert "Abholbelege (1)" in detail_html


def test_full_pickup_legacy_preserves_uncertain_job(local_cms):
    ctx_uncertain = _ready_scenario(local_cms, "full-close-uncertain", verified=True)
    manager2, client2 = ctx_uncertain["manager"], ctx_uncertain["client"]
    order2 = ctx_uncertain["order"]
    notice2 = OrderNotice.objects.get(order=order2)
    OutboxMessage.objects.filter(pk=notice2.mail_event).update(
        state="uncertain", error_code="send_unknown", encrypted_payload="",
        lease_until=None, lease_token=None,
    )
    assert selectors.manual_order_notices().filter(pk=notice2.pk).exists()
    order_services.mark_collected(
        request_for(manager2, client2), order2.pk, order2.revision, note="Altpfad vollständig",
    )
    order2.refresh_from_db()
    notice2.refresh_from_db()
    job2 = OutboxMessage.objects.get(pk=notice2.mail_event)
    assert order2.status == "fulfilled"
    assert job2.state == "uncertain" and job2.error_code == "send_unknown"
    assert notice2.state == "done" and notice2.mail_state == "uncertain"
    assert notice2.mail_error == "send_unknown"
    assert not selectors.manual_order_notices().filter(order=order2).exists()
    status2 = selectors.notice_status(selectors.notice_for_order(order2))
    assert status2["key"] == "done" and status2["actionable"] is False
    detail2 = client2.get(reverse("orders_admin:order_detail", kwargs={"order_id": order2.pk}))
    assert "Zur Abholmitteilung" not in detail2.content.decode()


def test_cancel_closes_dead_notice_job_and_shows_cancelled_state(local_cms):
    ctx_dead = _ready_scenario(local_cms, "cancel-close-dead", verified=True)
    manager3, client3 = ctx_dead["manager"], ctx_dead["client"]
    order3 = ctx_dead["order"]
    notice3 = OrderNotice.objects.get(order=order3)
    OutboxMessage.objects.filter(pk=notice3.mail_event).update(
        state="dead", error_code="connect", attempts=4,
        lease_until=None, lease_token=None,
    )
    order_services.cancel_offline_order(
        request_for(manager3, client3), order3.pk, order3.revision, "Vor Versand storniert",
    )
    order3.refresh_from_db()
    job3 = OutboxMessage.objects.get(pk=notice3.mail_event)
    notice3.refresh_from_db()
    assert job3.state == "cancelled" and job3.error_code == "order_cancelled"
    assert not job3.encrypted_payload
    assert notice3.state == "done" and notice3.mail_state == "cancelled"
    assert notice3.mail_error == "order_cancelled"
    assert not selectors.manual_order_notices().filter(order=order3).exists()
    assert selectors.notice_status(selectors.notice_for_order(order3))["key"] == "cancelled"
    detail3 = client3.get(reverse("orders_admin:order_detail", kwargs={"order_id": order3.pk}))
    assert "Bestellung storniert – keine Abholmitteilung" in detail3.content.decode()
    assert "Zur Abholmitteilung" not in detail3.content.decode()


def test_worker_isolates_invalid_pickup_job_and_notice_list_distinguishes_uncertain(local_cms, mailoutbox):
    ctx_bad = _ready_scenario(local_cms, "worker-isolate-bad", verified=True)
    ctx_good = _ready_scenario(local_cms, "worker-isolate-good", verified=True)
    ctx_uncertain = _ready_scenario(local_cms, "worker-isolate-uncertain", verified=True)
    client = ctx_bad["client"]
    bad_order, good_order = ctx_bad["order"], ctx_good["order"]
    uncertain_order = ctx_uncertain["order"]
    bad_notice = OrderNotice.objects.get(order=bad_order)
    good_notice = OrderNotice.objects.get(order=good_order)
    uncertain_notice = OrderNotice.objects.get(order=uncertain_order)
    bad_job = OutboxMessage.objects.get(pk=bad_notice.mail_event)
    OutboxMessage.objects.filter(pk=bad_job.pk).update(
        encrypted_payload=outbox.encode({
            "event": str(bad_job.pk), "kind": "wrong_pickup_payload",
            "recipients": [], "context": {},
        }),
        available_at=timezone.now() - timedelta(minutes=2),
    )
    OutboxMessage.objects.filter(pk=uncertain_notice.mail_event).update(
        state="uncertain", error_code="send_unknown", encrypted_payload="",
        lease_until=None, lease_token=None,
    )
    output = StringIO()
    call_command("mail_outbox", stdout=output)
    report = output.getvalue()
    assert "dead=1" in report and "sent=1" in report
    assert len(mailoutbox) == 1
    assert mailoutbox[0].to == [ctx_good["user"].email]
    bad_job.refresh_from_db()
    good_job = OutboxMessage.objects.get(pk=good_notice.mail_event)
    assert bad_job.state == "dead" and bad_job.error_code == "invalid_payload"
    assert not bad_job.encrypted_payload
    assert good_job.state == "sent"
    uncertain_job = OutboxMessage.objects.get(pk=uncertain_notice.mail_event)
    assert uncertain_job.state == "uncertain"
    assert selectors.manual_order_notices().filter(pk=bad_notice.pk).exists()
    assert selectors.manual_order_notices().filter(pk=uncertain_notice.pk).exists()
    assert not selectors.manual_order_notices().filter(pk=good_notice.pk).exists()
    url = reverse("fulfillment_admin:notice_list")
    page = client.get(url)
    assert page.status_code == HTTPStatus.OK
    html = page.content.decode()
    assert bad_order.order_number in html and uncertain_order.order_number in html
    assert good_order.order_number not in html
    assert "Mail nicht zugestellt – manuell informieren" in html
    assert "Mailversand unklar – Zustellung prüfen" in html
    bad_detail = client.get(reverse("orders_admin:order_detail", kwargs={"order_id": bad_order.pk}))
    bad_html = bad_detail.content.decode()
    assert "Mail nicht zugestellt – manuelle Aufgabe offen" in bad_html
    assert "Zur Abholmitteilung" in bad_html
    assert "Mailversand unklar – manuelle Aufgabe offen" not in bad_html
    uncertain_detail = client.get(reverse(
        "orders_admin:order_detail", kwargs={"order_id": uncertain_order.pk},
    ))
    uncertain_html = uncertain_detail.content.decode()
    assert "Mailversand unklar – manuelle Aufgabe offen" in uncertain_html
    assert "Zur Abholmitteilung" in uncertain_html
    assert "Mail nicht zugestellt – manuelle Aufgabe offen" not in uncertain_html

def test_member_order_history_hides_internal_notice_evidence(local_cms):
    ctx = _ready_scenario(local_cms, "member-history-note", verified=False)
    manager, client = ctx["manager"], ctx["client"]
    order = ctx["order"]
    notice = OrderNotice.objects.get(order=order)
    internal_note = "INTERNER-HINWEIS-NUR-VERWALTUNG-4711"
    services.complete_manual_notice(
        request_for(manager, client), notice.pk, notice.revision, internal_note,
    )
    member_url = reverse("orders:order_detail", kwargs={"order_id": order.pk})
    member_page = ctx["member_client"].get(member_url)
    assert member_page.status_code == HTTPStatus.OK
    member_html = member_page.content.decode()
    assert internal_note not in member_html
    assert "Nachweis" not in member_html
    assert "Bestellwart" not in member_html
    assert "Empfänger" not in member_html
    admin_html = client.get(
        reverse("orders_admin:order_detail", kwargs={"order_id": order.pk}),
    ).content.decode()
    assert internal_note in admin_html
    assert "Bestellwart" in admin_html
    assert "Nachweis" in admin_html
