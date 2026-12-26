"""PostgreSQL integration tests for equipment issue, return, extension and overdue (#87)."""
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from http import HTTPStatus
from threading import Barrier
from uuid import uuid4

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, close_old_connections, connection, transaction
from django.test import Client, RequestFactory
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import DirectPermissionGrant
from accounts.permissions import PermissionCode
from equipment import reminders, selectors, services
from equipment.models import (
    EquipmentAsset,
    EquipmentAudit,
    EquipmentNotice,
    Loan,
    LoanExtension,
    Reservation,
    ReservationExtension,
)
from notifications import outbox
from notifications.models import OutboxMessage
from website import portal

from .helpers import account
from .performance_fixtures import seed_members, seed_news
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

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]

ISSUE = PermissionCode.EQUIPMENT_LOAN_ISSUE
RETURN = PermissionCode.EQUIPMENT_LOAN_RETURN
MAX_LOAN_QUERIES = 120
MAIL_PAIR = 2
REVISION_AFTER_APPROVAL = 2
TWO_NOTICES = 2
# +1 bounded AnnualCycleVersion visibility query for non-finance responsible
# roles on the dashboard task list (#124, documented in FINANCE_CLOSE_IMPLEMENTATION.md).
DASHBOARD_QUERY_BUDGET = 76
CONFLICT_COUNT = 30


def scenario(local_cms, name="loan", *,
             codes=(INVENTORY, RESERVATION, ISSUE, RETURN, MEMBERS_READ, MEMBERS_MANAGE),
             verify=False):
    from members.models import MembershipType

    MembershipType.objects.get_or_create(key="ORDINARY", defaults={"name": "Synthetischer Testtyp"})
    manager, client = account(f"{name}-steward", *codes)
    make_loans(True, actor=manager)
    type_ = make_type(manager, client)
    asset = make_asset(manager, client, type_)
    user, member, member_client = make_member(f"{name}-member")
    if verify:
        verify_email(user)
    return request_for(manager, client), manager, client, asset, user, member, member_client


_MISSING = object()


def issue(request, asset, member, **options):
    due = options.pop("due", _MISSING)
    if due is _MISSING:
        due = timezone.now() + timedelta(days=3)
    reservation_id = options.pop("reservation_id", None)
    confirm = options.pop("confirm", False)
    condition = options.pop("condition", "")
    accessories = options.pop("accessories", "")
    note = options.pop("note", "")
    if options:
        raise TypeError(f"Unbekannte Ausleihoptionen: {sorted(options)}")
    return services.issue_loan(
        request, asset_id=asset.pk, member_id=member.pk, due_at=due,
        reservation_id=reservation_id, confirm_reservation_overlap=confirm,
        condition=condition, accessories=accessories, note=note,
    )


def confirmed(request, member_client, asset, member, **options):
    start_in_days = options.get("start_in_days", 10)
    days = options.get("days", 2)
    row = make_reservation(member.user, member_client, asset, start_in_days=start_in_days, days=days)
    return services.confirm_reservation(request, row.pk, expected=0)


def make_overdue(loan, *, now=None):
    now = now or timezone.now()
    Loan.objects.filter(pk=loan.pk).update(
        issued_at=now - timedelta(days=3), due_at=now - timedelta(hours=1),
    )
    loan.refresh_from_db()
    return loan


# --- Issue without/with reservation -------------------------------------------


def test_issue_offline_and_notification_basics(local_cms, mailoutbox):
    request, manager, manager_client, asset, user, member, _ = scenario(
        local_cms, "issue-basic", verify=True,
    )
    due = timezone.now() + timedelta(days=4)
    loan = issue(request, asset, member, due=due, condition="gut", accessories="Sieb", note="Ausgabe")
    assert loan.status == "active" and loan.issued_by == manager and loan.due_at == due
    assert loan.issued_at < due and loan.returned_at is None and loan.revision == 0
    events = list(loan.events.order_by("created_at", "pk"))
    assert [event.action for event in events] == ["issued"]
    assert events[0].actor == manager and events[0].details["due_at"] == due.isoformat()
    audit = EquipmentAudit.objects.get(loan=loan, action="loan_issued")
    assert audit.details["reservation_overlap_confirmed"] is False
    notice = EquipmentNotice.objects.get(loan=loan, kind="loan_issued")
    assert notice.mail_event is not None and notice.recipient_kind == "member"
    job = OutboxMessage.objects.get(pk=notice.mail_event)
    payload = outbox.decode(job)
    assert payload["kind"] == "loan_issued" and payload["loan_id"] == str(loan.pk)
    assert payload["context"] == {"path": reverse("equipment:my_loans")}
    assert outbox.delivery_allowed(job, payload)
    assert outbox.run_batch() == {"sent": 1}
    assert len(mailoutbox) == 1
    assert "meinen Ausleihen" in mailoutbox[0].alternatives[0][0]
    assert asset.status == "available"

    offline = make_member("issue-basic-offline", online=False)[1]
    other_asset = make_asset(manager, manager_client, asset.equipment_type, "OFF-1")
    offline_loan = issue(request, other_asset, offline)
    notice = EquipmentNotice.objects.get(loan=offline_loan, kind="loan_issued")
    assert notice.mail_event is None and notice.state == "pending"
    with pytest.raises(ValidationError, match="bereits ausgegeben"):
        issue(request, other_asset, offline)


def test_issue_validation_due_duration_eligibility_status_and_scopes(local_cms):
    request, manager, client, asset, _, member, _ = scenario(local_cms, "issue-invalid")
    now = timezone.now()
    for due in (None, now.replace(tzinfo=None), now - timedelta(minutes=1)):
        with pytest.raises(ValidationError):
            issue(request, asset, member, due=due)

    EquipmentAsset.objects.filter(pk=asset.pk).update(max_loan_days=2)
    asset.refresh_from_db()
    with pytest.raises(ValidationError, match="Höchstleihdauer"):
        issue(request, asset, member, due=now + timedelta(days=3))
    EquipmentAsset.objects.filter(pk=asset.pk).update(max_loan_days=None)
    asset.refresh_from_db()

    from equipment.eligibility import member_loans_eligible
    from members.models import MembershipTypeVersion

    MembershipTypeVersion.objects.filter(equipment_loans_eligible=True).update(
        equipment_loans_eligible=False,
    )
    with pytest.raises(ValidationError, match="nicht freigegeben"):
        issue(request, asset, member)
    assert not member_loans_eligible(member, timezone.localdate())

    MembershipTypeVersion.objects.filter(equipment_loans_eligible=False).update(
        equipment_loans_eligible=True,
    )
    EquipmentAsset.objects.filter(pk=asset.pk).update(status="maintenance", status_reason="Defekt")
    asset.refresh_from_db()
    with pytest.raises(ValidationError, match="nicht verfügbar"):
        issue(request, asset, member)
    EquipmentAsset.objects.filter(pk=asset.pk).update(status="available", status_reason="")
    asset.refresh_from_db()

    issue_only_user, issue_only_client = account("issue-no-member-scope", ISSUE)
    with pytest.raises(PermissionDenied):
        issue(request_for(issue_only_user, issue_only_client), asset, member)
    other_type = make_type(manager, client, "Fremdtyp")
    other_asset = make_asset(manager, client, other_type, "OTHER-1")
    with pytest.raises(PermissionDenied):
        issue(request_for(issue_only_user, issue_only_client), other_asset, member)
    scoped_user, scoped_client = account(
        "issue-scoped-foreign", ISSUE, MEMBERS_READ, scope=("equipment", str(asset.equipment_type_id)),
    )
    with pytest.raises(PermissionDenied):
        issue(request_for(scoped_user, scoped_client), other_asset, member)
    no_mfa, no_mfa_client = account("issue-no-mfa", ISSUE, MEMBERS_READ, MEMBERS_MANAGE)
    no_mfa.mfa_device.delete()
    with pytest.raises(PermissionDenied):
        issue(request_for(no_mfa, no_mfa_client), asset, member)


def test_issue_from_reservation_is_consumed_and_reuse_rejected(local_cms):
    request, _, _, asset, _, member, member_client = scenario(local_cms, "issue-res-used-res")
    reservation = confirmed(request, member_client, asset, member, start_in_days=1, days=2)
    due = reservation.ends_at
    loan = issue(request, asset, member, due=due, reservation_id=reservation.pk)
    assert loan.reservation_id == reservation.pk
    reservation.refresh_from_db()
    assert reservation.status == "confirmed"
    services.return_loan(request, loan.pk, expected=loan.revision, condition="ok")
    loan.refresh_from_db()
    with pytest.raises(ValidationError, match="bereits eine Ausleihe"):
        issue(request, asset, member, due=due, reservation_id=reservation.pk)
    with pytest.raises(ValidationError, match="übernommen"):
        services.cancel_reservation(request, reservation.pk, reason="Test", expected=1)


