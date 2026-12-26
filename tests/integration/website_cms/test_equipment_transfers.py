"""B06 integration tests: member-to-member transfers, transparency and B03."""
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from http import HTTPStatus
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import close_old_connections, connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import DirectPermissionGrant
from equipment import audit_history, eligibility, reminders, selectors, services
from equipment.models import EquipmentAudit, EquipmentNotice, Loan, LoanTransfer, Reservation
from members.models import Member
from notifications import outbox
from notifications.models import OutboxMessage

from .helpers import account
from .test_equipment import (
    INVENTORY,
    MEMBERS_MANAGE,
    MEMBERS_READ,
    RESERVATION,
    make_asset,
    make_loans,
    make_member,
    make_reservation,
    make_type,
    request_for,
    verify_email,
)
from .test_equipment_loans import (
    ISSUE,
    RETURN,
    issue,
    make_overdue,
    scenario,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]


def ids(content):
    return re.findall(r'\bid="([^"]+)"', content)


def transfer_target(name):
    user, member, client = make_member(name)
    member.street = f"Syntheseweg {name}"
    member.postal_code = "12345"
    member.locality = "Testort"
    member.phone = "0123 456789"
    member.mobile = "0170 987654"
    member.birth_date = date(1990, 2, 1)
    member.save(update_fields=[
        "street", "postal_code", "locality", "phone", "mobile", "birth_date",
    ])
    return user, member, client


# --- Transfer workflow --------------------------------------------------------


def test_web_transfer_full_flow_changes_responsibility_only_after_steward(local_cms):
    request, manager, manager_client, asset, user, member, member_client = scenario(
        local_cms, "transfer-web", verify=True,
    )
    loan = issue(request, asset, member, due=timezone.now() + timedelta(days=3))
    original_due = loan.due_at
    target_user, target, target_client = transfer_target("transfer-web-target")

    transfer = services.report_loan_transfer(
        request_for(user, member_client), loan.pk, to_member_id=target.pk,
        expected=loan.revision, note="Schleuder in der Erntezeit",
    )
    assert transfer.status == "pending" and transfer.source == "web"
    assert transfer.from_member == member and transfer.to_member == target
    loan.refresh_from_db()
    assert loan.member == member and loan.due_at == original_due and loan.revision == 1
    assert EquipmentAudit.objects.filter(loan=loan, action="loan_transfer_reported").exists()
    assert loan.events.filter(action="transfer_reported").exists()

    # Target confirmation alone does not release the previous borrower.
    accepted = services.accept_loan_transfer(
        request_for(target_user, target_client), transfer.pk, expected=0,
    )
    assert accepted.status == "accepted"
    loan.refresh_from_db()
    assert loan.member == member and loan.due_at == original_due
    assert loan.revision == 2

    # Only the steward decision in asset and member scope hands over responsibility.
    approved = services.decide_loan_transfer(
        request, transfer.pk, approve=True, reason="", expected=1,
    )
    assert approved.status == "approved"
    loan.refresh_from_db()
    assert loan.member == target and loan.due_at == original_due
    assert list(loan.events.order_by("created_at", "pk").values_list("action", flat=True)) == [
        "issued", "transfer_reported", "transfer_accepted", "transfer_approved",
    ]
    assert EquipmentAudit.objects.filter(loan=loan, action="loan_transfer_approved").exists()
    former_view = selectors.own_loan(request_for(user, member_client), loan.pk)
    assert former_view.pk == loan.pk
    assert selectors.member_loan_role(former_view, member) == "former"
    target_view = selectors.own_loan(request_for(target_user, target_client), loan.pk)
    assert target_view.pk == loan.pk
    assert selectors.member_loan_role(target_view, target) == "current"
    # An uninvolved third member never gains access to the loan.
    outsider_user, _, outsider_client = transfer_target("transfer-web-outsider")
    with pytest.raises(PermissionDenied):
        selectors.own_loan(request_for(outsider_user, outsider_client), loan.pk)
    approved_event = loan.events.get(action="transfer_approved")
    assert approved_event.details["from_member_name"] == member.display_name
    assert approved_event.details["to_member_name"] == target.display_name
    del manager, manager_client


def test_transfer_rejections_cancellation_and_return_keep_old_member(local_cms):
    request, manager, manager_client, asset, user, member, member_client = scenario(
        local_cms, "transfer-reject", verify=True,
    )
    loan = issue(request, asset, member, due=timezone.now() + timedelta(days=3))
    original_due = loan.due_at
    target_user, target, target_client = transfer_target("transfer-reject-target")

    transfer = services.report_loan_transfer(
        request_for(user, member_client), loan.pk, to_member_id=target.pk, expected=0,
    )
    rejected = services.reject_loan_transfer_by_target(
        request_for(target_user, target_client), transfer.pk, expected=0, reason="Nicht nötig",
    )
    assert rejected.status == "rejected" and rejected.decision_reason == "Nicht nötig"
    loan.refresh_from_db()
    assert loan.member == member and loan.due_at == original_due
    assert loan.events.filter(action="transfer_rejected").exists()

    # A rejected transfer no longer blocks a new report; steward rejection requires a reason.
    second = services.report_loan_transfer(
        request_for(user, member_client), loan.pk, to_member_id=target.pk, expected=loan.revision,
    )
    services.accept_loan_transfer(
        request_for(target_user, target_client), second.pk, expected=0,
    )
    with pytest.raises(ValidationError, match="Ablehnungsgrund"):
        services.decide_loan_transfer(request, second.pk, approve=False, reason="", expected=1)
    services.decide_loan_transfer(
        request, second.pk, approve=False, reason="Abgelehnt durch Gerätewart", expected=1,
    )
    loan.refresh_from_db()
    assert loan.member == member and loan.due_at == original_due

    # Cancellation by the previous borrower also leaves responsibility unchanged.
    third = services.report_loan_transfer(
        request_for(user, member_client), loan.pk, to_member_id=target.pk, expected=loan.revision,
    )
    cancelled = services.cancel_loan_transfer(
        request_for(user, member_client), third.pk, expected=0, reason="",
    )
    assert cancelled.status == "cancelled"
    loan.refresh_from_db()
    assert loan.member == member

    # Returning the loan closes an open transfer without changing responsibility.
    fourth = services.report_loan_transfer(
        request_for(user, member_client), loan.pk, to_member_id=target.pk, expected=loan.revision,
    )
    services.accept_loan_transfer(
        request_for(target_user, target_client), fourth.pk, expected=0,
    )
    loan.refresh_from_db()
    services.return_loan(request, loan.pk, expected=loan.revision, condition="ok")
    fourth.refresh_from_db()
    loan.refresh_from_db()
    assert fourth.status == "cancelled" and fourth.cancellation_reason == "Ausleihe zurückgegeben"
    assert loan.status == "returned" and loan.member == member
    assert loan.events.filter(action="transfer_cancelled").exists()
    assert not LoanTransfer.objects.filter(loan=loan, status__in=("pending", "accepted")).exists()
    del manager, manager_client


def test_phone_transfer_same_confirmation_flow_and_scopes(local_cms):
    request, manager, manager_client, asset, _, member, _ = scenario(
        local_cms, "transfer-phone", verify=True,
    )
    loan = issue(request, asset, member, due=timezone.now() + timedelta(days=3))
    original_due = loan.due_at
    target_user, target, target_client = transfer_target("transfer-phone-target")

    transfer = services.record_phone_loan_transfer(
        request, loan.pk, to_member_id=target.pk, expected=loan.revision,
        note="Fernmündliche Meldung",
    )
    assert transfer.status == "pending" and transfer.source == "phone"
    assert transfer.reported_by == manager
    loan.refresh_from_db()
    assert loan.member == member
    assert loan.events.filter(action="transfer_phone_recorded").exists()
    with pytest.raises(ValidationError, match="zuerst bestätigen"):
        services.decide_loan_transfer(request, transfer.pk, approve=True, reason="", expected=0)

    services.accept_loan_transfer(
        request_for(target_user, target_client), transfer.pk, expected=0,
    )
    services.decide_loan_transfer(request, transfer.pk, approve=True, reason="", expected=1)
    loan.refresh_from_db()
    assert loan.member == target and loan.due_at == original_due
    del manager, manager_client


def test_transfer_permissions_eligibility_suspension_and_open_uniqueness(local_cms):
    request, manager, manager_client, asset, user, member, member_client = scenario(
        local_cms, "transfer-scope", verify=True,
    )
    loan = issue(request, asset, member, due=timezone.now() + timedelta(days=3))
    target_user, target, target_client = transfer_target("transfer-scope-target")
    other_user, other_member, other_client = transfer_target("transfer-scope-other")

    with pytest.raises(ValidationError, match="sich selbst"):
        services.report_loan_transfer(
            request_for(user, member_client), loan.pk, to_member_id=member.pk, expected=0,
        )
    _, ineligible_member, _ = make_member("transfer-scope-ineligible", kind_key="PASSIVE")
    with pytest.raises(ValidationError, match="nicht freigegeben"):
        services.report_loan_transfer(
            request_for(user, member_client), loan.pk,
            to_member_id=ineligible_member.pk, expected=0,
        )
    # Target must be active and loan-eligible; B03 suspension blocks it.
    target.rights_suspended = True
    target.save(update_fields=["rights_suspended"])
    assert eligibility.member_loans_eligible(target, timezone.localdate()) is False
    assert "ruhen" in eligibility.eligibility_reason(target, timezone.localdate())
    with pytest.raises(ValidationError, match="ruhen"):
        services.report_loan_transfer(
            request_for(user, member_client), loan.pk, to_member_id=target.pk, expected=0,
        )
    target.rights_suspended = False
    target.save(update_fields=["rights_suspended"])
    with pytest.raises(PermissionDenied):
        services.report_loan_transfer(
            request_for(other_user, other_client), loan.pk, to_member_id=target.pk, expected=0,
        )
    with pytest.raises(ValidationError, match="inzwischen geändert"):
        services.report_loan_transfer(
            request_for(user, member_client), loan.pk, to_member_id=target.pk, expected=9,
        )
    transfer = services.report_loan_transfer(
        request_for(user, member_client), loan.pk, to_member_id=target.pk, expected=0,
    )
    with pytest.raises(ValidationError, match="bereits eine offene"):
        services.report_loan_transfer(
            request_for(user, member_client), loan.pk, to_member_id=other_member.pk, expected=1,
        )
    with pytest.raises(ValidationError, match="bereits eine offene"):
        services.record_phone_loan_transfer(request, loan.pk, to_member_id=target.pk, expected=1)
    with pytest.raises(PermissionDenied):
        services.accept_loan_transfer(
            request_for(other_user, other_client), transfer.pk, expected=0,
        )
    with pytest.raises(PermissionDenied):
        services.reject_loan_transfer_by_target(
            request_for(other_user, other_client), transfer.pk, expected=0, reason="Fremd",
        )

    # Steward without member scope for the target may not decide.
    no_target_scope, no_target_client = account(
        "transfer-scope-no-member", ISSUE, RETURN,
    )
    DirectPermissionGrant.objects.create(
        user=no_target_scope, permission=MEMBERS_READ,
        scope_resource="members", scope_id=str(member.pk),
    )
    with pytest.raises(PermissionDenied):
        services.decide_loan_transfer(
            request_for(no_target_scope, no_target_client), transfer.pk,
            approve=False, reason="Test", expected=0,
        )
    target.rights_suspended = True
    target.save(update_fields=["rights_suspended"])
    with pytest.raises(ValidationError, match="ruhen"):
        services.accept_loan_transfer(
            request_for(target_user, target_client), transfer.pk, expected=0,
        )
    target.rights_suspended = False
    target.save(update_fields=["rights_suspended"])
    services.accept_loan_transfer(
        request_for(target_user, target_client), transfer.pk, expected=0,
    )
    with pytest.raises(PermissionDenied):
        services.decide_loan_transfer(
            request_for(no_target_scope, no_target_client), transfer.pk,
            approve=True, reason="", expected=1,
        )
    # Suspended target is also blocked at acceptance/approval freshness.
    target.rights_suspended = True
    target.save(update_fields=["rights_suspended"])
    with pytest.raises(ValidationError, match="ruhen"):
        services.decide_loan_transfer(request, transfer.pk, approve=True, reason="", expected=1)
    target.rights_suspended = False
    target.save(update_fields=["rights_suspended"])
    # Stale decision revision fails cleanly.
    with pytest.raises(ValidationError, match="inzwischen geändert"):
        services.decide_loan_transfer(request, transfer.pk, approve=True, reason="", expected=0)
    del manager, manager_client, target_client
    del other_user, other_member, other_client, no_target_scope, no_target_client