def test_issue_from_reservation_matching_and_overlap_confirmation(local_cms):
    request, _, manager_client, asset, user, member, member_client = scenario(local_cms, "issue-res")
    other_user, other_member, other_client = make_member("issue-res-other")
    requested = make_reservation(member.user, member_client, asset, start_in_days=25, days=1)
    with pytest.raises(ValidationError, match="bestätigt"):
        issue(request, asset, member, reservation_id=requested.pk)
    other_reservation = make_reservation(other_user, other_client, asset, start_in_days=20, days=1)
    with pytest.raises(ValidationError, match="passt nicht"):
        issue(request, asset, member, reservation_id=other_reservation.pk)
    services.confirm_reservation(request, other_reservation.pk, expected=0)
    with pytest.raises(ValidationError, match="passt nicht"):
        issue(request, asset, member, reservation_id=other_reservation.pk)

    expired = confirmed(request, member_client, asset, member, start_in_days=30, days=1)
    now = timezone.now()
    Reservation.objects.filter(pk=expired.pk).update(
        starts_at=now - timedelta(days=2), ends_at=now - timedelta(days=1),
    )
    with pytest.raises(ValidationError, match="abgelaufen"):
        issue(request, asset, member, due=now + timedelta(days=1), reservation_id=expired.pk)

    # The linked reservation itself is excluded from the conflict check.
    services.cancel_reservation(request, other_reservation.pk, reason="Test", expected=1)
    own = confirmed(request, member_client, asset, member, start_in_days=40, days=2)
    own_loan = issue(request, asset, member, due=own.ends_at, reservation_id=own.pk)
    assert own_loan.reservation_id == own.pk
    services.return_loan(request, own_loan.pk, expected=own_loan.revision)

    # Another confirmed reservation overlapping the loan period requires explicit confirmation.
    blocker = confirmed(request, other_client, asset, other_member, start_in_days=50, days=3)
    target_due = blocker.ends_at + timedelta(hours=1)
    with pytest.raises(ValidationError, match="ausdrücklich bestätigen"):
        issue(request, asset, member, due=target_due)
    assert not Loan.objects.filter(asset=asset, status="active").exists()
    blocked = issue(request, asset, member, due=target_due, confirm=True)
    event = blocked.events.get(action="issued")
    assert event.details["reservation_overlap_confirmed"] is True
    assert event.details["conflict_reservation_count"] >= 1
    assert event.details["conflicts_truncated"] is False
    audit = EquipmentAudit.objects.get(loan=blocked, action="loan_issued")
    assert audit.details["reservation_overlap_confirmed"] is True
    assert str(blocker.pk) in audit.details["conflict_reservation_ids"]
    blocker.refresh_from_db()
    assert blocker.status == "confirmed"

    second = make_reservation(other_user, other_client, asset, start_in_days=50, days=2)
    with pytest.raises(IntegrityError) as conflict, transaction.atomic():
        Reservation.objects.filter(pk=second.pk).update(
            status="confirmed", decided_by=request.user, decided_at=timezone.now(),
        )
    assert conflict.value.__cause__.diag.constraint_name == "equipment_reservation_no_overlap"
    del manager_client, user, other_user, other_member


def test_issue_reservation_due_bounds(local_cms):
    request, _, _, asset, user, member, member_client = scenario(local_cms, "issue-res-bounds")
    reservation = confirmed(request, member_client, asset, member, start_in_days=5, days=2)
    with pytest.raises(ValidationError, match="Beginn der Reservierung"):
        issue(request, asset, member, due=reservation.starts_at, reservation_id=reservation.pk)
    with pytest.raises(ValidationError, match="Beginn der Reservierung"):
        issue(request, asset, member, due=reservation.starts_at - timedelta(hours=1),
              reservation_id=reservation.pk)
    with pytest.raises(ValidationError, match="Ende der Reservierung"):
        issue(request, asset, member, due=reservation.ends_at + timedelta(minutes=1),
              reservation_id=reservation.pk)
    loan = issue(request, asset, member, due=reservation.ends_at, reservation_id=reservation.pk)
    assert loan.reservation_id == reservation.pk and loan.due_at == reservation.ends_at
    del user


def test_linked_reservation_blocks_changes_and_marks_used(local_cms):
    request, manager, client, asset, user, member, member_client = scenario(
        local_cms, "issue-res-used", verify=True,
    )
    reservation = confirmed(request, member_client, asset, member, start_in_days=5, days=2)
    proposed = reservation.ends_at + timedelta(days=1)
    open_extension = services.request_extension(
        request_for(user, member_client), reservation.pk, proposed_end=proposed, expected=1,
    )
    assert open_extension.status == "requested"
    reservation.refresh_from_db()
    loan = issue(request, asset, member, due=reservation.ends_at, reservation_id=reservation.pk)
    open_extension.refresh_from_db()
    assert open_extension.status == "superseded"
    reservation.refresh_from_db()
    assert EquipmentAudit.objects.filter(reservation=reservation,
                                         action="extension_superseded").exists()

    member_detail = reverse("equipment:reservation_detail", args=[reservation.pk])
    admin_detail = reverse("equipment_admin:reservation_detail", args=[reservation.pk])
    page = member_client.get(member_detail)
    assert page.status_code == HTTPStatus.OK
    assert "Stornieren".encode() not in page.content
    assert "Verlängerung beantragen".encode() not in page.content
    assert "übernommen".encode() in page.content
    assert reverse("equipment:member_loan_detail", args=[loan.pk]).encode() in page.content
    admin_page = client.get(admin_detail)
    assert admin_page.status_code == HTTPStatus.OK
    assert b"Ausgabe vorbereiten" not in admin_page.content
    assert b"Handlungsbedarf" not in admin_page.content
    assert "übernommen".encode() in admin_page.content
    assert reverse("equipment_admin:loan_detail", args=[loan.pk]).encode() in admin_page.content
    assert admin_page.context["can_prepare_issue"] is False
    assert admin_page.context["linked_loan"].pk == loan.pk

    with pytest.raises(ValidationError, match="übernommen"):
        services.cancel_own_reservation(request_for(user, member_client), reservation.pk,
                                        expected=reservation.revision)
    with pytest.raises(ValidationError, match="übernommen"):
        services.request_extension(
            request_for(user, member_client), reservation.pk, proposed_end=proposed,
            expected=reservation.revision,
        )
    with pytest.raises(ValidationError, match="übernommen"):
        services.cancel_reservation(
            request, reservation.pk, reason="Test", expected=reservation.revision,
        )
    replacement = ReservationExtension.objects.create(
        reservation=reservation, proposed_end=proposed, requested_by=user,
    )
    with pytest.raises(ValidationError, match="übernommen"):
        services.decide_extension(
            request, replacement.pk, reservation_id=reservation.pk, approve=False,
            reason="Test", expected=reservation.revision,
        )
    assert member_client.post(member_detail, {
        "action": "cancel", "confirm": "yes", "expected": reservation.revision,
    }).status_code == HTTPStatus.BAD_REQUEST
    assert member_client.post(member_detail, {
        "action": "extend", "expected": reservation.revision,
        "end_date": str(timezone.localdate(proposed)),
        "end_time": timezone.localtime(proposed).strftime("%H:%M"),
    }).status_code == HTTPStatus.BAD_REQUEST
    assert client.post(admin_detail, {
        "action": "cancel", "reason": "Test", "expected": reservation.revision, "confirm": "on",
    }).status_code == HTTPStatus.BAD_REQUEST

    services.return_loan(request, loan.pk, expected=loan.revision, condition="ok")
    returned_page = client.get(admin_detail)
    assert b"Ausgabe vorbereiten" not in returned_page.content
    assert "übernommen".encode() in returned_page.content
    assert b"Handlungsbedarf" not in returned_page.content
    with pytest.raises(ValidationError, match="übernommen"):
        services.cancel_reservation(
            request, reservation.pk, reason="Test", expected=reservation.revision,
        )
    del manager, user, member, member_client


def test_issue_conflict_warning_bounded_ui_and_audit(local_cms):
    request, manager, client, asset, _, member, _ = scenario(local_cms, "issue-conflicts")
    other_user, other_member, other_client = make_member("issue-conflicts-other")
    base = timezone.now() + timedelta(hours=2)
    reservations = []
    for index in range(CONFLICT_COUNT):
        start = base + timedelta(hours=2 * index)
        row = services.request_reservation(
            request_for(other_user, other_client), asset_id=asset.pk,
            starts_at=start, ends_at=start + timedelta(hours=1),
        )
        services.confirm_reservation(request, row.pk, expected=0)
        reservations.append(row)
    last = reservations[-1]
    last.refresh_from_db()
    due = last.ends_at + timedelta(hours=1)
    summary = selectors.confirmation_conflicts(asset, timezone.now(), due)
    assert summary["count"] == CONFLICT_COUNT and summary["truncated"] is True
    assert len(summary["reservations"]) == selectors.CONFLICT_LIMIT
    with CaptureQueriesContext(connection) as captured:
        selectors.confirmation_conflicts(asset, timezone.now(), due)
    assert any("LIMIT 6" in query["sql"] for query in captured.captured_queries)
    with pytest.raises(ValidationError, match="ausdrücklich bestätigen"):
        issue(request, asset, member, due=due)
    loan = issue(request, asset, member, due=due, confirm=True)
    audit = EquipmentAudit.objects.get(loan=loan, action="loan_issued")
    assert audit.details["conflict_reservation_count"] == CONFLICT_COUNT
    assert audit.details["conflicts_truncated"] is True
    assert len(audit.details["conflict_reservation_ids"]) == selectors.CONFLICT_LIMIT
    event = loan.events.get(action="issued")
    assert event.details["conflict_reservation_count"] == CONFLICT_COUNT
    assert event.details["conflicts_truncated"] is True
    assert "conflict_reservation_ids" not in event.details
    services.return_loan(request, loan.pk, expected=loan.revision, condition="ok")

    create_path = reverse("equipment_admin:loan_create")
    local = timezone.localtime(due)
    data = {
        "asset": str(asset.pk), "member": str(member.pk), "reservation": "",
        "due_date": local.date().isoformat(), "due_time": local.strftime("%H:%M"),
    }
    response = client.post(create_path, data)
    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert response.context["conflict_count"] == CONFLICT_COUNT
    assert response.context["conflict_truncated"] is True
    assert len(response.context["conflict_reservations"]) == selectors.CONFLICT_LIMIT
    assert f"Anzahl: {CONFLICT_COUNT}".encode() in response.content
    assert b"nur die ersten 5" in response.content
    del manager, other_user, other_member, other_client, member


def test_loan_mail_retry_dead_letter_and_retry_dead(local_cms, mailoutbox):
    from unittest.mock import Mock, patch

    request, _, _, asset, _, member, _ = scenario(local_cms, "loan-retry", verify=True)
    loan = issue(request, asset, member)
    assert loan.status == "active"
    job = OutboxMessage.objects.get(kind="loan_issued")
    backend = Mock()
    backend.open.side_effect = OSError("private SMTP response")
    with patch("notifications.outbox.get_connection", return_value=backend):
        for attempt in range(1, outbox.MAX_ATTEMPTS + 1):
            result = outbox.run_batch()
            job.refresh_from_db()
            assert job.attempts == attempt
            if attempt < outbox.MAX_ATTEMPTS:
                assert result == {"pending": 1}
                OutboxMessage.objects.filter(pk=job.pk).update(
                    available_at=timezone.now() - timedelta(seconds=1),
                )
            else:
                assert result == {"dead": 1}
    backend.send_messages.assert_not_called()
    assert job.state == "dead" and job.error_code == "connect" and not mailoutbox
    outbox.retry_dead(job.pk)
    assert outbox.run_batch() == {"sent": 1}
    assert len(mailoutbox) == 1
    job.refresh_from_db()
    assert job.state == "sent"


def test_overdue_loan_blocks_followup_issue_until_return_and_keeps_reservation(local_cms):
    request, _, _, asset, _, member, member_client = scenario(local_cms, "issue-overdue-block")
    loan = issue(request, asset, member, due=timezone.now() + timedelta(hours=2))
    make_overdue(loan)
    other, other_member, other_client = make_member("issue-overdue-other")
    reservation = make_reservation(other, other_client, asset, start_in_days=1, days=1)
    services.confirm_reservation(request, reservation.pk, expected=0)
    before = selectors.equipment_pending_counts(request)
    assert before["loan_overdue"] == 1
    summary = selectors.active_loan_summary(asset.pk)
    assert summary["pk"] == loan.pk

    with pytest.raises(ValidationError, match="überfällig"):
        issue(request, asset, other_member, due=reservation.ends_at, reservation_id=reservation.pk)
    reservation.refresh_from_db()
    assert reservation.status == "confirmed"
    assert Loan.objects.filter(asset=asset, status="active").count() == 1

    loan = services.return_loan(request, loan.pk, expected=loan.revision, condition="ok")
    reservation.refresh_from_db()
    assert reservation.status == "confirmed"
    followup = issue(
        request, asset, other_member, due=reservation.ends_at, reservation_id=reservation.pk,
    )
    assert followup.member_id == other_member.pk and followup.reservation_id == reservation.pk
    assert selectors.equipment_pending_counts(request)["loan_overdue"] == 0
    del other


# --- Concurrency ---------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_concurrent_issue_and_extension_request_only_one_wins(local_cms):
    from members.models import MembershipType

    MembershipType.objects.get_or_create(key="ORDINARY", defaults={"name": "Synthetischer Testtyp"})
    manager, manager_client = account("loan-race-steward", INVENTORY, ISSUE, RETURN, MEMBERS_READ, MEMBERS_MANAGE)
    make_loans(True, actor=manager)
    type_ = make_type(manager, manager_client)
    asset = make_asset(manager, manager_client, type_, "RACE-LOAN")
    _, one, one_client = make_member("loan-race-one")
    _, two, two_client = make_member("loan-race-two")
    barrier = Barrier(2)

    def issue_race(member_id):
        close_old_connections()
        try:
            barrier.wait(timeout=10)
            services.issue_loan(
                request_for(manager, manager_client), asset_id=asset.pk, member_id=member_id,
                due_at=timezone.now() + timedelta(days=3),
            )
            return "won"
        except ValidationError:
            return "lost"
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = sorted(pool.map(issue_race, [one.pk, two.pk]))
    assert results == ["lost", "won"]
    active = Loan.objects.filter(asset=asset, status="active")
    assert active.count() == 1
    loan = active.get()
    with pytest.raises(IntegrityError) as conflict, transaction.atomic():
        Loan.objects.create(
            asset=asset, member=one if loan.member_id == two.pk else two,
            issued_at=timezone.now(), due_at=timezone.now() + timedelta(days=1), issued_by=manager,
        )
    assert conflict.value.__cause__.diag.constraint_name == "equipment_loan_one_active_per_asset"

    barrier = Barrier(2)

    def request_race(_):
        close_old_connections()
        try:
            barrier.wait(timeout=10)
            services.request_loan_extension(
                request_for(manager, manager_client), loan.pk,
                proposed_due_at=loan.due_at + timedelta(days=2), expected=loan.revision,
                steward=True,
            )
            return "won"
        except ValidationError:
            return "lost"
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = sorted(pool.map(request_race, [1, 2]))
    # Whichever thread commits first bumps the revision; the second fails cleanly.
    assert results == ["lost", "won"]
    assert LoanExtension.objects.filter(loan=loan, status="requested").count() == 1


# --- Return --------------------------------------------------------------------