@pytest.mark.django_db(transaction=True)
def test_concurrent_report_and_decision_only_one_wins(local_cms):
    from members.models import MembershipType

    MembershipType.objects.get_or_create(key="ORDINARY", defaults={"name": "Synthetischer Testtyp"})
    manager, manager_client = account(
        "transfer-race-steward", INVENTORY, RESERVATION, ISSUE, RETURN,
        MEMBERS_READ, MEMBERS_MANAGE,
    )
    make_loans(True, actor=manager)
    type_ = make_type(manager, manager_client, "Race-Typ")
    asset = make_asset(manager, manager_client, type_, "TRANSFER-RACE")
    owner_user, owner, owner_client = make_member("transfer-race-owner")
    target_user, target, target_client = make_member("transfer-race-target")
    other_user, other, other_client = make_member("transfer-race-other")
    request = request_for(manager, manager_client)
    loan = issue(request, asset, owner, due=timezone.now() + timedelta(days=3))
    barrier = Barrier(2)

    def report(member_id):
        close_old_connections()
        try:
            barrier.wait(timeout=10)
            services.report_loan_transfer(
                request_for(owner_user, owner_client), loan.pk,
                to_member_id=member_id, expected=0,
            )
            return "won"
        except ValidationError:
            return "lost"
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = sorted(pool.map(report, [target.pk, other.pk]))
    assert results == ["lost", "won"]
    assert LoanTransfer.objects.filter(loan=loan, status__in=("pending", "accepted")).count() == 1
    transfer = LoanTransfer.objects.get(loan=loan)
    assert transfer.to_member_id in {target.pk, other.pk}
    if transfer.to_member_id == other.pk:
        target_user, target, target_client = other_user, other, other_client
    services.accept_loan_transfer(
        request_for(target_user, target_client), transfer.pk, expected=0,
    )
    loan.refresh_from_db()
    barrier = Barrier(2)

    def decide(_):
        close_old_connections()
        try:
            barrier.wait(timeout=10)
            services.decide_loan_transfer(
                request_for(manager, manager_client), transfer.pk,
                approve=True, reason="", expected=1,
            )
            return "won"
        except ValidationError:
            return "lost"
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = sorted(pool.map(decide, [1, 2]))
    assert results == ["lost", "won"]
    transfer.refresh_from_db()
    assert transfer.status == "approved"
    loan.refresh_from_db()
    assert loan.member_id == target.pk
    assert loan.events.filter(action="transfer_approved").count() == 1


# --- Reminders after transfer -------------------------------------------------


def test_approved_transfer_supersedes_old_reminders_and_targets_new_borrower(local_cms):
    request, manager, manager_client, asset, user, member, member_client = scenario(
        local_cms, "transfer-reminder", verify=True,
    )
    target_user, target, target_client = transfer_target("transfer-reminder-target")
    verify_email(target_user)
    due = timezone.now() + timedelta(hours=2)
    loan = issue(request, asset, member, due=due)
    assert reminders.schedule_due() == 1
    old_notice = loan.notices.get(kind="loan_due_soon")
    old_job = OutboxMessage.objects.get(pk=old_notice.mail_event)
    old_payload = outbox.decode(old_job)
    assert outbox.delivery_allowed(old_job, old_payload)

    transfer = services.report_loan_transfer(
        request_for(user, member_client), loan.pk, to_member_id=target.pk, expected=loan.revision,
    )
    services.accept_loan_transfer(
        request_for(target_user, target_client), transfer.pk, expected=0,
    )
    loan.refresh_from_db()
    services.decide_loan_transfer(request, transfer.pk, approve=True, reason="", expected=1)
    loan.refresh_from_db()
    assert loan.member == target and loan.due_at.replace(microsecond=0) == due.replace(microsecond=0)
    old_notice.refresh_from_db()
    old_job.refresh_from_db()
    assert old_notice.state == "superseded"
    assert old_job.state == "cancelled" and old_job.error_code == "loan_unavailable"
    assert not outbox.delivery_allowed(old_job, old_payload)

    assert reminders.schedule_due() == 1
    new_notice = loan.notices.get(kind="loan_due_soon", state="pending")
    assert new_notice.pk != old_notice.pk
    assert new_notice.reminder_due_at == loan.due_at
    assert new_notice.mail_event is not None
    new_job = OutboxMessage.objects.get(pk=new_notice.mail_event)
    new_payload = outbox.decode(new_job)
    assert new_payload["recipients"] == [target.contact_email.strip().lower()]
    assert outbox.delivery_allowed(new_job, new_payload)
    assert reminders.schedule_due() == 0
    del manager, manager_client, target_client


def test_approved_transfer_replans_same_overdue_slot_for_new_borrower(local_cms):
    request, _, manager_client, asset, user, member, member_client = scenario(
        local_cms, "transfer-overdue", verify=True,
    )
    target_user, target, target_client = transfer_target("transfer-overdue-target")
    verify_email(target_user)
    loan = issue(request, asset, member, due=timezone.now() + timedelta(hours=2))
    make_overdue(loan)
    assert reminders.schedule_due() == 1
    old_notice = loan.notices.get(kind="loan_overdue")
    transfer = services.report_loan_transfer(
        request_for(user, member_client), loan.pk, to_member_id=target.pk, expected=loan.revision,
    )
    services.accept_loan_transfer(
        request_for(target_user, target_client), transfer.pk, expected=0,
    )
    services.decide_loan_transfer(request, transfer.pk, approve=True, reason="", expected=1)
    old_notice.refresh_from_db()
    assert old_notice.state == "superseded"
    assert reminders.schedule_due() == 1
    fresh = loan.notices.get(kind="loan_overdue", state="pending")
    assert fresh.pk != old_notice.pk
    assert fresh.reminder_scheduled_for == old_notice.reminder_scheduled_for
    payload = outbox.decode(OutboxMessage.objects.get(pk=fresh.mail_event))
    assert payload["recipients"] == [target.contact_email.strip().lower()]
    del manager_client, target_client


# --- Transparency -------------------------------------------------------------


def test_member_catalog_and_detail_show_reservations_current_and_last_borrower(local_cms):
    request, manager, manager_client, asset, _, _, _ = scenario(
        local_cms, "transparency", verify=True,
    )
    reserving_user, reserving, reserving_client = transfer_target("transparency-reserving")
    _, old_borrower, _ = transfer_target("transparency-old")
    _, current_borrower, _ = transfer_target("transparency-current")
    _, _, reader_client = make_member("transparency-reader")
    old_borrower.member_number = "SECRET-NUMBER-OLD"
    old_borrower.birth_date = date(1990, 2, 1)
    old_borrower.save(update_fields=["member_number", "birth_date"])
    asset.storage_location = "Geheimer Standort"
    asset.condition = "Interner Zustand"
    asset.save(update_fields=["storage_location", "condition"])

    reservation = make_reservation(
        reserving_user, reserving_client, asset, days=2, start_in_days=20,
    )
    services.confirm_reservation(request, reservation.pk, expected=0)
    old_loan = issue(request, asset, old_borrower, due=timezone.now() + timedelta(days=1))
    services.return_loan(request, old_loan.pk, expected=old_loan.revision, condition="gut")

    catalog_path = reverse("equipment:catalog")
    detail_path = reverse("equipment:asset_detail", args=[asset.pk])
    for path in (catalog_path, detail_path):
        content = reader_client.get(path).content.decode()
        assert old_borrower.display_name in content
        assert old_borrower.street in content and old_borrower.locality in content
        assert old_borrower.contact_email in content and old_borrower.phone in content
        assert old_borrower.mobile in content
        assert reserving.display_name in content and reserving.street in content
        assert "01.02.1990" not in content and "1990-02-01" not in content
        assert "SECRET-NUMBER-OLD" not in content
        assert "Geheimer Standort" not in content and "Lagerstandort" not in content
        assert "Interner Zustand" not in content

    # A running loan shows the current borrower; no stale last-borrower section.
    current_loan = issue(request, asset, current_borrower, due=timezone.now() + timedelta(days=1))
    for path in (catalog_path, detail_path):
        content = reader_client.get(path).content.decode()
        assert current_borrower.display_name in content
        assert current_borrower.street in content and current_borrower.contact_email in content
        assert old_borrower.street not in content
    services.return_loan(request, current_loan.pk, expected=current_loan.revision, condition="gut")
    detail = reader_client.get(detail_path).content.decode()
    assert current_borrower.display_name in detail and current_borrower.street in detail

    # Anonymous, unbound and ended members never see the transparency projection.
    anonymous = Client()
    assert anonymous.get(catalog_path).status_code == HTTPStatus.FORBIDDEN
    assert anonymous.get(detail_path).status_code == HTTPStatus.FORBIDDEN
    _, unbound_client = account("transparency-unbound")
    assert unbound_client.get(catalog_path).status_code == HTTPStatus.FORBIDDEN
    _, _, ended_client = make_member("transparency-ended", active=False)
    assert ended_client.get(catalog_path).status_code == HTTPStatus.FORBIDDEN
    del manager, manager_client, reserving_user, reserving_client