def test_return_condition_location_history_notice_and_negative_scope(local_cms, mailoutbox):
    request, manager, client, asset, user, member, member_client = scenario(
        local_cms, "return-flow", verify=True,
    )
    loan = issue(request, asset, member, condition="alt", accessories="Sieb", note="Start")
    make_overdue(loan)
    EquipmentAsset.objects.filter(pk=asset.pk).update(condition="alt", status="maintenance",
                                                       status_reason="Kontrolle")
    asset.refresh_from_db()
    returned = services.return_loan(
        request, loan.pk, expected=loan.revision, condition="neu", accessories="Sieb komplett",
        note="Sauber", location="Beim Ausleiher",
    )
    assert returned.status == "returned" and returned.returned_by == manager
    assert returned.returned_at is not None and returned.return_condition == "neu"
    assert returned.return_accessories == "Sieb komplett" and returned.return_note == "Sauber"
    assert returned.return_location == "Beim Ausleiher" and returned.revision == 1
    asset.refresh_from_db()
    assert asset.condition == "neu" and asset.status == "maintenance" and asset.revision == 1
    events = list(returned.events.order_by("created_at", "pk"))
    assert [event.action for event in events] == ["issued", "returned"]
    assert events[1].details["location"] == "Beim Ausleiher"
    assert events[1].details["overdue"] is True
    assert EquipmentAudit.objects.filter(loan=returned, action="loan_returned").exists()
    notice = EquipmentNotice.objects.get(loan=returned, kind="loan_returned")
    assert notice.mail_event is not None
    job = OutboxMessage.objects.get(pk=notice.mail_event)
    assert outbox.delivery_allowed(job, outbox.decode(job))
    assert outbox.run_batch() == {"sent": MAIL_PAIR}
    assert len(mailoutbox) == MAIL_PAIR

    with pytest.raises(ValidationError, match="bereits zurückgegeben"):
        services.return_loan(request, loan.pk, expected=1)
    with pytest.raises(ValidationError, match="inzwischen geändert"):
        services.return_loan(request, loan.pk, expected=0)

    event = events[1]
    event.action = "issued"
    with pytest.raises(ValueError, match="unveränderlich"):
        event.save()
    with pytest.raises(ValueError, match="unveränderlich"):
        event.delete()

    services.set_asset_status(request, asset.pk, status="available", reason="", condition="neu",
                              expected=asset.revision)
    asset.refresh_from_db()
    issue_only, issue_only_client = account("return-no-return", ISSUE, MEMBERS_READ, MEMBERS_MANAGE)
    issue_only_loan = issue(request_for(issue_only, issue_only_client), asset, member)
    with pytest.raises(PermissionDenied):
        services.return_loan(request_for(issue_only, issue_only_client), issue_only_loan.pk,
                             expected=issue_only_loan.revision)
    return_only, return_only_client = account("return-no-member", RETURN)
    with pytest.raises(PermissionDenied):
        services.return_loan(request_for(return_only, return_only_client), issue_only_loan.pk,
                             expected=issue_only_loan.revision)
    foreign, foreign_client = account("return-foreign-asset", RETURN, MEMBERS_READ, MEMBERS_MANAGE,
                                      scope=("equipment", str(uuid4())))
    with pytest.raises(PermissionDenied):
        services.return_loan(request_for(foreign, foreign_client), issue_only_loan.pk,
                             expected=issue_only_loan.revision)
    manager.mfa_device.delete()
    with pytest.raises(PermissionDenied):
        services.return_loan(request_for(manager, client), issue_only_loan.pk,
                             expected=issue_only_loan.revision)
    del user, member_client


# --- Extensions ----------------------------------------------------------------


def test_extension_request_validation_and_decision(local_cms, mailoutbox):
    request, manager, client, asset, user, member, member_client = scenario(
        local_cms, "loan-ext", verify=True,
    )
    type_ = asset.equipment_type
    services.update_type(request, type_.pk, name=type_.name, description="", max_loan_days=10,
                         expected=type_.revision)
    asset.refresh_from_db()
    due = timezone.now() + timedelta(days=2)
    loan = issue(request, asset, member, due=due)
    proposed = due + timedelta(days=2)
    from members.models import MembershipTypeVersion

    MembershipTypeVersion.objects.filter(equipment_loans_eligible=True).update(
        equipment_loans_eligible=False,
    )
    with pytest.raises(ValidationError, match="nicht freigegeben"):
        services.request_loan_extension(
            request_for(user, member_client), loan.pk, proposed_due_at=proposed,
            expected=loan.revision,
        )
    MembershipTypeVersion.objects.filter(equipment_loans_eligible=False).update(
        equipment_loans_eligible=True,
    )
    extension = services.request_loan_extension(
        request_for(user, member_client), loan.pk, proposed_due_at=proposed,
        expected=loan.revision,
    )
    assert extension.status == "requested" and extension.requested_by == user
    loan.refresh_from_db()
    assert loan.revision == 1
    assert [e.action for e in loan.events.order_by("created_at", "pk")] == [
        "issued", "extension_requested",
    ]
    with pytest.raises(ValidationError, match="bereits eine offene"):
        services.request_loan_extension(
            request_for(user, member_client), loan.pk,
            proposed_due_at=proposed + timedelta(days=1), expected=loan.revision,
        )
    with pytest.raises(ValidationError, match="inzwischen geändert"):
        services.request_loan_extension(
            request_for(user, member_client), loan.pk, proposed_due_at=proposed, expected=0,
        )
    with pytest.raises(ValidationError, match="nach dem aktuellen"):
        services.request_loan_extension(
            request_for(user, member_client), loan.pk, proposed_due_at=due, expected=loan.revision,
        )
    with pytest.raises(ValidationError, match="Höchstleihdauer"):
        services.request_loan_extension(
            request_for(user, member_client), loan.pk,
            proposed_due_at=loan.issued_at + timedelta(days=11), expected=loan.revision,
        )
    foreign_user, _, foreign_client = make_member("loan-ext-foreign")
    with pytest.raises(PermissionDenied):
        services.request_loan_extension(
            request_for(foreign_user, foreign_client), loan.pk,
            proposed_due_at=proposed + timedelta(days=1), expected=loan.revision,
        )
    return_only, return_only_client = account(
        "loan-ext-decide", RETURN, MEMBERS_READ, MEMBERS_MANAGE,
    )
    with pytest.raises(PermissionDenied):
        services.decide_loan_extension(
            request_for(return_only, return_only_client), extension.pk, loan_id=loan.pk,
            approve=True, reason="", expected=loan.revision,
        )
    with pytest.raises(PermissionDenied):
        services.decide_loan_extension(
            request, extension.pk, loan_id=uuid4(), approve=True, reason="",
            expected=loan.revision,
        )
    with pytest.raises(ValidationError, match="inzwischen geändert"):
        services.decide_loan_extension(
            request, extension.pk, loan_id=loan.pk, approve=True, reason="", expected=0,
        )
    del manager, client, member_client, member


def test_extension_decision_approval_and_notice(local_cms, mailoutbox):
    request, _, _, asset, user, member, member_client = scenario(
        local_cms, "loan-ext-approve", verify=True,
    )
    from members.models import MembershipTypeVersion

    due = timezone.now() + timedelta(days=2)
    loan = issue(request, asset, member, due=due)
    proposed = due + timedelta(days=2)
    extension = services.request_loan_extension(
        request_for(user, member_client), loan.pk, proposed_due_at=proposed,
        expected=loan.revision,
    )
    loan.refresh_from_db()
    MembershipTypeVersion.objects.filter(equipment_loans_eligible=True).update(
        equipment_loans_eligible=False,
    )
    with pytest.raises(ValidationError, match="nicht freigegeben"):
        services.decide_loan_extension(
            request, extension.pk, loan_id=loan.pk, approve=True, reason="", expected=loan.revision,
        )
    MembershipTypeVersion.objects.filter(equipment_loans_eligible=False).update(
        equipment_loans_eligible=True,
    )
    services.decide_loan_extension(
        request, extension.pk, loan_id=loan.pk, approve=True, reason="", expected=loan.revision,
    )
    loan.refresh_from_db()
    extension.refresh_from_db()
    assert extension.status == "approved"
    assert loan.due_at.replace(second=0, microsecond=0) == proposed.replace(second=0, microsecond=0)
    assert loan.revision == REVISION_AFTER_APPROVAL
    assert [e.action for e in loan.events.order_by("created_at", "pk")] == [
        "issued", "extension_requested", "extension_approved",
    ]
    notice = EquipmentNotice.objects.get(loan=loan, kind="loan_extension_decision")
    assert notice.loan_extension_id == extension.pk and notice.mail_event is not None
    job = OutboxMessage.objects.get(pk=notice.mail_event)
    payload = outbox.decode(job)
    assert payload["kind"] == "loan_extension_approved"
    assert outbox.delivery_allowed(job, payload)
    del user, member_client, member


def test_extension_overlap_maintenance_and_rejection(local_cms):
    request, _, _, asset, _, member, member_client = scenario(local_cms, "loan-ext-overlap")
    loan = issue(request, asset, member, due=timezone.now() + timedelta(days=2))
    blocker_user, blocker_member, blocker_client = make_member("loan-ext-blocker")
    blocker = confirmed(request, blocker_client, asset, blocker_member, start_in_days=4, days=2)
    next_extension = services.request_loan_extension(
        request_for(member.user, member_client), loan.pk,
        proposed_due_at=blocker.ends_at + timedelta(hours=1), expected=loan.revision,
    )
    loan.refresh_from_db()
    with pytest.raises(ValidationError, match="überschneidet"):
        services.decide_loan_extension(
            request, next_extension.pk, loan_id=loan.pk, approve=True, reason="",
            expected=loan.revision,
        )
    loan.refresh_from_db()
    next_extension.refresh_from_db()
    assert next_extension.status == "requested" and loan.due_at < blocker.ends_at
    asset.refresh_from_db()
    services.set_asset_status(request, asset.pk, status="maintenance", reason="Defekt",
                              condition="Defekt", expected=asset.revision)
    with pytest.raises(ValidationError, match="nicht verfügbar"):
        services.decide_loan_extension(
            request, next_extension.pk, loan_id=loan.pk, approve=True, reason="",
            expected=loan.revision,
        )
    services.decide_loan_extension(
        request, next_extension.pk, loan_id=loan.pk, approve=False, reason="Gerät in Wartung",
        expected=loan.revision,
    )
    next_extension.refresh_from_db()
    assert next_extension.status == "rejected" and next_extension.decision_reason == "Gerät in Wartung"
    asset.refresh_from_db()
    services.set_asset_status(request, asset.pk, status="available", reason="", condition="ok",
                              expected=asset.revision)
    assert blocker.status == "confirmed"
    del blocker_user, blocker_member, blocker_client