def test_b03_rights_suspension_blocks_equipment_functions_but_not_portal_view(local_cms):
    request, _, _, asset, user, member, member_client = scenario(
        local_cms, "b03-suspended", verify=False,
    )
    _, active_target, _ = make_member("b03-suspended-target")
    loan = issue(request, asset, member, due=timezone.now() + timedelta(days=2))
    member.rights_suspended = True
    member.save(update_fields=["rights_suspended"])
    day = timezone.localdate()
    assert eligibility.member_loans_eligible(member, day) is False
    assert "ruhen" in eligibility.eligibility_reason(member, day)
    with pytest.raises(ValidationError, match="ruhen"):
        services.report_loan_transfer(
            request_for(user, member_client), loan.pk,
            to_member_id=active_target.pk, expected=loan.revision,
        )
    catalog = member_client.get(reverse("equipment:catalog"))
    assert catalog.status_code == HTTPStatus.OK
    assert "ruhen".encode() in catalog.content
    asset_page = member_client.get(reverse("equipment:asset_detail", args=[asset.pk]))
    assert asset_page.status_code == HTTPStatus.OK
    assert "ruhen".encode() in asset_page.content

    start = timezone.now() + timedelta(days=10)
    with pytest.raises(ValidationError, match="ruhen"):
        services.request_reservation(
            request_for(user, member_client), asset_id=asset.pk,
            starts_at=start, ends_at=start + timedelta(days=1),
        )
    with pytest.raises(ValidationError, match="ruhen"):
        services.create_offline_reservation(
            request, asset_id=asset.pk, member_id=member.pk,
            starts_at=start, ends_at=start + timedelta(days=1),
        )
    with pytest.raises(ValidationError, match="ruhen"):
        issue(request, asset, member)
    # Inactive status still fails the existing active_member guard independently.
    from members.models import MembershipStatusPeriod

    MembershipStatusPeriod.objects.filter(member=member).update(status="ended")
    assert eligibility.member_loans_eligible(member, day) is False
    assert "aktive" in eligibility.eligibility_reason(member, day)


# --- HTTP UI / CSRF / unique ids ---------------------------------------------


def test_transfer_http_member_and_steward_flow_csrf_and_unique_ids(local_cms):
    request, manager, manager_client, asset, user, member, member_client = scenario(
        local_cms, "transfer-http", verify=True,
    )
    target_user, target, target_client = transfer_target("transfer-http-target")
    loan = issue(request, asset, member, due=timezone.now() + timedelta(days=3))
    detail_path = reverse("equipment:member_loan_detail", args=[loan.pk])
    search = member_client.get(detail_path, {"q": "transfer-http-target"})
    assert search.status_code == HTTPStatus.OK
    assert [row.pk for row in search.context["target_members"]] == [target.pk]
    assert target.display_name.encode() in search.content
    IDs = ids(search.content.decode())
    assert len(IDs) == len(set(IDs))

    # GET stays read-only.
    assert not LoanTransfer.objects.exists()
    incomplete = member_client.post(detail_path, {
        "action": "report_transfer", "to_member": str(target.pk),
        "expected": loan.revision, "note": "",
    })
    assert incomplete.status_code == HTTPStatus.BAD_REQUEST
    assert not LoanTransfer.objects.exists()
    reported = member_client.post(detail_path, {
        "action": "report_transfer", "to_member": str(target.pk),
        "expected": loan.revision, "note": "Erntezeit", "confirm": "on",
    })
    assert reported.status_code == HTTPStatus.FOUND
    transfer = LoanTransfer.objects.get(loan=loan)
    assert transfer.status == "pending" and transfer.source == "web"

    transfers_path = reverse("equipment:my_transfers")
    listing = target_client.get(transfers_path)
    assert listing.status_code == HTTPStatus.OK
    content = listing.content.decode()
    assert member.display_name in content
    assert asset.inventory_number in content and str(transfer.pk) in content
    IDs = ids(content)
    assert len(IDs) == len(set(IDs))
    strict = Client(enforce_csrf_checks=True)
    strict.force_login(target_user)
    assert strict.post(transfers_path, {
        "action": "accept", "transfer": str(transfer.pk), "expected": "0", "confirm": "yes",
    }).status_code == HTTPStatus.FORBIDDEN
    assert target_client.post(transfers_path, {
        "action": "accept", "transfer": str(transfer.pk), "expected": "0",
    }).status_code == HTTPStatus.BAD_REQUEST
    accepted = target_client.post(transfers_path, {
        "action": "accept", "transfer": str(transfer.pk), "expected": "0", "confirm": "yes",
    })
    assert accepted.status_code == HTTPStatus.FOUND
    transfer.refresh_from_db()
    assert transfer.status == "accepted"

    loan.refresh_from_db()
    loan_path = reverse("equipment_admin:loan_detail", args=[loan.pk])
    admin_page = manager_client.get(loan_path)
    assert admin_page.status_code == HTTPStatus.OK
    admin_content = admin_page.content.decode()
    assert "Offene Weiterverleihung" in admin_content
    assert target.display_name in admin_content
    IDs = ids(admin_content)
    assert len(IDs) == len(set(IDs)), [item for item in IDs if IDs.count(item) > 1]
    loan_list = manager_client.get(reverse("equipment_admin:loan_list") + "?weiterverleihungen=1")
    assert [row.pk for row in loan_list.context["page"]] == [loan.pk]
    bad = manager_client.post(loan_path, {
        "action": "transfer_decision", "transfer": str(transfer.pk),
        "outcome": "approve", "reason": "", "expected": str(transfer.revision),
    })
    assert bad.status_code == HTTPStatus.BAD_REQUEST
    transfer.refresh_from_db()
    assert transfer.status == "accepted"
    decided = manager_client.post(loan_path, {
        "action": "transfer_decision", "transfer": str(transfer.pk),
        "outcome": "approve", "reason": "", "expected": str(transfer.revision),
        "confirm": "on",
    })
    assert decided.status_code == HTTPStatus.FOUND
    transfer.refresh_from_db()
    loan.refresh_from_db()
    assert transfer.status == "approved" and loan.member == target
    loan_list = manager_client.get(reverse("equipment_admin:loan_list") + "?weiterverleihungen=1")
    assert loan_list.context["page"].paginator.count == 0
    services.return_loan(request, loan.pk, expected=loan.revision, condition="ok")

    # Telephone recording through the steward UI uses the same target confirmation.
    second_loan = issue(request, asset, member, due=timezone.now() + timedelta(days=3))
    second_path = reverse("equipment_admin:loan_detail", args=[second_loan.pk])
    phone_search = manager_client.get(second_path, {"q": "transfer-http-target"})
    assert phone_search.status_code == HTTPStatus.OK
    assert target.display_name.encode() in phone_search.content
    phone = manager_client.post(second_path, {
        "action": "transfer_phone", "to_member": str(target.pk),
        "expected": second_loan.revision, "note": "Anruf", "confirm": "on",
    })
    assert phone.status_code == HTTPStatus.FOUND
    phone_transfer = LoanTransfer.objects.get(loan=second_loan)
    assert phone_transfer.source == "phone" and phone_transfer.status == "pending"
    del manager, manager_client, target_client


# --- Review hardening: member/admin history scopes ----------------------------


def _scoped_member_manager(name, *members, extra_codes=()):
    user, client = account(name, ISSUE, RETURN, *extra_codes)
    for member in members:
        DirectPermissionGrant.objects.create(
            user=user, permission=MEMBERS_READ,
            scope_resource="members", scope_id=str(member.pk),
        )
    return user, client, request_for(user, client)