def test_extension_after_due_offline_and_return_supersede(local_cms):
    request, _, client, asset, user, member, member_client = scenario(
        local_cms, "loan-ext-extra", verify=True,
    )
    overdue_asset = make_asset(request.user, client, asset.equipment_type, "EXT-OVERDUE")
    overdue_loan = issue(request, overdue_asset, member, due=timezone.now() + timedelta(days=1))
    make_overdue(overdue_loan)
    off_user, off_member, off_client = make_member("loan-ext-offline", online=False)
    offline_asset = make_asset(request.user, client, asset.equipment_type, "EXT-OFFLINE")
    offline_loan = issue(request, offline_asset, off_member, due=timezone.now() + timedelta(days=2))
    make_overdue(offline_loan)
    offline_extension = services.request_loan_extension(
        request, offline_loan.pk, proposed_due_at=timezone.now() + timedelta(days=4),
        expected=offline_loan.revision, steward=True,
    )
    assert offline_extension.status == "requested"
    services.decide_loan_extension(
        request, offline_extension.pk, loan_id=offline_loan.pk, approve=True, reason="",
        expected=offline_loan.revision + 1,
    )
    offline_notice = EquipmentNotice.objects.get(loan=offline_loan,
                                                 kind="loan_extension_decision")
    assert offline_notice.mail_event is None and offline_notice.state == "pending"

    loan = issue(request, asset, member, due=timezone.now() + timedelta(days=2))
    open_extension = services.request_loan_extension(
        request_for(user, member_client), loan.pk,
        proposed_due_at=loan.due_at + timedelta(days=1), expected=loan.revision,
    )
    loan.refresh_from_db()
    services.return_loan(request, loan.pk, expected=loan.revision, condition="ok")
    open_extension.refresh_from_db()
    loan.refresh_from_db()
    assert open_extension.status == "superseded"
    with pytest.raises(ValidationError, match="aktive Ausleihen"):
        services.request_loan_extension(
            request_for(user, member_client), loan.pk,
            proposed_due_at=timezone.now() + timedelta(days=10), expected=loan.revision,
        )
    assert overdue_loan.status == "active"
    del client, user, member_client, off_user, off_client


def test_reservation_based_extension_uses_original_loan_start(local_cms):
    request, _, client, asset, user, member, member_client = scenario(local_cms, "loan-ext-res")
    type_ = asset.equipment_type
    services.update_type(request, type_.pk, name=type_.name, description="", max_loan_days=10,
                         expected=type_.revision)
    asset.refresh_from_db()
    start = timezone.now() + timedelta(days=5)
    reservation = services.request_reservation(
        request_for(user, member_client), asset_id=asset.pk,
        starts_at=start, ends_at=start + timedelta(days=2),
    )
    services.confirm_reservation(request, reservation.pk, expected=0)
    loan = issue(request, asset, member, due=reservation.ends_at, reservation_id=reservation.pk)
    with pytest.raises(ValidationError, match="Höchstleihdauer"):
        services.request_loan_extension(
            request_for(user, member_client), loan.pk,
            proposed_due_at=reservation.starts_at + timedelta(days=11),
            expected=loan.revision,
        )
    extension = services.request_loan_extension(
        request_for(user, member_client), loan.pk,
        proposed_due_at=reservation.starts_at + timedelta(days=10),
        expected=loan.revision,
    )
    loan.refresh_from_db()
    services.decide_loan_extension(
        request, extension.pk, loan_id=loan.pk, approve=True, reason="",
        expected=loan.revision,
    )
    loan.refresh_from_db()
    assert loan.due_at == reservation.starts_at + timedelta(days=10)
    del client


@pytest.mark.django_db(transaction=True)
def test_concurrent_extension_decision_only_one_wins(local_cms):
    from members.models import MembershipType

    MembershipType.objects.get_or_create(key="ORDINARY", defaults={"name": "Synthetischer Testtyp"})
    manager, client = account("loan-ext-race", INVENTORY, ISSUE, RETURN, MEMBERS_READ, MEMBERS_MANAGE)
    make_loans(True, actor=manager)
    type_ = make_type(manager, client)
    asset = make_asset(manager, client, type_, "EXT-RACE")
    user, member, member_client = make_member("loan-ext-race-member")
    request = request_for(manager, client)
    loan = issue(request, asset, member, due=timezone.now() + timedelta(days=2))
    extension = services.request_loan_extension(
        request_for(user, member_client), loan.pk,
        proposed_due_at=loan.due_at + timedelta(days=2), expected=loan.revision,
    )
    loan.refresh_from_db()
    barrier = Barrier(2)

    def decide(outcome):
        close_old_connections()
        try:
            barrier.wait(timeout=10)
            services.decide_loan_extension(
                request_for(manager, client), extension.pk, loan_id=loan.pk,
                approve=outcome, reason="Synthetisch", expected=loan.revision,
            )
            return "won"
        except ValidationError:
            return "lost"
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = sorted(pool.map(decide, [True, False]))
    assert results == ["lost", "won"]
    extension.refresh_from_db()
    assert extension.status in {"approved", "rejected"}


@pytest.mark.django_db(transaction=True)
def test_concurrent_overdue_scheduler_creates_one_notice(local_cms):
    from members.models import MembershipType

    MembershipType.objects.get_or_create(key="ORDINARY", defaults={"name": "Synthetischer Testtyp"})
    manager, client = account("loan-overdue-race", INVENTORY, ISSUE, RETURN,
                              MEMBERS_READ, MEMBERS_MANAGE)
    make_loans(True, actor=manager)
    type_ = make_type(manager, client)
    asset = make_asset(manager, client, type_, "OVERDUE-RACE")
    user, member, member_client = make_member("loan-overdue-race-member")
    verify_email(user)
    loan = issue(request_for(manager, client), asset, member, due=timezone.now() + timedelta(hours=2))
    make_overdue(loan)
    barrier = Barrier(2)

    def schedule(_):
        close_old_connections()
        try:
            barrier.wait(timeout=10)
            return reminders.schedule_due()
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        counts = list(pool.map(schedule, [1, 2]))
    assert sum(counts) == 1
    assert EquipmentNotice.objects.filter(loan=loan, kind="loan_overdue").count() == 1
    assert OutboxMessage.objects.filter(kind="loan_overdue").count() == 1
    assert reminders.schedule_due() == 0
    del client, member_client


# --- Overdue scheduler ---------------------------------------------------------


def test_overdue_scheduler_mail_once_and_manual_fallback(local_cms, mailoutbox):
    request, _, manager_client, base_asset, _, member, member_client = scenario(
        local_cms, "overdue-mail", verify=True,
    )
    counter = 0

    def fresh_asset():
        nonlocal counter
        counter += 1
        return make_asset(
            request.user, manager_client, base_asset.equipment_type, f"OVERDUE-{counter}",
        )

    loan = issue(request, fresh_asset(), member, due=timezone.now() + timedelta(hours=2))
    assert outbox.run_batch() == {"sent": 1}  # issue notification
    before_mail = len(mailoutbox)
    make_overdue(loan)
    assert reminders.schedule_due() == 1
    notice = EquipmentNotice.objects.get(loan=loan, kind="loan_overdue")
    assert notice.decision_id is None and notice.mail_event is not None
    assert notice.state == "pending" and notice.recipient_kind == "member"
    event = loan.events.get(action="overdue_reminder")
    assert event.actor is None and event.details["mail"] is True
    assert reminders.schedule_due() == 0
    assert EquipmentNotice.objects.filter(loan=loan, kind="loan_overdue").count() == 1
    job = OutboxMessage.objects.get(pk=notice.mail_event)
    payload = outbox.decode(job)
    assert payload["kind"] == "loan_overdue" and "decision_id" not in payload
    assert payload["context"] == {"path": reverse("equipment:my_loans")}
    assert outbox.delivery_allowed(job, payload)
    assert outbox.run_batch() == {"sent": 1}
    assert outbox.run_batch() == {}
    assert len(mailoutbox) == before_mail + 1

    offline = make_member("overdue-offline", online=False)[1]
    offline_loan = issue(request, fresh_asset(), offline, due=timezone.now() + timedelta(hours=2))
    make_overdue(offline_loan)
    assert reminders.schedule_due() == 1
    manual = EquipmentNotice.objects.get(loan=offline_loan, kind="loan_overdue")
    assert manual.mail_event is None and manual.state == "pending"
    assert not OutboxMessage.objects.filter(kind="loan_overdue",
                                            pk=manual.mail_event).exists()
    assert reminders.schedule_due() == 0
    services.return_loan(request, offline_loan.pk, expected=offline_loan.revision, condition="ok")
    offline_loan.refresh_from_db()
    with pytest.raises(ValidationError, match="nicht mehr offen"):
        services.record_manual_notice(
            request, manual.pk, note="Nicht mehr nötig", decision=None,
            expected=offline_loan.revision,
        )
    del member_client