def test_transfer_history_member_and_admin_scope_redaction(local_cms):
    request, _, manager_client, asset, user, member, member_client = scenario(
        local_cms, "review-history", verify=True,
    )
    third_user, third, third_client = transfer_target("review-history-c")
    target_user, target, target_client = transfer_target("review-history-b")
    fourth_user, fourth, fourth_client = transfer_target("review-history-d")
    loan = issue(
        request, asset, member, due=timezone.now() + timedelta(days=3),
        condition="Geheimer Zustand A", accessories="Geheimes Zubehoer A",
        note="Geheime Ausgabendetail A",
    )
    a_extension = services.request_loan_extension(
        request_for(user, member_client), loan.pk,
        proposed_due_at=loan.due_at + timedelta(days=1), expected=loan.revision,
    )
    loan.refresh_from_db()
    services.decide_loan_extension(
        request, a_extension.pk, loan_id=loan.pk, approve=False,
        reason="Geheime A Ablehnung", expected=loan.revision,
    )
    loan.refresh_from_db()

    # Unrelated earlier rejected attempt to C must stay hidden from B.
    first = services.report_loan_transfer(
        request_for(user, member_client), loan.pk, to_member_id=third.pk,
        expected=loan.revision, note="Notiz nur fuer C",
    )
    services.reject_loan_transfer_by_target(
        request_for(third_user, third_client), first.pk, expected=0,
        reason="Absage von C",
    )
    loan.refresh_from_db()

    # Approved A -> B transfer with B as current borrower.
    approved_transfer = services.report_loan_transfer(
        request_for(user, member_client), loan.pk, to_member_id=target.pk,
        expected=loan.revision, note="Notiz an B",
    )
    services.accept_loan_transfer(
        request_for(target_user, target_client), approved_transfer.pk, expected=0,
    )
    services.decide_loan_transfer(
        request, approved_transfer.pk, approve=True, reason="", expected=1,
    )
    loan.refresh_from_db()

    # Later activity of B must not become visible to former borrower A.
    proposed = loan.due_at + timedelta(days=2)
    extension = services.request_loan_extension(
        request_for(target_user, target_client), loan.pk,
        proposed_due_at=proposed, expected=loan.revision,
    )
    loan.refresh_from_db()
    services.decide_loan_extension(
        request, extension.pk, loan_id=loan.pk, approve=False,
        reason="Geheime B Ablehnung", expected=loan.revision,
    )
    loan.refresh_from_db()
    later = services.report_loan_transfer(
        request_for(target_user, target_client), loan.pk, to_member_id=fourth.pk,
        expected=loan.revision, note="B Notiz an D",
    )
    services.reject_loan_transfer_by_target(
        request_for(fourth_user, fourth_client), later.pk, expected=0,
        reason="Absage von D",
    )
    loan.refresh_from_db()

    loan_path = reverse("equipment:member_loan_detail", args=[loan.pk])
    listing = member_client.get(reverse("equipment:my_loans"))
    assert listing.status_code == HTTPStatus.OK
    assert loan_path.encode() in listing.content
    assert b"Entlastungsnachweis" in listing.content

    # B sees the transfer involving B, but neither C nor A's earlier note/reason.
    b_page = target_client.get(loan_path)
    assert b_page.status_code == HTTPStatus.OK
    b_content = b_page.content.decode()
    assert "Notiz an B" in b_content
    assert third.display_name not in b_content
    assert "Absage von C" not in b_content and "Notiz nur fuer C" not in b_content
    assert "Geheime A Ablehnung" not in b_content
    assert "Geheime Ausgabendetail A" not in b_content
    assert "Geheimer Zustand A" not in b_content
    assert "Geheimes Zubehoer A" not in b_content
    b_events = str(b_page.context["events"])
    assert third.display_name not in b_events and "Absage von C" not in b_events
    assert [t.to_member_id for t in b_page.context["transfers"]] == [fourth.pk, target.pk]

    # A keeps own relief evidence without B's later extension/transfer history.
    a_page = member_client.get(loan_path)
    assert a_page.status_code == HTTPStatus.OK
    a_content = a_page.content.decode()
    assert "Entlastungsnachweis" in a_content
    assert target.display_name in a_content and "Notiz an B" in a_content
    assert "Geheime A Ablehnung" in a_content
    assert "Geheime Ausgabendetail A" in a_content
    assert "Geheimer Zustand A" in a_content and "Geheimes Zubehoer A" in a_content
    assert fourth.display_name not in a_content
    assert "B Notiz an D" not in a_content and "Absage von D" not in a_content
    assert "Geheime B Ablehnung" not in a_content
    a_events = str(a_page.context["events"])
    assert fourth.display_name not in a_events and "Geheime B Ablehnung" not in a_events
    # Former borrower cannot perform current borrower actions.
    assert member_client.post(loan_path, {
        "action": "report_transfer", "to_member": str(fourth.pk),
        "expected": loan.revision, "confirm": "on", "note": "X",
    }).status_code == HTTPStatus.FORBIDDEN
    # Rejected target C and later target D (never approved) have no access.
    for outsider_client in (third_client, fourth_client):
        assert outsider_client.get(loan_path).status_code == HTTPStatus.FORBIDDEN

    admin_path = reverse("equipment_admin:loan_detail", args=[loan.pk])
    only_b, only_b_client, only_b_request = _scoped_member_manager(
        "review-history-only-b", target,
    )
    b_admin = only_b_client.get(admin_path)
    assert b_admin.status_code == HTTPStatus.OK
    b_admin_content = b_admin.content.decode()
    assert target.display_name in b_admin_content
    assert member.display_name not in b_admin_content
    assert fourth.display_name not in b_admin_content
    assert "Geheime Ausgabendetail A" not in b_admin_content
    assert "Geheimer Zustand A" not in b_admin_content
    assert "Geheimes Zubehoer A" not in b_admin_content
    assert "Geheime A Ablehnung" not in b_admin_content
    assert "Absage von C" not in b_admin_content and "Absage von D" not in b_admin_content
    assert member.display_name not in str(b_admin.context["events"])
    assert member.display_name not in str(b_admin.context["audit"])
    assert only_b_client.get(admin_path, {"events_page": 1, "audit_page": 1}).status_code == HTTPStatus.OK

    only_a, only_a_client, only_a_request = _scoped_member_manager(
        "review-history-only-a", member,
    )
    assert only_a_client.get(admin_path).status_code == HTTPStatus.FORBIDDEN
    _, both_ab_client, _ = _scoped_member_manager(
        "review-history-both-ab", member, target,
    )
    both_page = both_ab_client.get(admin_path)
    assert both_page.status_code == HTTPStatus.OK
    both_content = both_page.content.decode()
    assert member.display_name in both_content and target.display_name in both_content
    assert "Notiz an B" in both_content
    assert "Geheime Ausgabendetail A" in both_content
    assert "Geheimer Zustand A" in both_content and "Geheimes Zubehoer A" in both_content

    # A new open transfer requires both member scopes; single-scope managers fail closed.
    second = services.report_loan_transfer(
        request_for(target_user, target_client), loan.pk, to_member_id=fourth.pk,
        expected=loan.revision, note="B zweite Notiz an D",
    )
    services.accept_loan_transfer(
        request_for(fourth_user, fourth_client), second.pk, expected=0,
    )
    second.refresh_from_db()
    loan.refresh_from_db()
    hidden = only_b_client.get(admin_path)
    assert hidden.status_code == HTTPStatus.OK
    assert hidden.context["open_transfer"] is None
    assert hidden.context["can_decide_transfer"] is False
    assert fourth.display_name not in hidden.content.decode()
    decision_data = {
        "action": "transfer_decision", "transfer": str(second.pk),
        "outcome": "approve", "reason": "", "expected": str(second.revision),
        "confirm": "on",
    }
    assert only_b_client.post(admin_path, decision_data).status_code == HTTPStatus.FORBIDDEN
    assert only_a_client.post(admin_path, decision_data).status_code == HTTPStatus.FORBIDDEN
    only_d, only_d_client, only_d_request = _scoped_member_manager(
        "review-history-only-d", fourth,
    )
    assert only_d_client.get(admin_path).status_code == HTTPStatus.FORBIDDEN
    assert only_d_client.post(admin_path, decision_data).status_code == HTTPStatus.FORBIDDEN
    both_bd, both_bd_client, both_bd_request = _scoped_member_manager(
        "review-history-both-bd", target, fourth,
    )
    visible = both_bd_client.get(admin_path)
    assert visible.status_code == HTTPStatus.OK
    assert visible.context["open_transfer"].pk == second.pk
    assert visible.context["can_decide_transfer"] is True
    assert fourth.display_name in visible.content.decode()
    assert both_bd_client.post(admin_path, decision_data).status_code == HTTPStatus.FOUND
    second.refresh_from_db()
    assert second.status == "approved"
    del (
        only_b, only_b_client, only_b_request, only_a, only_a_client, only_a_request,
        both_ab_client, only_d, only_d_client, only_d_request,
        both_bd, both_bd_client, both_bd_request, manager_client,
    )


# --- Review hardening: transparency contact limits and stable projection ------


def _set_contact(member, label, phone="0123 456789", mobile="0170 987654"):
    member.street = f"Syntheseweg {label}"
    member.postal_code = "12345"
    member.locality = f"Testort {label}"
    member.phone = phone
    member.mobile = mobile
    member.save(update_fields=["street", "postal_code", "locality", "phone", "mobile"])


def test_transparency_contact_scope_expired_and_stable_projection(local_cms, monkeypatch):
    request, manager, manager_client, asset, _, _, _ = scenario(
        local_cms, "review-transparency", verify=True,
    )
    reserving_user, reserving, reserving_client = transfer_target("review-trans-reserving")
    _set_contact(reserving, "Aktiv")
    reservation = make_reservation(
        reserving_user, reserving_client, asset, days=2, start_in_days=20,
    )
    services.confirm_reservation(request, reservation.pk, expected=0)

    ended_user, ended, _ = make_member("review-trans-ended", active=False)
    ended.contact_email = ended_user.email
    ended.save(update_fields=["contact_email"])
    _set_contact(ended, "Ausgeschieden", phone="0201 111111", mobile="0170 111111")
    now = timezone.now()
    expired = Reservation.objects.create(
        asset=asset, member=ended, starts_at=now - timedelta(days=3),
        ends_at=now - timedelta(days=2), status="confirmed", source="member",
        requested_by=ended_user, decided_by=manager, decided_at=now,
    )
    future_ended = Reservation.objects.create(
        asset=asset, member=ended, starts_at=now + timedelta(days=40),
        ends_at=now + timedelta(days=41), status="confirmed", source="member",
        requested_by=ended_user, decided_by=manager, decided_at=now,
    )
    archived_user, archived, _ = make_member("review-trans-archived")
    archived.contact_email = archived_user.email
    archived.archived_at = now
    archived.save(update_fields=["contact_email", "archived_at"])
    _set_contact(archived, "Archiviert", phone="0202 222222", mobile="0170 222222")
    future_archived = Reservation.objects.create(
        asset=asset, member=archived, starts_at=now + timedelta(days=45),
        ends_at=now + timedelta(days=46), status="confirmed", source="member",
        requested_by=archived_user, decided_by=manager, decided_at=now,
    )
    asset.storage_location = "Lager Sued"
    asset.save(update_fields=["storage_location"])

    catalog_path = reverse("equipment:catalog")
    detail_path = reverse("equipment:asset_detail", args=[asset.pk])
    for path in (catalog_path, detail_path):
        content = reserving_client.get(path).content.decode()
        assert reserving.display_name in content
        assert reserving.street in content and reserving.contact_email in content
        assert ended.street not in content and ended.contact_email not in content
        assert ended.phone not in content
        assert archived.street not in content and archived.contact_email not in content
        assert "Lager Sued" not in content and "Lagerstandort" not in content
        assert "Kontaktdaten nicht freigegeben" in content
    assert expired.pk and future_ended.pk and future_archived.pk

    # Last/current borrower of ended/archived membership never exposes contact.
    ended_asset = make_asset(manager, manager_client, asset.equipment_type, "TRANS-ENDED")
    ended_loan = Loan.objects.create(
        asset=ended_asset, member=ended, status="returned",
        issued_at=now - timedelta(days=5), due_at=now - timedelta(days=4),
        returned_at=now - timedelta(days=3), issued_by=manager, returned_by=manager,
        return_note="Private Rueckgabe", return_location="Beim Nachbarn",
    )
    ended_detail = reserving_client.get(
        reverse("equipment:asset_detail", args=[ended_asset.pk]),
    ).content.decode()
    assert ended.display_name not in ended_detail
    assert ended.street not in ended_detail and ended.contact_email not in ended_detail
    assert "Beim Nachbarn" not in ended_detail
    assert "Private Rueckgabe" not in ended_detail
    assert "Zuletzt gemeldeter Standort / Verbleib" not in ended_detail
    active_asset = make_asset(manager, manager_client, asset.equipment_type, "TRANS-ACTIVE")
    active_loan = Loan.objects.create(
        asset=active_asset, member=ended, status="active",
        issued_at=now, due_at=now + timedelta(days=2), issued_by=manager,
    )
    active_detail = reserving_client.get(
        reverse("equipment:asset_detail", args=[active_asset.pk]),
    ).content.decode()
    assert ended.display_name in active_detail
    assert ended.street not in active_detail and ended.contact_email not in active_detail
    assert "Kontaktdaten nicht freigegeben" in active_detail
    assert ended_loan.pk and active_loan.pk

    # Cancel a reservation between id selection and row loading: no mis-pairing.
    pair_asset = make_asset(manager, manager_client, asset.equipment_type, "TRANS-PAIR")
    first_user, first_member, first_client = transfer_target("review-pair-first")
    second_user, second_member, second_client = transfer_target("review-pair-second")
    first_res = make_reservation(first_user, first_client, pair_asset, start_in_days=50)
    second_res = make_reservation(second_user, second_client, pair_asset, start_in_days=55)
    services.confirm_reservation(request, first_res.pk, expected=0)
    services.confirm_reservation(request, second_res.pk, expected=0)
    second_res.refresh_from_db()
    original_loader = selectors._reservations_by_asset
    cancelling_manager = manager

    def cancel_between(asset_ids, reservation_ids, moment):
        Reservation.objects.filter(pk=first_res.pk).update(
            status="cancelled", cancelled_by=cancelling_manager, cancelled_at=moment,
        )
        return original_loader(asset_ids, reservation_ids, moment)

    monkeypatch.setattr(selectors, "_reservations_by_asset", cancel_between)
    page = reserving_client.get(catalog_path)
    assert page.status_code == HTTPStatus.OK
    pair_row = next(row for row in page.context["assets"] if row["asset"].pk == pair_asset.pk)
    assert len(pair_row["reservations"]) == 1
    shown = pair_row["reservations"][0]
    assert shown["member"]["name"] == second_member.display_name
    assert shown["starts_at"] == second_res.starts_at
    assert first_member.display_name not in page.content.decode()


# --- Review hardening: offline telephone confirmation --------------------------


def test_offline_transfer_confirmation_requires_steward_decision_and_scopes(local_cms):
    request, manager, manager_client, asset, user, member, member_client = scenario(
        local_cms, "review-offline", verify=True,
    )
    offline_user, offline, _ = make_member("review-offline-target", online=False)
    loan = issue(request, asset, member, due=timezone.now() + timedelta(days=3))
    original_due = loan.due_at
    transfer = services.record_phone_loan_transfer(
        request, loan.pk, to_member_id=offline.pk, expected=loan.revision,
        note="Fernmuendliche Meldung",
    )
    assert transfer.status == "pending" and transfer.source == "phone"
    offline_client = Client()
    offline_client.force_login(offline_user)
    with pytest.raises(PermissionDenied):
        services.accept_loan_transfer(
            request_for(offline_user, offline_client), transfer.pk, expected=0,
        )

    no_equipment, no_equipment_client = account(
        "review-offline-no-equipment", MEMBERS_READ, MEMBERS_MANAGE,
    )
    with pytest.raises(PermissionDenied):
        services.confirm_loan_transfer_offline(
            request_for(no_equipment, no_equipment_client), transfer.pk,
            expected=0, note="Nachweis",
        )
    only_old, only_old_client, only_old_request = _scoped_member_manager(
        "review-offline-only-old", member,
    )
    with pytest.raises(PermissionDenied):
        services.confirm_loan_transfer_offline(
            only_old_request, transfer.pk, expected=0, note="Nachweis",
        )
    only_target, only_target_client, only_target_request = _scoped_member_manager(
        "review-offline-only-target", offline,
    )
    with pytest.raises(PermissionDenied):
        services.confirm_loan_transfer_offline(
            only_target_request, transfer.pk, expected=0, note="Nachweis",
        )
    admin_path = reverse("equipment_admin:loan_detail", args=[loan.pk])
    hidden = only_old_client.get(admin_path)
    assert hidden.status_code == HTTPStatus.OK
    assert "Offline-Übernahme durch Gerätewart dokumentieren" not in hidden.content.decode()
    assert only_old_client.post(admin_path, {
        "action": "transfer_offline_confirm", "transfer": str(transfer.pk),
        "expected": "0", "note": "Nachweis", "confirm": "on",
    }).status_code == HTTPStatus.FORBIDDEN

    with pytest.raises(ValidationError, match="Nachweis"):
        services.confirm_loan_transfer_offline(request, transfer.pk, expected=0, note="")
    with pytest.raises(ValidationError, match="inzwischen geändert"):
        services.confirm_loan_transfer_offline(request, transfer.pk, expected=9, note="Nachweis")
    offline.rights_suspended = True
    offline.save(update_fields=["rights_suspended"])
    with pytest.raises(ValidationError, match="ruhen"):
        services.confirm_loan_transfer_offline(
            request, transfer.pk, expected=0, note="Rueckruf bestaetigt",
        )
    offline.rights_suspended = False
    offline.save(update_fields=["rights_suspended"])

    page = manager_client.get(admin_path)
    assert page.status_code == HTTPStatus.OK
    content = page.content.decode()
    assert "Offline-Übernahme durch Gerätewart dokumentieren" in content
    assert "Nachweis der Übernahme" in content
    assert len(ids(content)) == len(set(ids(content)))
    strict = Client(enforce_csrf_checks=True)
    strict.force_login(manager)
    assert strict.post(admin_path, {
        "action": "transfer_offline_confirm", "transfer": str(transfer.pk),
        "expected": "0", "note": "Rueckruf bestaetigt", "confirm": "on",
    }).status_code == HTTPStatus.FORBIDDEN
    assert manager_client.post(admin_path, {
        "action": "transfer_offline_confirm", "transfer": str(transfer.pk),
        "expected": "0", "note": "Rueckruf bestaetigt",
    }).status_code == HTTPStatus.BAD_REQUEST

    confirmed = services.confirm_loan_transfer_offline(
        request, transfer.pk, expected=0, note="Rueckruf bestaetigt",
    )
    assert confirmed.status == "accepted" and confirmed.confirmed_offline is True
    assert confirmed.confirmation_note == "Rueckruf bestaetigt"
    assert confirmed.confirmed_by == manager and confirmed.confirmed_at is not None
    loan.refresh_from_db()
    assert loan.member == member and loan.due_at == original_due
    assert loan.events.filter(
        action="transfer_offline_confirmed",
    ).get().details["confirmation_note"] == "Rueckruf bestaetigt"
    audit = EquipmentAudit.objects.get(loan=loan, action="loan_transfer_offline_confirmed")
    assert audit.details["confirmation_note"] == "Rueckruf bestaetigt"
    assert audit.details["from_member_id"] == str(member.pk)
    assert audit.details["to_member_id"] == str(offline.pk)
    with pytest.raises(ValidationError, match="nicht mehr offen"):
        services.confirm_loan_transfer_offline(
            request, transfer.pk, expected=confirmed.revision, note="Doppelt",
        )
    # The separate steward relief decision is still required.
    services.decide_loan_transfer(
        request, transfer.pk, approve=True, reason="", expected=confirmed.revision,
    )
    loan.refresh_from_db()
    assert loan.member == offline and loan.due_at == original_due

    # Steward rejection after offline confirmation keeps the old responsibility.
    reject_asset = make_asset(manager, manager_client, asset.equipment_type, "OFF-REJ")
    reject_loan = issue(request, reject_asset, member, due=original_due)
    reject_transfer = services.record_phone_loan_transfer(
        request, reject_loan.pk, to_member_id=offline.pk, expected=reject_loan.revision,
    )
    confirmed_reject = services.confirm_loan_transfer_offline(
        request, reject_transfer.pk, expected=0, note="Telefonat",
    )
    services.decide_loan_transfer(
        request, reject_transfer.pk, approve=False, reason="Doch nicht uebernommen",
        expected=confirmed_reject.revision,
    )
    reject_loan.refresh_from_db()
    reject_transfer.refresh_from_db()
    assert reject_loan.member == member and reject_transfer.status == "rejected"

    # Old borrower cancellation after offline confirmation keeps responsibility.
    cancel_asset = make_asset(manager, manager_client, asset.equipment_type, "OFF-CANCEL")
    cancel_loan = issue(request, cancel_asset, member, due=original_due)
    cancel_transfer = services.record_phone_loan_transfer(
        request, cancel_loan.pk, to_member_id=offline.pk, expected=cancel_loan.revision,
    )
    confirmed_cancel = services.confirm_loan_transfer_offline(
        request, cancel_transfer.pk, expected=0, note="Telefonat",
    )
    services.cancel_loan_transfer(
        request_for(user, member_client), cancel_transfer.pk,
        expected=confirmed_cancel.revision, reason="",
    )
    cancel_loan.refresh_from_db()
    cancel_transfer.refresh_from_db()
    assert cancel_loan.member == member and cancel_transfer.status == "cancelled"
    del (
        manager, manager_client, no_equipment, no_equipment_client,
        offline_client, only_old, only_old_client, only_old_request,
        only_target, only_target_client, only_target_request,
    )


# --- Review hardening: reminders bound to borrower/cycle ----------------------