def test_overdue_queue_full_cancel_and_restore(local_cms):
    request, _, manager_client, base_asset, _, member, _ = scenario(
        local_cms, "overdue-queue-restore", verify=True,
    )
    counter = 0

    def fresh_asset():
        nonlocal counter
        counter += 1
        return make_asset(
            request.user, manager_client, base_asset.equipment_type, f"OVERDUE-Q-{counter}",
        )

    other_user, other_member, _ = make_member("overdue-queue")
    verify_email(other_user)
    queue_loan = issue(request, fresh_asset(), other_member, due=timezone.now() + timedelta(hours=2))
    assert outbox.run_batch() == {"sent": 1}  # issue notification
    make_overdue(queue_loan)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(outbox, "MAX_QUEUE", 0)
        assert reminders.schedule_due() == 1
    queue_notice = EquipmentNotice.objects.get(loan=queue_loan, kind="loan_overdue")
    assert queue_notice.mail_event is None and queue_notice.state == "pending"
    assert reminders.schedule_due() == 0
    services.return_loan(request, queue_loan.pk, expected=queue_loan.revision, condition="ok")
    queue_loan.refresh_from_db()
    assert EquipmentNotice.objects.filter(loan=queue_loan, kind="loan_overdue").count() == 1
    assert outbox.run_batch() == {"sent": 1}  # return notification

    third_user, third_member, _ = make_member("overdue-cancel")
    verify_email(third_user)
    cancellable = issue(request, fresh_asset(), third_member, due=timezone.now() + timedelta(hours=2))
    assert outbox.run_batch() == {"sent": 1}  # issue notification
    make_overdue(cancellable)
    assert reminders.schedule_due() == 1
    notice = EquipmentNotice.objects.get(loan=cancellable, kind="loan_overdue")
    job = OutboxMessage.objects.get(pk=notice.mail_event)
    services.return_loan(request, cancellable.pk, expected=cancellable.revision, condition="ok")
    result = outbox.run_batch()
    assert result.get("cancelled") == 1
    job.refresh_from_db()
    assert job.state == "cancelled" and job.error_code == "loan_unavailable"

    last_loan = issue(request, fresh_asset(), member, due=timezone.now() + timedelta(hours=2))
    assert outbox.run_batch() == {"sent": 1}
    make_overdue(last_loan)
    outbox.quarantine_restored()
    assert reminders.schedule_due() == 0
    assert not reminders.schedule_one(last_loan.pk)
    assert not EquipmentNotice.objects.filter(loan=last_loan, kind="loan_overdue").exists()
    assert not OutboxMessage.objects.filter(
        kind="loan_overdue", state__in=("pending", "sending"),
    ).exists()


def test_overdue_worker_scheduler_failure_isolation_and_manual_notice(monkeypatch, local_cms):
    request, _, manager_client, asset, _, member, member_client = scenario(
        local_cms, "overdue-worker",
    )
    offline = make_member("overdue-worker-offline", online=False)[1]
    loan = issue(request, asset, offline, due=timezone.now() + timedelta(hours=2))
    make_overdue(loan)
    with monkeypatch.context() as patch:
        patch.setattr(
            "fees.notices.schedule_due",
            lambda: (_ for _ in ()).throw(ValidationError("Ungültige Mail-URL")),
        )
        with pytest.raises(CommandError, match="Mailplanung"):
            call_command("mail_outbox", "--scheduled")
    notice = EquipmentNotice.objects.get(loan=loan, kind="loan_overdue")
    assert notice.mail_event is None and notice.state == "pending"
    counts = selectors.equipment_pending_counts(request)
    assert counts["loan_notices"] == TWO_NOTICES  # offline issue notice + overdue reminder
    home = manager_client.get(reverse("accounts:home"))
    assert (reverse("equipment_admin:notice_list") + "?art=leihe").encode() in home.content
    path = reverse("equipment_admin:notice_list") + "?art=leihe"
    page = manager_client.get(path)
    assert page.status_code == HTTPStatus.OK
    assert str(notice.pk).encode() in page.content
    services.record_manual_notice(
        request, notice.pk, note="Telefonisch informiert", decision=None,
        expected=loan.revision,
    )
    notice.refresh_from_db()
    assert notice.state == "done" and notice.completed_by_id == request.user.pk
    assert EquipmentAudit.objects.filter(loan=loan, action="notice_completed").exists()
    assert selectors.equipment_pending_counts(request)["loan_notices"] == 1
    assert reminders.schedule_due() == 0
    del member_client, member


def test_overdue_mail_retention_and_manual_completion_binding(local_cms):
    request, manager, client, asset, _, member, member_client = scenario(
        local_cms, "overdue-manual", verify=True,
    )
    other_asset = make_asset(manager, client, asset.equipment_type, "OVERDUE-SECOND")
    loan = issue(request, asset, member, due=timezone.now() + timedelta(hours=2))
    assert outbox.run_batch() == {"sent": 1}  # issue notification
    make_overdue(loan)
    assert reminders.schedule_due() == 1
    notice = EquipmentNotice.objects.get(loan=loan, kind="loan_overdue")
    job = OutboxMessage.objects.get(pk=notice.mail_event)
    # A pending active job is not yet a manual task.
    assert not selectors.visible_notices(request, art="leihe").filter(pk=notice.pk).exists()
    assert outbox.run_batch() == {"sent": 1}
    OutboxMessage.objects.filter(pk=job.pk).update(updated_at=timezone.now() - timedelta(days=40))
    outbox.maintain()
    notice.refresh_from_db()
    assert notice.mail_state == "sent" and not OutboxMessage.objects.filter(pk=job.pk).exists()
    with pytest.raises(ValidationError, match="nicht mehr offen"):
        services.record_manual_notice(
            request, notice.pk, note="Doch manuell", decision=None,
            expected=loan.revision,
        )
    # Wrong decision binding and stale revision fail cleanly.
    second = issue(request, other_asset, member, due=timezone.now() + timedelta(hours=2))
    assert outbox.run_batch() == {"sent": 1}
    make_overdue(second)
    assert reminders.schedule_due() == 1
    manual = EquipmentNotice.objects.get(loan=second, kind="loan_overdue")
    manual.mail_event = None
    manual.save(update_fields=["mail_event"])
    with pytest.raises(PermissionDenied):
        services.record_manual_notice(
            request, manual.pk, note="Falsch", decision=uuid4(), expected=second.revision,
        )
    with pytest.raises(ValidationError, match="inzwischen geändert"):
        services.record_manual_notice(
            request, manual.pk, note="Alt", decision=None, expected=99,
        )
    services.record_manual_notice(
        request, manual.pk, note="Nachweis", decision=None, expected=second.revision,
    )
    manual.refresh_from_db()
    assert manual.state == "done" and manual.note == "Nachweis"
    del manager, client, member_client


# --- HTTP / UI / tasks / query growth -----------------------------------------


def _ids(content):
    return re.findall(r'\bid="([^"]+)"', content)


def test_member_http_views_extension_and_privacy(local_cms):
    request, _, manager_client, asset, user, member, member_client = scenario(
        local_cms, "loan-member-http", verify=True,
    )
    loan = issue(request, asset, member, due=timezone.now() + timedelta(days=2), condition="geheim",
                 accessories="Internes Zubehör", note="Interne Notiz")
    other_user, other_member, other_client = make_member("loan-member-other")
    other_asset = make_asset(request.user, manager_client, asset.equipment_type, "MEMBER-OTHER")
    other_loan = issue(request, other_asset, other_member, due=timezone.now() + timedelta(days=2))
    listing = member_client.get(reverse("equipment:my_loans"))
    assert listing.status_code == HTTPStatus.OK
    assert b"Schleuder" in listing.content and other_member.display_name.encode() not in listing.content
    detail_path = reverse("equipment:member_loan_detail", args=[loan.pk])
    assert detail_path.encode() in listing.content
    assert member_client.get(detail_path).status_code == HTTPStatus.OK
    assert member_client.get(reverse("equipment:member_loan_detail", args=[other_loan.pk])).status_code == HTTPStatus.FORBIDDEN
    assert Client().get(detail_path).status_code == HTTPStatus.FORBIDDEN

    catalog = member_client.get(reverse("equipment:catalog"))
    assert catalog.status_code == HTTPStatus.OK
    assert b"Ausgeliehen" in catalog.content or b"ausgeliehen" in catalog.content
    # B06: active members see current borrowers and their contact data.
    assert other_member.display_name.encode() in catalog.content
    assert other_member.contact_email.encode() in catalog.content
    assert b"geheim" not in catalog.content and b"Interne Notiz" not in catalog.content
    asset_path = reverse("equipment:asset_detail", args=[asset.pk])
    asset_page = member_client.get(asset_path)
    assert asset_page.status_code == HTTPStatus.OK
    assert b"Ausgeliehen" in asset_page.content
    assert member.display_name.encode() in asset_page.content
    assert other_member.display_name.encode() not in asset_page.content

    proposed = loan.due_at + timedelta(days=2)
    local = timezone.localtime(proposed)
    data = {
        "action": "extend", "expected": loan.revision,
        "end_date": local.date().isoformat(), "end_time": local.strftime("%H:%M"),
    }
    strict = Client(enforce_csrf_checks=True)
    strict.force_login(user)
    assert strict.post(detail_path, data).status_code == HTTPStatus.FORBIDDEN
    response = member_client.post(detail_path, data)
    assert response.status_code == HTTPStatus.FOUND
    loan.refresh_from_db()
    assert loan.extensions.filter(status="requested").count() == 1
    page = member_client.get(detail_path)
    assert b"Verl\xc3\xa4ngerung" in page.content
    ids = _ids(page.content.decode())
    assert len(ids) == len(set(ids))
    assert member_client.get(reverse("equipment:my_reservations")).status_code == HTTPStatus.OK
    assert reverse("equipment:my_loans").encode() in member_client.get(
        reverse("equipment:catalog"),
    ).content
    del other_user, other_client, member_client


def test_admin_http_issue_return_forms_and_csrf(local_cms):
    request, manager, client, asset, _, member, member_client = scenario(
        local_cms, "loan-admin-http", verify=True,
    )
    assert client.get(reverse("equipment_admin:loan_list")).status_code == HTTPStatus.OK
    create_path = reverse("equipment_admin:loan_create")
    create_page = client.get(create_path)
    assert create_page.status_code == HTTPStatus.OK
    create_ids = _ids(create_page.content.decode())
    assert len(create_ids) == len(set(create_ids))
    due_local = timezone.localtime(timezone.now() + timedelta(days=2))
    data = {
        "asset": str(asset.pk), "member": str(member.pk), "reservation": "",
        "due_date": due_local.date().isoformat(), "due_time": due_local.strftime("%H:%M"),
        "condition": "gut", "accessories": "Sieb", "note": "Übergabe",
    }
    strict = Client(enforce_csrf_checks=True)
    strict.force_login(manager)
    assert strict.post(create_path, data).status_code == HTTPStatus.FORBIDDEN
    response = client.post(create_path, data)
    assert response.status_code == HTTPStatus.FOUND
    loan = Loan.objects.get(asset=asset, status="active")
    detail_path = reverse("equipment_admin:loan_detail", args=[loan.pk])
    assert response["Location"] == detail_path
    page = client.get(detail_path)
    assert page.status_code == HTTPStatus.OK
    content = page.content.decode()
    assert "Teilrückgabe" not in content and "Teilrueckgabe" not in content
    ids = _ids(content)
    assert len(ids) == len(set(ids)), [i for i in ids if ids.count(i) > 1]
    bad = client.post(detail_path, {"action": "return", "expected": loan.revision + 99,
                                    "condition": "neu"})
    assert bad.status_code == HTTPStatus.BAD_REQUEST
    loan.refresh_from_db()
    assert loan.status == "active" and loan.revision == 0
    returned = client.post(detail_path, {
        "action": "return", "expected": loan.revision, "condition": "neu",
        "accessories": "Sieb komplett", "note": "Zurück", "location": "Regal",
    })
    assert returned.status_code == HTTPStatus.FOUND
    loan.refresh_from_db()
    assert loan.status == "returned" and loan.return_condition == "neu"
    assert client.get(detail_path).status_code == HTTPStatus.OK
    reservation = confirmed(request, member_client, asset, member, start_in_days=5, days=2)
    prefill = client.get(create_path + f"?reservation={reservation.pk}")
    assert prefill.status_code == HTTPStatus.OK
    assert f'value="{reservation.pk}" selected'.encode() in prefill.content
    assert timezone.localtime(reservation.ends_at).date().isoformat().encode() in prefill.content
    del manager, client, member_client, member


def test_admin_http_conflict_warning_and_member_scope(local_cms):
    request, manager, client, asset, _, member, _ = scenario(
        local_cms, "loan-admin-scope", verify=True,
    )
    loan = issue(request, asset, member)
    services.return_loan(request, loan.pk, expected=loan.revision, condition="ok")
    other_user, other_member, other_client = make_member("loan-admin-other")
    blocker_user, blocker_member, blocker_client = make_member("loan-admin-blocker")
    blocker = confirmed(request, blocker_client, asset, blocker_member, start_in_days=8, days=2)
    due = blocker.ends_at + timedelta(hours=1)
    local = timezone.localtime(due)
    conflict_data = {
        "asset": str(asset.pk), "member": str(other_member.pk), "reservation": "",
        "due_date": local.date().isoformat(), "due_time": local.strftime("%H:%M"),
        "condition": "gut",
    }
    create_path = reverse("equipment_admin:loan_create")
    without = client.post(create_path, conflict_data)
    assert without.status_code == HTTPStatus.BAD_REQUEST
    assert b"Konflikt mit best" in without.content
    assert not Loan.objects.filter(asset=asset, status="active").exists()
    with_confirm = client.post(create_path, {**conflict_data, "confirm_reservation_overlap": "on"})
    assert with_confirm.status_code == HTTPStatus.FOUND
    scoped_user, scoped_client = account(
        "loan-admin-scoped", ISSUE, RETURN,
        scope=("equipment", str(asset.equipment_type_id)),
    )
    DirectPermissionGrant.objects.create(
        user=scoped_user, permission=MEMBERS_READ, scope_resource="members",
        scope_id=str(member.pk),
    )
    search = scoped_client.get(create_path, {"q": "Demo"})
    assert search.status_code == HTTPStatus.OK
    assert member.display_name.encode() in search.content
    assert other_member.display_name.encode() not in search.content
    foreign_loan = Loan.objects.get(asset=asset, status="active")
    assert foreign_loan.member_id == other_member.pk
    foreign_path = reverse("equipment_admin:loan_detail", args=[foreign_loan.pk])
    assert scoped_client.get(foreign_path).status_code == HTTPStatus.FORBIDDEN
    assert scoped_client.post(foreign_path, {"action": "return", "expected": 0}).status_code == HTTPStatus.FORBIDDEN
    del manager, client, other_user, other_member, other_client
    del blocker_user, blocker_member, blocker_client, member