def test_done_reminder_does_not_block_new_borrower_same_cycle(local_cms):
    request, _, manager_client, asset, user, member, member_client = scenario(
        local_cms, "review-reminder-done", verify=True,
    )
    target_user, target, target_client = transfer_target("review-reminder-done-target")
    verify_email(target_user)
    due = timezone.now() + timedelta(hours=2)
    loan = issue(request, asset, member, due=due)
    with patch("notifications.mail.transport_ready", return_value=False):
        assert reminders.schedule_due() == 1
    old_soon = EquipmentNotice.objects.get(loan=loan, kind="loan_due_soon")
    assert old_soon.member == member
    services.record_manual_notice(
        request, old_soon.pk, note="Alt erledigt", decision=None, expected=loan.revision,
    )
    old_soon.refresh_from_db()
    assert old_soon.state == "done"
    with patch("notifications.mail.transport_ready", return_value=False):
        assert reminders.schedule_due() == 0

    transfer = services.report_loan_transfer(
        request_for(user, member_client), loan.pk, to_member_id=target.pk,
        expected=loan.revision,
    )
    services.accept_loan_transfer(
        request_for(target_user, target_client), transfer.pk, expected=0,
    )
    loan.refresh_from_db()
    services.decide_loan_transfer(request, transfer.pk, approve=True, reason="", expected=1)
    loan.refresh_from_db()
    assert loan.member == target
    old_soon.refresh_from_db()
    assert old_soon.state == "done" and old_soon.note == "Alt erledigt"
    assert old_soon.member == member

    with patch("notifications.mail.transport_ready", return_value=False):
        assert reminders.schedule_due() == 1
    fresh = EquipmentNotice.objects.get(
        loan=loan, kind="loan_due_soon", member=target, state="pending",
    )
    assert fresh.pk != old_soon.pk
    assert fresh.reminder_due_at == loan.due_at
    assert fresh.member == target
    old_soon.refresh_from_db()
    assert old_soon.state == "done"
    with patch("notifications.mail.transport_ready", return_value=False):
        assert reminders.schedule_due() == 0

    # Overdue cycle is also bound to the responsible borrower.
    overdue_asset = make_asset(request.user, manager_client, asset.equipment_type, "REM-OVERDUE")
    request_for_manager = request
    overdue_loan = issue(request_for_manager, overdue_asset, member, due=due)
    make_overdue(overdue_loan)
    with patch("notifications.mail.transport_ready", return_value=False):
        assert reminders.schedule_due() == 1
    old_overdue = EquipmentNotice.objects.get(loan=overdue_loan, kind="loan_overdue")
    services.record_manual_notice(
        request_for_manager, old_overdue.pk, note="Ueberfaellig erledigt",
        decision=None, expected=overdue_loan.revision,
    )
    overdue_transfer = services.report_loan_transfer(
        request_for(user, member_client), overdue_loan.pk, to_member_id=target.pk,
        expected=overdue_loan.revision,
    )
    services.accept_loan_transfer(
        request_for(target_user, target_client), overdue_transfer.pk, expected=0,
    )
    overdue_loan.refresh_from_db()
    services.decide_loan_transfer(
        request, overdue_transfer.pk, approve=True, reason="", expected=1,
    )
    overdue_loan.refresh_from_db()
    with patch("notifications.mail.transport_ready", return_value=False):
        assert reminders.schedule_due() == 1
    fresh_overdue = EquipmentNotice.objects.get(
        loan=overdue_loan, kind="loan_overdue", member=target, state="pending",
    )
    old_overdue.refresh_from_db()
    assert old_overdue.state == "done" and old_overdue.note == "Ueberfaellig erledigt"
    assert fresh_overdue.reminder_scheduled_for == old_overdue.reminder_scheduled_for
    assert fresh_overdue.member == target
    del manager_client, target_client


# --- Review hardening: due-date binding and URL loan binding ------------------


def test_transfer_confirmation_binds_due_date_loan_and_revision(local_cms):
    request, _, manager_client, asset, user, member, member_client = scenario(
        local_cms, "review-due", verify=True,
    )
    target_user, target, target_client = transfer_target("review-due-target")
    offline_user, offline, _ = make_member("review-due-offline", online=False)
    loan = issue(request, asset, member, due=timezone.now() + timedelta(days=3))
    transfer = services.report_loan_transfer(
        request_for(user, member_client), loan.pk, to_member_id=target.pk,
        expected=loan.revision,
    )
    assert transfer.due_at == loan.due_at and transfer.revision == 0
    loan.refresh_from_db()
    extension = services.request_loan_extension(
        request_for(user, member_client), loan.pk,
        proposed_due_at=loan.due_at + timedelta(days=2), expected=loan.revision,
    )
    loan.refresh_from_db()
    services.decide_loan_extension(
        request, extension.pk, loan_id=loan.pk, approve=True, reason="",
        expected=loan.revision,
    )
    loan.refresh_from_db()
    transfer.refresh_from_db()
    assert transfer.due_at == loan.due_at and transfer.revision == 1
    assert loan.member == member
    assert EquipmentAudit.objects.filter(loan=loan, action="loan_transfer_due_changed").exists()
    with pytest.raises(ValidationError, match="inzwischen geändert"):
        services.accept_loan_transfer(
            request_for(target_user, target_client), transfer.pk, expected=0,
        )
    with pytest.raises(PermissionDenied):
        services.accept_loan_transfer(
            request_for(target_user, target_client), transfer.pk,
            expected=1, loan_id=uuid4(),
        )
    services.accept_loan_transfer(
        request_for(target_user, target_client), transfer.pk,
        expected=1, loan_id=loan.pk,
    )
    loan.refresh_from_db()
    # A still-current extension invalidates an already accepted confirmation.
    second = services.request_loan_extension(
        request_for(user, member_client), loan.pk,
        proposed_due_at=loan.due_at + timedelta(days=2), expected=loan.revision,
    )
    loan.refresh_from_db()
    services.decide_loan_extension(
        request, second.pk, loan_id=loan.pk, approve=True, reason="",
        expected=loan.revision,
    )
    loan.refresh_from_db()
    transfer.refresh_from_db()
    assert transfer.status == "pending" and transfer.revision == 3
    assert transfer.due_at == loan.due_at
    with pytest.raises(ValidationError):
        services.decide_loan_transfer(
            request, transfer.pk, approve=True, reason="", expected=2, loan_id=loan.pk,
        )
    with pytest.raises(ValidationError, match="zuerst bestätigen"):
        services.decide_loan_transfer(
            request, transfer.pk, approve=True, reason="", expected=3, loan_id=loan.pk,
        )
    services.accept_loan_transfer(
        request_for(target_user, target_client), transfer.pk,
        expected=3, loan_id=loan.pk,
    )
    transfer.refresh_from_db()
    services.decide_loan_transfer(
        request, transfer.pk, approve=True, reason="",
        expected=transfer.revision, loan_id=loan.pk,
    )
    loan.refresh_from_db()
    assert loan.member == target

    # Offline confirmation is also bound to the current due date and reset on change.
    offline_asset = make_asset(request.user, manager_client, asset.equipment_type, "DUE-OFF")
    offline_loan = issue(request, offline_asset, member, due=timezone.now() + timedelta(days=3))
    offline_transfer = services.record_phone_loan_transfer(
        request, offline_loan.pk, to_member_id=offline.pk, expected=offline_loan.revision,
    )
    offline_loan.refresh_from_db()
    offline_extension = services.request_loan_extension(
        request_for(user, member_client), offline_loan.pk,
        proposed_due_at=offline_loan.due_at + timedelta(days=1),
        expected=offline_loan.revision,
    )
    offline_loan.refresh_from_db()
    services.decide_loan_extension(
        request, offline_extension.pk, loan_id=offline_loan.pk, approve=True,
        reason="", expected=offline_loan.revision,
    )
    offline_loan.refresh_from_db()
    offline_transfer.refresh_from_db()
    assert offline_transfer.revision == 1 and offline_transfer.due_at == offline_loan.due_at
    with pytest.raises(ValidationError, match="inzwischen geändert"):
        services.confirm_loan_transfer_offline(
            request, offline_transfer.pk, expected=0, note="Alt",
        )
    confirmed = services.confirm_loan_transfer_offline(
        request, offline_transfer.pk, expected=1, note="Telefonat",
        loan_id=offline_loan.pk,
    )
    assert confirmed.status == "accepted" and confirmed.confirmed_offline is True
    offline_loan.refresh_from_db()
    offline_extension_two = services.request_loan_extension(
        request_for(user, member_client), offline_loan.pk,
        proposed_due_at=offline_loan.due_at + timedelta(days=1),
        expected=offline_loan.revision,
    )
    offline_loan.refresh_from_db()
    services.decide_loan_extension(
        request, offline_extension_two.pk, loan_id=offline_loan.pk, approve=True,
        reason="", expected=offline_loan.revision,
    )
    offline_loan.refresh_from_db()
    offline_transfer.refresh_from_db()
    assert offline_transfer.status == "pending"
    assert offline_transfer.confirmed_offline is False
    assert offline_transfer.confirmation_note == ""
    assert offline_transfer.due_at == offline_loan.due_at
    with pytest.raises(ValidationError, match="zuerst bestätigen"):
        services.decide_loan_transfer(
            request, offline_transfer.pk, approve=True, reason="",
            expected=offline_transfer.revision, loan_id=offline_loan.pk,
        )

    # Direct due-date drift also fails closed even without a revision bump.
    drift_asset = make_asset(request.user, manager_client, asset.equipment_type, "DUE-DRIFT")
    drift_loan = issue(request, drift_asset, member, due=timezone.now() + timedelta(days=3))
    drift_transfer = services.report_loan_transfer(
        request_for(user, member_client), drift_loan.pk, to_member_id=target.pk,
        expected=drift_loan.revision,
    )
    Loan.objects.filter(pk=drift_loan.pk).update(
        due_at=drift_loan.due_at + timedelta(hours=5),
    )
    with pytest.raises(ValidationError, match="Frist"):
        services.accept_loan_transfer(
            request_for(target_user, target_client), drift_transfer.pk, expected=0,
        )

    # Admin POST transfer IDs must belong to the loan in the URL.
    other_asset = make_asset(request.user, manager_client, asset.equipment_type, "DUE-OTHER")
    other_loan = issue(request, other_asset, member, due=timezone.now() + timedelta(days=3))
    other_path = reverse("equipment_admin:loan_detail", args=[other_loan.pk])
    decision_data = {
        "action": "transfer_decision", "transfer": str(drift_transfer.pk),
        "outcome": "approve", "reason": "", "expected": str(drift_transfer.revision),
        "confirm": "yes",
    }
    assert manager_client.post(other_path, decision_data).status_code == HTTPStatus.FORBIDDEN
    offline_data = {
        "action": "transfer_offline_confirm", "transfer": str(drift_transfer.pk),
        "expected": str(drift_transfer.revision), "note": "Falsch",
        "confirm": "yes",
    }
    assert manager_client.post(other_path, offline_data).status_code == HTTPStatus.FORBIDDEN
    drift_transfer.refresh_from_db()
    assert drift_transfer.status == "pending"
    del manager_client, target_client, offline_user


# --- Review hardening: A -> B -> A non-overlapping responsibility windows -----


def test_return_transfer_chain_keeps_non_overlapping_responsibility_windows(local_cms):
    request, _, manager_client, asset, user, member, member_client = scenario(
        local_cms, "review-return", verify=True,
    )
    target_user, target, target_client = transfer_target("review-return-target")
    loan = issue(request, asset, member, due=timezone.now() + timedelta(days=3))
    a_extension = services.request_loan_extension(
        request_for(user, member_client), loan.pk,
        proposed_due_at=loan.due_at + timedelta(days=1), expected=loan.revision,
    )
    loan.refresh_from_db()
    services.decide_loan_extension(
        request, a_extension.pk, loan_id=loan.pk, approve=True, reason="",
        expected=loan.revision,
    )
    loan.refresh_from_db()
    first = services.report_loan_transfer(
        request_for(user, member_client), loan.pk, to_member_id=target.pk,
        expected=loan.revision,
    )
    services.accept_loan_transfer(
        request_for(target_user, target_client), first.pk, expected=0,
    )
    services.decide_loan_transfer(request, first.pk, approve=True, reason="", expected=1)
    first.refresh_from_db()
    loan.refresh_from_db()
    b_extension = services.request_loan_extension(
        request_for(target_user, target_client), loan.pk,
        proposed_due_at=loan.due_at + timedelta(days=1), expected=loan.revision,
    )
    loan.refresh_from_db()
    services.decide_loan_extension(
        request, b_extension.pk, loan_id=loan.pk, approve=False,
        reason="B Zeitraum Ablehnung", expected=loan.revision,
    )
    loan.refresh_from_db()
    back = services.report_loan_transfer(
        request_for(target_user, target_client), loan.pk, to_member_id=member.pk,
        expected=loan.revision,
    )
    services.accept_loan_transfer(
        request_for(user, member_client), back.pk, expected=0,
    )
    services.decide_loan_transfer(request, back.pk, approve=True, reason="", expected=1)
    back.refresh_from_db()
    loan.refresh_from_db()
    assert loan.member == member

    a_intervals = selectors.member_responsibility_intervals(loan, member)
    assert len(a_intervals) == 2
    assert a_intervals[0][0] == loan.issued_at
    assert a_intervals[0][1] == first.decided_at
    assert a_intervals[1][0] == back.decided_at
    assert a_intervals[1][1] is None
    assert a_intervals[0][1] <= a_intervals[1][0]
    b_intervals = selectors.member_responsibility_intervals(loan, target)
    assert len(b_intervals) == 1
    assert b_intervals[0] == (first.decided_at, back.decided_at)
    assert b_intervals[0][0] < b_intervals[0][1]

    loan_path = reverse("equipment:member_loan_detail", args=[loan.pk])
    a_page = member_client.get(loan_path)
    assert a_page.status_code == HTTPStatus.OK
    assert a_page.context["is_current_borrower"] is True
    a_extensions = [extension.pk for extension in a_page.context["extensions"]]
    assert a_extension.pk in a_extensions and b_extension.pk not in a_extensions
    assert "B Zeitraum Ablehnung" not in a_page.content.decode()
    assert "Entlastungsnachweis" not in a_page.content.decode()

    b_page = target_client.get(loan_path)
    assert b_page.status_code == HTTPStatus.OK
    assert b_page.context["is_current_borrower"] is False
    b_extensions = [extension.pk for extension in b_page.context["extensions"]]
    assert b_extension.pk in b_extensions and a_extension.pk not in b_extensions
    assert "Entlastungsnachweis" in b_page.content.decode()
    del manager_client, target_client


# --- Review hardening: target search filters eligibility before limit --------


def test_eligible_transfer_target_search_filters_before_limit_without_n_plus_one(local_cms):
    request, _, manager_client, asset, _, member, member_client = scenario(
        local_cms, "review-search", verify=True,
    )
    loan = issue(request, asset, member, due=timezone.now() + timedelta(days=3))
    ineligible = []
    for index in range(2):
        _, blocked, _ = make_member(f"ZielsucheBlocked{index}", rights_suspended=True)
        blocked.given_names = "Kandidat"
        blocked.family_name = f"ZielsucheA{index}"
        blocked.save(update_fields=["given_names", "family_name"])
        ineligible.append(blocked)
    eligible_user, eligible, _ = make_member("ZielsucheGut")
    eligible.given_names = "Kandidat"
    eligible.family_name = "ZielsucheGut"
    eligible.save(update_fields=["given_names", "family_name"])

    def lookup():
        with CaptureQueriesContext(connection) as captured:
            targets = selectors.eligible_transfer_targets(
                Member.objects.all(), exclude_member=member,
                search="Zielsuche", limit=20,
            )
        return [target.pk for target in targets], len(captured)

    small_targets, small_queries = lookup()
    assert small_targets == [eligible.pk]
    for index in range(2, 62):
        _, blocked, _ = make_member(f"ZielsucheBlocked{index}", rights_suspended=True)
        blocked.given_names = "Kandidat"
        blocked.family_name = f"ZielsucheA{index:03d}"
        blocked.save(update_fields=["given_names", "family_name"])
        ineligible.append(blocked)
    large_targets, large_queries = lookup()
    assert large_targets == [eligible.pk]
    assert large_queries == small_queries
    assert large_queries <= 5

    detail_path = reverse("equipment:member_loan_detail", args=[loan.pk])
    search = member_client.get(detail_path, {"q": "Zielsuche"})
    assert search.status_code == HTTPStatus.OK
    assert [row.pk for row in search.context["target_members"]] == [eligible.pk]
    del manager_client, eligible_user


# --- Review hardening: issue free texts, reservation scope, public location ---


def test_linked_reservation_time_requires_original_member_scope(local_cms):
    request, _, manager_client, asset, user, member, member_client = scenario(
        local_cms, "review-reservation-scope", verify=True,
    )
    reservation = make_reservation(
        user, member_client, asset, days=2, start_in_days=1,
    )
    services.confirm_reservation(request, reservation.pk, expected=0)
    reservation.refresh_from_db()
    loan = issue(
        request, asset, member, due=reservation.starts_at + timedelta(hours=2),
        reservation_id=reservation.pk,
    )
    target_user, target, target_client = transfer_target("review-reservation-target")
    transfer = services.report_loan_transfer(
        request_for(user, member_client), loan.pk, to_member_id=target.pk,
        expected=loan.revision,
    )
    services.accept_loan_transfer(
        request_for(target_user, target_client), transfer.pk, expected=0,
    )
    services.decide_loan_transfer(request, transfer.pk, approve=True, reason="", expected=1)
    loan.refresh_from_db()
    reservation_time = timezone.localtime(reservation.starts_at).strftime("%d.%m.%Y %H:%M")
    admin_path = reverse("equipment_admin:loan_detail", args=[loan.pk])
    _, only_b_client, _ = _scoped_member_manager(
        "review-res-only-b", target, extra_codes=(RESERVATION,),
    )
    only_b_page = only_b_client.get(admin_path)
    assert only_b_page.status_code == HTTPStatus.OK
    assert only_b_page.context["can_view_reservation"] is False
    assert reservation_time not in only_b_page.content.decode()
    _, both_client, _ = _scoped_member_manager(
        "review-res-both", member, target, extra_codes=(RESERVATION,),
    )
    both_page = both_client.get(admin_path)
    assert both_page.status_code == HTTPStatus.OK
    assert both_page.context["can_view_reservation"] is True
    assert reservation_time in both_page.content.decode()
    del manager_client, target_client


def test_explicit_public_location_is_shown_while_private_storage_stays_hidden(local_cms):
    request, manager, manager_client, asset, _, _, _ = scenario(
        local_cms, "review-public-location", verify=True,
    )
    asset.storage_location = "Private Altadresse"
    asset.public_location = "Oeffentlicher Parkplatz"
    asset.save(update_fields=["storage_location", "public_location"])
    asset_path = reverse("equipment_admin:asset_detail", args=[asset.pk])
    admin_page = manager_client.get(asset_path)
    assert admin_page.status_code == HTTPStatus.OK
    assert 'name="public_location"' in admin_page.content.decode()
    saved = manager_client.post(asset_path, {
        "action": "save",
        "equipment_type_id": str(asset.equipment_type_id),
        "inventory_number": asset.inventory_number,
        "description": asset.description,
        "condition": asset.condition,
        "accessories": asset.accessories,
        "storage_location": asset.storage_location,
        "public_location": "Neuer oeffentlicher Ort",
        "max_loan_days": "",
        "expected": asset.revision,
    })
    assert saved.status_code == HTTPStatus.FOUND
    asset.refresh_from_db()
    assert asset.public_location == "Neuer oeffentlicher Ort"
    assert asset.storage_location == "Private Altadresse"
    _, _, reader_client = make_member("review-public-location-reader")
    for url in (
        reverse("equipment:catalog"),
        reverse("equipment:asset_detail", args=[asset.pk]),
    ):
        content = reader_client.get(url).content.decode()
        assert "Neuer oeffentlicher Ort" in content
        assert "Öffentlicher Standort" in content
        assert "Private Altadresse" not in content
    del manager_client


# --- Review hardening: portal tasks for takeovers and relief decisions --------