def test_admin_extension_decision_and_notice_http_flow(local_cms):
    request, _, client, asset, user, member, member_client = scenario(
        local_cms, "loan-ext-http", verify=True,
    )
    loan = issue(request, asset, member, due=timezone.now() + timedelta(days=2))
    proposed = loan.due_at + timedelta(days=2)
    local = timezone.localtime(proposed)
    response = member_client.post(reverse("equipment:member_loan_detail", args=[loan.pk]), {
        "action": "extend", "expected": loan.revision,
        "end_date": local.date().isoformat(), "end_time": local.strftime("%H:%M"),
    })
    assert response.status_code == HTTPStatus.FOUND
    loan.refresh_from_db()
    extension = loan.extensions.get(status="requested")
    detail_path = reverse("equipment_admin:loan_detail", args=[loan.pk])
    page = client.get(detail_path)
    assert timezone.localtime(extension.proposed_due_at).strftime("%d.%m.%Y").encode() in page.content
    ids = _ids(page.content.decode())
    assert len(ids) == len(set(ids))
    decide = client.post(detail_path, {
        "action": "extension", "extension": str(extension.pk),
        "outcome": "approve", "reason": "", "expected": loan.revision,
    })
    assert decide.status_code == HTTPStatus.FOUND
    loan.refresh_from_db()
    extension.refresh_from_db()
    assert extension.status == "approved"
    assert loan.due_at.replace(second=0, microsecond=0) == proposed.replace(second=0, microsecond=0)
    # Manual task for offline borrower can be documented in the loan notice list.
    offline = make_member("loan-ext-http-offline", online=False)[1]
    offline_asset = make_asset(request.user, client, asset.equipment_type, "EXT-HTTP-OFF")
    offline_loan = issue(request, offline_asset, offline, due=timezone.now() + timedelta(days=2))
    offline_ext = services.request_loan_extension(
        request, offline_loan.pk, proposed_due_at=offline_loan.due_at + timedelta(days=1),
        expected=offline_loan.revision, steward=True,
    )
    services.decide_loan_extension(
        request, offline_ext.pk, loan_id=offline_loan.pk, approve=False, reason="Nicht möglich",
        expected=offline_loan.revision + 1,
    )
    offline_loan.refresh_from_db()
    notice = EquipmentNotice.objects.get(loan=offline_loan, kind="loan_extension_decision")
    assert notice.mail_event is None
    notice_path = reverse("equipment_admin:notice_list") + "?art=leihe"
    listing = client.get(notice_path)
    assert listing.status_code == HTTPStatus.OK
    assert str(notice.pk).encode() in listing.content
    assert str(notice.pk).encode() not in client.get(
        reverse("equipment_admin:notice_list") + "?art=reservierung",
    ).content
    done = client.post(notice_path, {
        "notice": str(notice.pk), "decision": str(notice.decision_id),
        "expected": offline_loan.revision, "note": "Persönlich informiert",
    })
    assert done.status_code == HTTPStatus.FOUND
    notice.refresh_from_db()
    assert notice.state == "done"
    del user, member_client, member


def test_loan_task_counts_scope_navigation_null_mfa_and_revocation(local_cms):
    request, manager, client, asset, _, member, member_client = scenario(
        local_cms, "loan-tasks", verify=True,
    )
    loan = issue(request, asset, member, due=timezone.now() + timedelta(hours=2))
    make_overdue(loan)
    extension = services.request_loan_extension(
        request, loan.pk, proposed_due_at=timezone.now() + timedelta(days=4),
        expected=loan.revision, steward=True,
    )
    assert extension.status == "requested"
    counts = selectors.equipment_pending_counts(request)
    assert counts["loan_overdue"] == 1 and counts["loan_extensions"] == 1
    assert selectors.pending_loan_counts(request) == {
        "loan_overdue": 1, "loan_extensions": 1, "loan_notices": 0,
    }
    # Old #78 count contract stays unchanged.
    assert set(selectors.pending_counts(request)) == {
        "requests", "extensions", "notices", "inventory",
    }
    page = client.get(reverse("accounts:home"))
    assert page.status_code == HTTPStatus.OK
    assert (reverse("equipment_admin:loan_list") + "?status=overdue").encode() in page.content
    assert (reverse("equipment_admin:loan_list") + "?verlaengerungen=1").encode() in page.content
    index = client.get(reverse("equipment_admin:index"))
    assert index.status_code == HTTPStatus.OK
    assert (reverse("equipment_admin:loan_list") + "?status=overdue").encode() in index.content
    assert (reverse("equipment_admin:loan_list") + "?verlaengerungen=1").encode() in index.content

    scoped, scoped_client = account(
        "loan-task-scoped", ISSUE, RETURN, scope=("equipment", str(asset.pk)),
    )
    grant = DirectPermissionGrant.objects.create(
        user=scoped, permission=MEMBERS_READ, scope_resource="members", scope_id=str(member.pk),
    )
    scoped_request = request_for(scoped, scoped_client)
    assert selectors.equipment_pending_counts(scoped_request)["loan_overdue"] == 1
    assert selectors.equipment_pending_counts(scoped_request)["loan_extensions"] == 1
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    zero = selectors.equipment_pending_counts(scoped_request)
    assert zero["loan_overdue"] == 0 and zero["loan_extensions"] == 0 and zero["loan_notices"] == 0
    grant.revoked_at = None
    grant.save(update_fields=["revoked_at"])
    assert portal.navigation_permissions(
        portal_request(scoped, scoped_client),
    )["equipment-admin"] is True
    scoped.mfa_device.delete()
    assert selectors.equipment_pending_counts(scoped_request)["loan_overdue"] == 0
    assert portal.navigation_permissions(
        portal_request(scoped, scoped_client),
    )["equipment-admin"] is False
    outsider, outsider_client = account("loan-task-outsider")
    outsider_request = request_for(outsider, outsider_client)
    assert selectors.equipment_pending_counts(outsider_request)["loan_overdue"] == 0
    assert portal.pending_tasks(portal_request(outsider, outsider_client)) == ()
    # Returning the loan removes overdue/extension obligations from every scoped count.
    loan.refresh_from_db()
    services.return_loan(request, loan.pk, expected=loan.revision, condition="ok")
    counts = selectors.equipment_pending_counts(request)
    assert counts["loan_overdue"] == 0 and counts["loan_extensions"] == 0
    del manager, client, member_client, member


def portal_request(user, client):
    from django.urls import resolve

    path = reverse("accounts:home")
    request = RequestFactory().get(path)
    request.user = user
    request.session = client.session
    request.resolver_match = resolve(path)
    return request


def test_loan_views_query_growth_bounded(local_cms):
    request, _, client, asset, user, member, member_client = scenario(
        local_cms, "loan-growth", verify=True,
    )
    loan = issue(request, asset, member, due=timezone.now() + timedelta(days=3))
    services.request_loan_extension(
        request_for(user, member_client), loan.pk,
        proposed_due_at=loan.due_at + timedelta(days=1), expected=loan.revision,
    )
    loan.refresh_from_db()
    paths = [
        (member_client, reverse("equipment:my_loans"), 75),
        (member_client, reverse("equipment:member_loan_detail", args=[loan.pk]), 70),
        (member_client, reverse("equipment:catalog"), 75),
        (client, reverse("equipment_admin:index"), 90),
        (client, reverse("equipment_admin:loan_list"), 95),
        (client, reverse("equipment_admin:loan_create"), 110),
        (client, reverse("equipment_admin:loan_detail", args=[loan.pk]), 135),
        (client, reverse("equipment_admin:notice_list"), 105),
        (client, reverse("equipment_admin:notice_list") + "?art=leihe", 105),
    ]

    def counts():
        result = []
        for browser, url, _budget in paths:
            with CaptureQueriesContext(connection) as queries:
                response = browser.get(url)
                assert response.status_code == HTTPStatus.OK, url
            result.append(len(queries))
        return result

    small = counts()
    for index in range(8):
        extra_user, extra_member, _extra_client = make_member(f"loan-growth-{index}")
        verify_email(extra_user)
        extra_asset = make_asset(
            request.user, client, asset.equipment_type, f"GROW-{index}",
        )
        extra = issue(
            request, extra_asset, extra_member, due=timezone.now() + timedelta(days=4),
        )
        services.return_loan(request, extra.pk, expected=extra.revision, condition="ok")
    large = counts()
    print("Loan SQL (1 -> 9):", small, large)
    assert large == small
    assert all(count <= budget for count, (_browser, _url, budget) in zip(large, paths, strict=True))
    assert max(large) <= MAX_LOAN_QUERIES


def test_dashboard_query_budget_with_realistic_loan_role(local_cms):
    actor, client = account(
        "loan-query-budget",
        PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBERS_READ,
        PermissionCode.MEMBER_ACCOUNTS_READ, PermissionCode.MEMBER_INVITATIONS_SEND,
        PermissionCode.CONTENT_EDIT, PermissionCode.CONTENT_PUBLISH,
        PermissionCode.CONTENT_READ_INTERNAL, PermissionCode.CONTENT_READ_BOARD,
        PermissionCode.EQUIPMENT_INVENTORY_MANAGE,
        PermissionCode.EQUIPMENT_RESERVATION_MANAGE,
        PermissionCode.EQUIPMENT_LOAN_ISSUE,
        PermissionCode.EQUIPMENT_LOAN_RETURN,
    )
    seed_members(actor, 25)
    seed_news(actor, 50)
    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse("accounts:home"))
    assert response.status_code == HTTPStatus.OK
    assert len(queries) <= DASHBOARD_QUERY_BUDGET, len(queries)