def test_portal_tasks_for_member_takeover_and_steward_relief(local_cms):
    from website import portal

    request, manager, manager_client, asset, user, member, member_client = scenario(
        local_cms, "review-portal-transfers", verify=True,
    )
    target_user, target, target_client = transfer_target("review-portal-target")
    verify_email(target_user)
    loan = issue(request, asset, member, due=timezone.now() + timedelta(days=3))
    transfer = services.report_loan_transfer(
        request_for(user, member_client), loan.pk, to_member_id=target.pk,
        expected=loan.revision,
    )

    def dashboard_tasks(response):
        assert response.status_code == HTTPStatus.OK
        return {
            item.title: item.task_count
            for section in response.context["dashboard_sections"]
            if section.title == "Offene Aufgaben"
            for item in section.items
        }

    def portal_task_map(target_request):
        return {
            key: (source, count)
            for key, source, count in portal.pending_tasks(target_request)
            if key.startswith("equipment-")
        }

    loan_list_path = reverse("equipment_admin:loan_list") + "?weiterverleihungen=1"
    target_page = target_client.get(reverse("accounts:home"))
    assert dashboard_tasks(target_page) == {"Offene Geräteübernahmen": 1}
    assert reverse("equipment:my_transfers") in target_page.content.decode()
    manager_request = request_for(manager, manager_client)
    assert "equipment-loan_transfers" not in portal_task_map(manager_request)
    # Pending takeover is not an actionable steward decision.
    pending_page = manager_client.get(loan_list_path)
    assert pending_page.status_code == HTTPStatus.OK
    assert pending_page.context["page"].paginator.count == 0

    services.accept_loan_transfer(
        request_for(target_user, target_client), transfer.pk, expected=0,
    )
    assert "Offene Geräteübernahmen" not in dashboard_tasks(
        target_client.get(reverse("accounts:home")),
    )
    _, only_a_client, only_a_request = _scoped_member_manager(
        "review-portal-only-a", member,
    )
    _, only_b_client, only_b_request = _scoped_member_manager(
        "review-portal-only-b", target,
    )
    _, both_client, both_request = _scoped_member_manager(
        "review-portal-both", member, target,
    )
    assert "equipment-loan_transfers" not in portal_task_map(only_a_request)
    assert "equipment-loan_transfers" not in portal_task_map(only_b_request)
    assert only_a_client.get(loan_list_path).context["page"].paginator.count == 0
    assert only_b_client.get(loan_list_path).context["page"].paginator.count == 0
    with CaptureQueriesContext(connection) as baseline_queries:
        branch_tasks = portal_task_map(both_request)
    assert branch_tasks["equipment-loan_transfers"][1] == 1
    source, _ = branch_tasks["equipment-loan_transfers"]
    assert source.route == "equipment_admin:loan_list"
    assert source.query == "?weiterverleihungen=1"
    with CaptureQueriesContext(connection) as list_baseline_queries:
        branch_list = both_client.get(loan_list_path)
    assert [row.pk for row in branch_list.context["page"]] == [loan.pk]
    assert branch_list.context["page"].paginator.count == 1

    # Hidden foreign accepted transfers do not increase the scoped count.
    other_asset = make_asset(request.user, manager_client, asset.equipment_type, "PORTAL-OTHER")
    other_user, other_member, other_client = transfer_target("review-portal-other-a")
    other_target_user, other_target, other_target_client = transfer_target("review-portal-other-b")
    other_loan = issue(request, other_asset, other_member, due=timezone.now() + timedelta(days=3))
    other_transfer = services.report_loan_transfer(
        request_for(other_user, other_client), other_loan.pk, to_member_id=other_target.pk,
        expected=other_loan.revision,
    )
    services.accept_loan_transfer(
        request_for(other_target_user, other_target_client), other_transfer.pk, expected=0,
    )
    global_tasks = portal_task_map(request_for(manager, manager_client))
    assert global_tasks["equipment-loan_transfers"][1] == 2
    global_list = manager_client.get(loan_list_path)
    assert global_list.context["page"].paginator.count == 2
    assert {row.pk for row in global_list.context["page"]} == {loan.pk, other_loan.pk}
    with CaptureQueriesContext(connection) as grown_queries:
        assert portal_task_map(both_request)["equipment-loan_transfers"][1] == 1
    assert len(grown_queries) <= len(baseline_queries) + 1
    with CaptureQueriesContext(connection) as list_grown_queries:
        scoped_list = both_client.get(loan_list_path)
    assert [row.pk for row in scoped_list.context["page"]] == [loan.pk]
    assert scoped_list.context["page"].paginator.count == 1
    assert len(list_grown_queries) <= len(list_baseline_queries) + 1

    transfer.refresh_from_db()
    services.decide_loan_transfer(
        request, transfer.pk, approve=True, reason="",
        expected=transfer.revision, loan_id=loan.pk,
    )
    assert "equipment-loan_transfers" not in portal_task_map(both_request)
    del (
        manager, manager_client, target_client, only_a_client, only_b_client,
        both_client, other_client, other_target_client,
    )


def test_member_takeover_task_and_action_require_current_eligibility(local_cms):
    from members.models import MembershipStatusPeriod, MembershipTypeVersion
    from website import portal

    request, manager, manager_client, asset, user, member, member_client = scenario(
        local_cms, "review-member-eligibility", verify=True,
    )
    target_user, target, target_client = transfer_target("review-elig-target")
    verify_email(target_user)
    loan = issue(request, asset, member, due=timezone.now() + timedelta(days=3))
    transfer = services.report_loan_transfer(
        request_for(user, member_client), loan.pk, to_member_id=target.pk,
        expected=loan.revision,
    )

    def member_task_count():
        return {
            key: count for key, _, count in portal.pending_tasks(
                request_for(target_user, target_client),
            ) if key == "equipment-member_transfers"
        }.get("equipment-member_transfers", 0)

    def assert_task_and_action(expected, *, page_status=HTTPStatus.OK):
        assert selectors.pending_member_transfer_count_for_user(target_user) == expected
        assert member_task_count() == expected
        page = target_client.get(reverse("equipment:my_transfers"))
        assert page.status_code == page_status
        if expected and page_status == HTTPStatus.OK:
            assert "Übernahme bestätigen" in page.content.decode()
            assert page.context["page"][0].can_act is True
        elif page_status == HTTPStatus.OK:
            content = page.content.decode()
            assert "Übernahme bestätigen" not in content
            assert "Ablehnen" not in content
            assert page.context["page"][0].can_act is False

    assert_task_and_action(1)

    target.rights_suspended = True
    target.save(update_fields=["rights_suspended"])
    assert_task_and_action(0)
    with pytest.raises(ValidationError, match="ruhen"):
        services.accept_loan_transfer(
            request_for(target_user, target_client), transfer.pk, expected=0,
        )
    with pytest.raises(ValidationError, match="ruhen"):
        services.reject_loan_transfer_by_target(
            request_for(target_user, target_client), transfer.pk, expected=0,
        )
    denied = target_client.post(reverse("equipment:my_transfers"), {
        "action": "accept", "transfer": str(transfer.pk), "loan": str(loan.pk),
        "expected": "0", "confirm": "yes",
    })
    assert denied.status_code == HTTPStatus.BAD_REQUEST
    transfer.refresh_from_db()
    assert transfer.status == "pending"
    target.rights_suspended = False
    target.save(update_fields=["rights_suspended"])
    assert_task_and_action(1)

    MembershipTypeVersion.objects.filter(equipment_loans_eligible=True).update(
        equipment_loans_eligible=False,
    )
    assert_task_and_action(0)
    with pytest.raises(ValidationError, match="nicht freigegeben"):
        services.accept_loan_transfer(
            request_for(target_user, target_client), transfer.pk, expected=0,
        )
    MembershipTypeVersion.objects.filter(equipment_loans_eligible=False).update(
        equipment_loans_eligible=True,
    )
    assert_task_and_action(1)

    MembershipStatusPeriod.objects.filter(member=target).update(status="ended")
    assert_task_and_action(0, page_status=HTTPStatus.FORBIDDEN)
    MembershipStatusPeriod.objects.filter(member=target).update(status="active")
    assert_task_and_action(1)

    Member.objects.filter(pk=target.pk).update(archived_at=timezone.now())
    assert_task_and_action(0, page_status=HTTPStatus.FORBIDDEN)
    Member.objects.filter(pk=target.pk).update(archived_at=None)
    assert_task_and_action(1)

    with CaptureQueriesContext(connection) as baseline_queries:
        assert selectors.pending_member_transfer_count_for_user(target_user) == 1
    for index in range(6):
        other_user, other_member, other_client = make_member(f"review-elig-other-{index}")
        _, other_target, _ = make_member(f"review-elig-target-{index}")
        other_asset = make_asset(
            request.user, manager_client, asset.equipment_type, f"ELIG-{index}",
        )
        other_loan = issue(
            request, other_asset, other_member, due=timezone.now() + timedelta(days=3),
        )
        services.report_loan_transfer(
            request_for(other_user, other_client), other_loan.pk,
            to_member_id=other_target.pk, expected=other_loan.revision,
        )
    with CaptureQueriesContext(connection) as grown_queries:
        assert selectors.pending_member_transfer_count_for_user(target_user) == 1
    assert len(grown_queries) == len(baseline_queries) == 1
    _, unrelated_user, _ = make_member("review-elig-unrelated")
    assert selectors.pending_member_transfer_count_for_user(unrelated_user) == 0


def test_migration_due_audit_displays_automatic_migration_and_keeps_historical_ids(local_cms):
    request, manager, manager_client, asset, _, member, _ = scenario(
        local_cms, "review-migration-audit", verify=True,
    )
    loan = issue(request, asset, member, due=timezone.now() + timedelta(days=3))
    EquipmentAudit.objects.create(
        loan=loan, actor=None, action="loan_transfer_due_changed",
        details={
            "transfer_id": str(uuid4()),
            "from_member_id": str(member.pk),
            "member_id": str(member.pk),
            "due_at": loan.due_at.isoformat(),
            "revision": 1,
            "previous_status": "accepted",
            "reported_by_id": "7",
            "confirmed_by_id": "8",
            "automatic_migration": True,
            "migration": "0006_b06_transfer_due_binding",
        },
    )
    manager_request = request_for(manager, manager_client)
    _, entries = audit_history.paginated_audit(
        manager_request, selectors.audit_queryset(manager_request, loan=loan),
    )
    entry = next(
        item for item in entries
        if item["title"] == "Weiterverleihung wegen Friständerung zurückgesetzt"
    )
    assert entry["actor"] == "Automatische Migration"
    notes = {note["label"]: note["value"] for note in entry["notes"]}
    assert notes["Herkunft"] == "Automatische Migration"
    assert notes["Vorheriger Status"] == "Vom neuen Ausleiher bestätigt"
    assert "Konto #7" not in entry["actor"]
    del manager_client


# --- Migration / constraints --------------------------------------------------


def test_transfer_constraints_and_unique_open(local_cms):
    request, manager, manager_client, asset, user, member, member_client = scenario(
        local_cms, "transfer-constraint", verify=True,
    )
    loan = issue(request, asset, member, due=timezone.now() + timedelta(days=3))
    _, target, target_client = transfer_target("transfer-constraint-target")
    first = services.report_loan_transfer(
        request_for(user, member_client), loan.pk, to_member_id=target.pk, expected=0,
    )
    from django.db import IntegrityError, transaction

    with pytest.raises(IntegrityError) as conflict, transaction.atomic():
        LoanTransfer.objects.create(
            loan=loan, from_member=member, to_member=target, due_at=loan.due_at,
            status="pending", source="web", reported_by=manager,
        )
    assert conflict.value.__cause__.diag.constraint_name == "equipment_loan_transfer_one_open"
    with pytest.raises(IntegrityError) as distinct, transaction.atomic():
        LoanTransfer.objects.create(
            loan=loan, from_member=member, to_member=member, due_at=loan.due_at,
            status="rejected", source="web", reported_by=manager,
            decided_by=manager, decided_at=timezone.now(), decision_reason="Test",
        )
    assert distinct.value.__cause__.diag.constraint_name == "equipment_loan_transfer_members_distinct"
    assert first.status == "pending"
    del manager, manager_client, target_client
