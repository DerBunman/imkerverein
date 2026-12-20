"""PostgreSQL integration tests for #88 Gerätewart overview, exports and reminders."""
import csv
import io
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from http import HTTPStatus
from threading import Barrier
from unittest.mock import patch

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.db import close_old_connections, connection
from django.test import Client, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import DirectPermissionGrant
from equipment import export, notifications, reminder_config, reminders, selectors, services
from equipment.models import (
    EquipmentExportRun,
    EquipmentNotice,
    EquipmentReminderSettings,
    EquipmentReminderSettingsAudit,
    Loan,
    LoanEvent,
)
from notifications import outbox
from notifications.models import OutboxMessage

from .helpers import account
from .test_equipment import (
    INVENTORY,
    MEMBERS_MANAGE,
    MEMBERS_READ,
    RESERVATION,
    make_asset,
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

DEFAULT_DUE_SOON_HOURS = 24
DEFAULT_OVERDUE_REPEAT_DAYS = 7
CONFIGURED_DUE_SOON_HOURS = 48
CONFIGURED_REPEAT_DAYS = 3
TWO_INTERVALS = 2
THREE_INTERVALS = 3
BATCH_LIMIT = 2
TWO_RETURNS = 2
TWELVE_RETURNS = 12
DASHBOARD_QUERY_BUDGET = 90
TWO_EXPORT_ROWS = 2
TWO_LOANS = 2


def csv_rows(response):
    return list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig")), delimiter=";"))


def ids(content):
    return re.findall(r'\bid="([^"]+)"', content)


def issued_request(manager, client):
    return request_for(manager, client)


# --- Reminder settings --------------------------------------------------------


def test_reminder_settings_scope_bounds_csrf_and_audit(local_cms):
    request, manager, client, asset, member_user, member, _ = scenario(
        local_cms, "reminder-settings", verify=True,
    )
    path = reverse("equipment_admin:reminder_settings")
    index = reverse("equipment_admin:index")
    assert client.get(path).status_code == HTTPStatus.OK
    assert client.get(path).context["current"].due_soon_hours == DEFAULT_DUE_SOON_HOURS
    assert client.get(path).context["current"].overdue_repeat_days == DEFAULT_OVERDUE_REPEAT_DAYS
    assert path.encode() in client.get(index).content

    strict = Client(enforce_csrf_checks=True)
    strict.force_login(manager)
    assert strict.post(path, {"expected": 0, "due_soon_hours": "12", "overdue_repeat_days": "3"}).status_code == HTTPStatus.FORBIDDEN
    assert not EquipmentReminderSettings.objects.exists()

    invalid = client.post(path, {"expected": 0, "due_soon_hours": "0", "overdue_repeat_days": "31"})
    assert invalid.status_code == HTTPStatus.BAD_REQUEST
    assert not EquipmentReminderSettings.objects.exists()
    with pytest.raises(ValidationError):
        reminder_config.update_settings(
            request, expected=0, due_soon_hours=169, overdue_repeat_days=7,
        )
    with pytest.raises(ValidationError):
        reminder_config.update_settings(
            request, expected=0, due_soon_hours=24, overdue_repeat_days=0,
        )

    saved = client.post(path, {"expected": 0, "due_soon_hours": "48", "overdue_repeat_days": "3"})
    assert saved.status_code == HTTPStatus.FOUND
    row = EquipmentReminderSettings.objects.get()
    assert (row.due_soon_hours, row.overdue_repeat_days, row.revision) == (48, 3, 1)
    audit = EquipmentReminderSettingsAudit.objects.get()
    assert audit.actor == manager and audit.changed_fields == ["due_soon_hours", "overdue_repeat_days"]
    assert (
        audit.before["due_soon_hours"] == DEFAULT_DUE_SOON_HOURS
        and audit.after["due_soon_hours"] == CONFIGURED_DUE_SOON_HOURS
    )
    page = client.get(path)
    assert b"48 Stunden" in page.content and b"alle 3 Tage" in page.content
    assert b"Stand 1" in page.content
    assert b"Vorlauf vor F" in page.content

    stale = client.post(path, {"expected": 0, "due_soon_hours": "12", "overdue_repeat_days": "5"})
    assert stale.status_code == HTTPStatus.BAD_REQUEST
    row.refresh_from_db()
    assert (row.due_soon_hours, row.overdue_repeat_days, row.revision) == (48, 3, 1)
    assert EquipmentReminderSettingsAudit.objects.count() == 1

    # Scoped loan managers and inventory-only managers may not change global settings.
    scoped, scoped_client = account(
        "reminder-settings-scoped", ISSUE, RETURN, MEMBERS_READ,
        scope=("equipment", str(asset.pk)),
    )
    assert scoped_client.get(path).status_code == HTTPStatus.FORBIDDEN
    assert scoped_client.post(path, {"expected": 1, "due_soon_hours": "12", "overdue_repeat_days": "5"}).status_code == HTTPStatus.FORBIDDEN
    assert path.encode() not in scoped_client.get(index).content
    inventory_only, inventory_client = account("reminder-settings-inventory", INVENTORY)
    assert inventory_client.get(path).status_code == HTTPStatus.OK
    assert path.encode() in inventory_client.get(index).content
    assert Client().get(path).status_code == HTTPStatus.FORBIDDEN
    no_mfa, no_mfa_client = account("reminder-settings-no-mfa", ISSUE, RETURN)
    no_mfa.mfa_device.delete()
    assert no_mfa_client.get(path).status_code == HTTPStatus.FORBIDDEN
    del scoped, scoped_client, inventory_only, inventory_client, no_mfa, no_mfa_client, request, member_user, member


# --- Reminder scheduler -------------------------------------------------------


def test_due_soon_once_before_due_and_configuration_change(monkeypatch, local_cms):
    request, manager, client, asset, member_user, member, member_client = scenario(
        local_cms, "due-soon", verify=True,
    )
    due = timezone.now() + timedelta(hours=2)
    loan = issue(request, asset, member, due=due)
    assert reminders.schedule_due() == 1
    notice = EquipmentNotice.objects.get(loan=loan, kind="loan_due_soon")
    assert notice.state == "pending" and notice.recipient_kind == "member"
    assert notice.mail_event is not None
    assert notice.reminder_due_at == loan.due_at
    assert notice.reminder_scheduled_for == loan.due_at - timedelta(hours=24)
    event = loan.events.get(action="due_soon_reminder")
    assert event.actor is None and event.details["mail"] is True
    assert event.details["scheduled_for"] == (loan.due_at - timedelta(hours=24)).isoformat()
    job = OutboxMessage.objects.get(pk=notice.mail_event)
    payload = outbox.decode(job)
    assert payload["kind"] == "loan_due_soon"
    assert payload["reminder_due_at"] == notice.reminder_due_at.isoformat()
    assert payload["reminder_scheduled_for"] == notice.reminder_scheduled_for.isoformat()
    assert payload["context"] == {"path": reverse("equipment:my_loans")}
    assert outbox.delivery_allowed(job, payload)
    assert reminders.schedule_due() == 0
    assert EquipmentNotice.objects.filter(loan=loan, kind="loan_due_soon").count() == 1
    assert OutboxMessage.objects.filter(kind="loan_due_soon").count() == 1
    # Delivered text uses the due-soon subject/template and no decision binding.
    assert outbox.run_batch().get("sent", 0) >= 1
    job.refresh_from_db()
    assert job.state == "sent"

    # Not scheduled before the configured lead window; changing the lead
    # schedules once in the new window and never duplicates the same cycle.
    other = make_asset(manager, client, asset.equipment_type, "DUE-SOON-OTHER")
    far_due = timezone.now() + timedelta(hours=30)
    far_loan = issue(request, other, member, due=far_due)
    assert reminders.schedule_due() == 0
    reminder_config.update_settings(request, expected=0, due_soon_hours=48, overdue_repeat_days=7)
    assert reminders.schedule_due() == 1
    assert EquipmentNotice.objects.filter(loan=far_loan, kind="loan_due_soon").count() == 1
    reminder_config.update_settings(request, expected=1, due_soon_hours=36, overdue_repeat_days=7)
    assert reminders.schedule_due() == 0
    del member_user, member, member_client


def test_overdue_repeats_each_configured_interval_without_duplicates(monkeypatch, local_cms):
    request, manager, client, asset, member_user, member, _ = scenario(
        local_cms, "overdue-repeat", verify=True,
    )
    base = timezone.now()
    due = base - timedelta(minutes=1)
    loan = issue(request, asset, member, due=base + timedelta(hours=2))
    Loan.objects.filter(pk=loan.pk).update(issued_at=base - timedelta(days=2), due_at=due)
    loan.refresh_from_db()
    clock = [base]

    with patch("django.utils.timezone.now", side_effect=lambda: clock[0]):
        assert reminders.schedule_due() == 1
        first = EquipmentNotice.objects.get(loan=loan, kind="loan_overdue")
        assert first.reminder_scheduled_for == due
        assert reminders.schedule_due() == 0
        assert EquipmentNotice.objects.filter(loan=loan, kind="loan_overdue").count() == 1
        clock[0] = base + timedelta(days=6)
        assert reminders.schedule_due() == 0
        clock[0] = base + timedelta(days=7, minutes=1)
        assert reminders.schedule_due() == 1
        assert EquipmentNotice.objects.filter(
            loan=loan, kind="loan_overdue",
        ).count() == TWO_INTERVALS
        second = EquipmentNotice.objects.filter(
            loan=loan, kind="loan_overdue",
        ).exclude(pk=first.pk).get()
        assert second.reminder_scheduled_for == due + timedelta(days=7)
        assert second.legacy_reminder is False
        second_job = OutboxMessage.objects.get(pk=second.mail_event)
        stripped = {
            key: value for key, value in outbox.decode(second_job).items()
            if key not in {"reminder_due_at", "reminder_scheduled_for"}
        }
        assert not outbox.delivery_allowed(second_job, stripped)
        assert reminders.schedule_due() == 0
    # Configured interval change applies to future intervals.
    reminder_config.update_settings(
        request, expected=0, due_soon_hours=24, overdue_repeat_days=3,
    )
    clock[0] = base + timedelta(days=10, minutes=1)
    with patch("django.utils.timezone.now", side_effect=lambda: clock[0]):
        assert reminders.schedule_due() == 1
        assert EquipmentNotice.objects.filter(
            loan=loan, kind="loan_overdue",
        ).count() == THREE_INTERVALS
        assert reminders.schedule_due() == 0
    assert LoanEvent.objects.filter(
        loan=loan, action="overdue_reminder",
    ).count() == THREE_INTERVALS
    del member_user, member


@pytest.mark.django_db(transaction=True)
def test_parallel_worker_runs_create_one_due_soon_reminder(local_cms):
    from members.models import MembershipType

    MembershipType.objects.get_or_create(key="ORDINARY", defaults={"name": "Synthetischer Testtyp"})
    manager, client = account("parallel-due-soon", INVENTORY, ISSUE, RETURN, MEMBERS_READ, MEMBERS_MANAGE)
    from .test_equipment import make_loans

    make_loans(True, actor=manager)
    type_ = make_type(manager, client)
    asset = make_asset(manager, client, type_, "PAR-REMIND")
    user, member, _ = make_member("parallel-due-soon-member")
    verify_email(user)
    loan = issue(
        request_for(manager, client), asset, member, due=timezone.now() + timedelta(hours=2),
    )
    barrier = Barrier(2)

    def worker(_):
        close_old_connections()
        try:
            barrier.wait(timeout=10)
            return reminders.schedule_due()
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        counts = list(pool.map(worker, [1, 2]))
    assert sum(counts) == 1
    assert EquipmentNotice.objects.filter(loan=loan, kind="loan_due_soon").count() == 1
    assert OutboxMessage.objects.filter(kind="loan_due_soon").count() == 1
    assert reminders.schedule_due() == 0


def test_reminder_scheduler_batch_limit(monkeypatch, local_cms):
    request, manager, client, asset, member_user, member, _ = scenario(
        local_cms, "reminder-batch-limit", verify=True,
    )
    now = timezone.now()
    for index in range(3):
        extra = make_asset(manager, client, asset.equipment_type, f"BATCH-{index}")
        issue(request, extra, member, due=now + timedelta(hours=2))
    monkeypatch.setattr(reminders, "MAX_LOANS", BATCH_LIMIT)
    assert reminders.schedule_due() == BATCH_LIMIT
    assert reminders.schedule_due() == 1
    assert reminders.schedule_due() == 0
    assert EquipmentNotice.objects.filter(kind="loan_due_soon").count() == THREE_INTERVALS


def test_manual_fallback_without_transport_ready_and_scheduled_command(local_cms):
    request, manager, client, asset, member_user, member, _ = scenario(
        local_cms, "manual-no-transport", verify=True,
    )
    loan = issue(request, asset, member, due=timezone.now() + timedelta(hours=2))
    with patch("notifications.mail.transport_ready", return_value=False):
        assert reminders.schedule_due() == 1
    notice = EquipmentNotice.objects.get(loan=loan, kind="loan_due_soon")
    assert notice.mail_event is None and notice.state == "pending"
    assert not OutboxMessage.objects.filter(kind="loan_due_soon").exists()
    service_counts = selectors.equipment_pending_counts(request)
    assert service_counts["loan_notices"] >= 1

    other_asset = make_asset(manager, client, asset.equipment_type, "NO-TRANSPORT-2")
    other = issue(request, other_asset, member, due=timezone.now() + timedelta(hours=3))
    with override_settings(CONTACT_FORM_TEST_MODE=False):
        call_command("mail_outbox", "--scheduled")
    other_notice = EquipmentNotice.objects.get(loan=other, kind="loan_due_soon")
    assert other_notice.mail_event is None and other_notice.state == "pending"
    assert not OutboxMessage.objects.filter(kind="loan_due_soon").exists()
    del member_user, member


def test_extension_and_return_supersede_open_reminders_and_reset_due_cycle(monkeypatch, local_cms):
    request, manager, client, asset, member_user, member, member_client = scenario(
        local_cms, "reminder-extension", verify=True,
    )
    base = timezone.now()
    due = base + timedelta(hours=2)
    loan = issue(request, asset, member, due=due)
    assert reminders.schedule_due() == 1
    old_notice = EquipmentNotice.objects.get(loan=loan, kind="loan_due_soon")
    old_job = OutboxMessage.objects.get(pk=old_notice.mail_event)
    old_payload = outbox.decode(old_job)
    assert outbox.delivery_allowed(old_job, old_payload)
    proposed = base + timedelta(days=3)
    loan.refresh_from_db()
    extension = services.request_loan_extension(
        request_for(member_user, member_client), loan.pk, proposed_due_at=proposed,
        expected=loan.revision,
    )
    loan.refresh_from_db()
    services.decide_loan_extension(
        request, extension.pk, loan_id=loan.pk, approve=True, reason="",
        expected=loan.revision,
    )
    loan.refresh_from_db()
    old_notice.refresh_from_db()
    assert old_notice.state == "superseded"
    assert not outbox.delivery_allowed(old_job, old_payload)
    # New due date is outside lead; advance the clock into the new window.
    with patch("django.utils.timezone.now", side_effect=lambda: proposed - timedelta(hours=1)):
        assert reminders.schedule_due() == 1
    new_notice = EquipmentNotice.objects.get(loan=loan, kind="loan_due_soon", state="pending")
    assert new_notice.pk != old_notice.pk
    assert new_notice.reminder_due_at == proposed
    # Return supersedes the open new reminder and ends all future scheduling.
    loan.refresh_from_db()
    services.return_loan(request, loan.pk, expected=loan.revision, condition="ok")
    new_notice.refresh_from_db()
    assert new_notice.state == "superseded"
    assert reminders.schedule_due() == 0
    assert not EquipmentNotice.objects.filter(
        loan=loan, kind__in=("loan_due_soon", "loan_overdue"), state="pending",
    ).exists()


def test_overdue_extension_supersedes_open_overdue_and_new_cycle_starts(monkeypatch, local_cms):
    request, manager, client, asset, member_user, member, member_client = scenario(
        local_cms, "reminder-overdue-extension", verify=True,
    )
    base = timezone.now()
    loan = issue(request, asset, member, due=base + timedelta(hours=2))
    Loan.objects.filter(pk=loan.pk).update(issued_at=base - timedelta(days=2), due_at=base - timedelta(minutes=1))
    loan.refresh_from_db()
    assert reminders.schedule_due() == 1
    notice = EquipmentNotice.objects.get(loan=loan, kind="loan_overdue")
    job = OutboxMessage.objects.get(pk=notice.mail_event)
    proposed = base + timedelta(days=4)
    extension = services.request_loan_extension(
        request_for(member_user, member_client), loan.pk, proposed_due_at=proposed,
        expected=loan.revision,
    )
    loan.refresh_from_db()
    services.decide_loan_extension(
        request, extension.pk, loan_id=loan.pk, approve=True, reason="",
        expected=loan.revision,
    )
    notice.refresh_from_db()
    assert notice.state == "superseded"
    assert not outbox.delivery_allowed(job, outbox.decode(job))
    with patch("django.utils.timezone.now", side_effect=lambda: proposed - timedelta(hours=1)):
        assert reminders.schedule_due() == 1
    fresh = EquipmentNotice.objects.get(loan=loan, kind="loan_due_soon", state="pending")
    assert fresh.reminder_due_at == proposed


# --- Dashboard overview / contact privacy / query growth ---------------------


def _dashboard_fixture(local_cms, name):
    request, manager, client, asset, member_user, member, member_client = scenario(
        local_cms, name, verify=True,
    )
    # scenario already provides one available asset; add every other category.
    maintenance = make_asset(manager, client, asset.equipment_type, f"{name}-MAINT")
    services.set_asset_status(
        request, maintenance.pk, status="maintenance", reason="Defekt", condition="kaputt",
        expected=maintenance.revision,
    )
    retired = make_asset(manager, client, asset.equipment_type, f"{name}-RET")
    services.set_asset_status(
        request, retired.pk, status="retired", reason="Ausgemustert", condition="alt",
        expected=retired.revision,
    )
    member.phone = "02251 12345"
    member.mobile = "0170 1234567"
    member.save(update_fields=["phone", "mobile"])
    now = timezone.now()
    loaned = make_asset(manager, client, asset.equipment_type, f"{name}-LOAN")
    issue(request, loaned, member, due=now + timedelta(days=2))
    overdue_asset = make_asset(manager, client, asset.equipment_type, f"{name}-OVERDUE")
    overdue_loan = issue(request, overdue_asset, member, due=now + timedelta(hours=2))
    make_overdue(overdue_loan, now=now)
    reserved_asset = make_asset(manager, client, asset.equipment_type, f"{name}-RES")
    reservation = make_reservation(member_user, member_client, reserved_asset, start_in_days=5, days=2)
    services.confirm_reservation(request, reservation.pk, expected=0)
    return {
        "request": request, "manager": manager, "client": client, "asset": asset,
        "member_user": member_user, "member": member, "member_client": member_client,
        "maintenance": maintenance, "retired": retired, "loaned": loaned,
        "overdue_asset": overdue_asset, "reserved": reserved_asset,
    }


def test_dashboard_metrics_search_filter_returns_contact_and_ids(local_cms):
    data = _dashboard_fixture(local_cms, "dash")
    client = data["client"]
    member = data["member"]
    path = reverse("equipment_admin:index")
    response = client.get(path)
    assert response.status_code == HTTPStatus.OK
    assert response.context["metrics"] == {
        "available": 1, "reserved": 1, "loaned": 1, "overdue": 1,
        "maintenance": 1, "retired": 1, "unclear": 0,
    }
    content = response.content.decode()
    for label in ("Verfügbar", "Reserviert", "Verliehen", "Überfällig", "Wartung/defekt", "Ausgemustert"):
        assert label in content
    assert "Defekt" in content and "kaputt" in content
    assert "datalist" not in content
    assert len(ids(content)) == len(ids(content)) and len(ids(content)) == len(set(ids(content)))
    # Search and status filter apply before pagination.
    filtered = client.get(path, {"status": "maintenance"})
    assert filtered.status_code == HTTPStatus.OK
    assert [row["asset"].pk for row in filtered.context["asset_rows"]] == [data["maintenance"].pk]
    searched = client.get(path, {"q": "MAINT"})
    assert [row["asset"].pk for row in searched.context["asset_rows"]] == [data["maintenance"].pk]
    assert client.get(path, {"q": "does-not-exist"}).context["asset_rows"] == []
    assert b"Keine Ger" in client.get(path, {"q": "does-not-exist"}).content

    # Upcoming returns are paginated, ordered by due date, and show contact drafts.
    returns = response.context["return_rows"]
    assert len(returns) == TWO_RETURNS
    assert [row["loan"].asset_id for row in returns] == [data["overdue_asset"].pk, data["loaned"].pk]
    assert returns[0]["overdue"] is True and returns[1]["overdue"] is False
    assert returns[0]["member_name"] == member.display_name
    assert returns[0]["contact"]["email_href"].startswith("mailto:") or returns[0]["contact"]["email"] == ""
    assert f"mailto:{member.contact_email}" in content
    assert "tel:0225112345" in content and "tel:01701234567" in content
    assert "Ausleihen als CSV exportieren" in content
    assert "Inventar als CSV exportieren" in content
    assert reverse("equipment_admin:reminder_settings").encode() in response.content
    del data


def test_dashboard_returns_paginated_and_query_growth_deterministic(local_cms):
    request, manager, client, asset, member_user, member, _ = scenario(
        local_cms, "dash-growth", verify=True,
    )
    path = reverse("equipment_admin:index")
    small = None
    for index in range(TWELVE_RETURNS):
        extra_asset = make_asset(manager, client, asset.equipment_type, f"GROWTH-RET-{index}")
        issue(
            request, extra_asset, member,
            due=timezone.now() + timedelta(hours=index + 1),
        )
    with CaptureQueriesContext(connection) as small_queries:
        first = client.get(path)
    assert first.status_code == HTTPStatus.OK
    assert first.context["returns_page"].paginator.count == TWELVE_RETURNS
    assert len(first.context["return_rows"]) == selectors.RETURNS_PAGE_SIZE
    assert len(small_queries) <= DASHBOARD_QUERY_BUDGET
    small = len(small_queries)
    second = client.get(path, {"returns_page": 2})
    assert second.status_code == HTTPStatus.OK
    assert len(second.context["return_rows"]) == TWO_RETURNS
    for index in range(TWELVE_RETURNS, 30):
        extra_asset = make_asset(manager, client, asset.equipment_type, f"GROWTH-RET-{index}")
        issue(
            request, extra_asset, member,
            due=timezone.now() + timedelta(hours=index + 1),
        )
    with CaptureQueriesContext(connection) as large_queries:
        large = client.get(path)
    assert large.status_code == HTTPStatus.OK
    assert len(large.context["return_rows"]) == selectors.RETURNS_PAGE_SIZE
    assert len(large_queries) == small
    assert len(large_queries) <= DASHBOARD_QUERY_BUDGET


def test_dashboard_contact_requires_fresh_member_scope_and_hides_links(local_cms):
    request, manager, client, asset, member_user, member, member_client = scenario(
        local_cms, "dash-member-scope", verify=True,
    )
    member.phone = "02251 99999"
    member.save(update_fields=["phone"])
    loan = issue(request, asset, member, due=timezone.now() + timedelta(hours=2))

    scoped, scoped_client = account(
        "dash-loan-scoped", ISSUE, RETURN, scope=("equipment", str(asset.pk)),
    )
    path = reverse("equipment_admin:index")
    without = scoped_client.get(path)
    assert without.status_code == HTTPStatus.OK
    text = without.content.decode()
    assert member.display_name not in text
    assert member.contact_email not in text and "99999" not in text
    assert "mailto:" not in text and "tel:" not in text
    assert "Ausleihen als CSV exportieren" not in text
    # Anonymized occupancy is still counted without member scope; it is never
    # reported as free/available.
    assert without.context["metrics"]["loaned"] == 1
    assert without.context["metrics"]["available"] == 0
    assert without.context["asset_rows"][0]["status"] == "loaned"
    assert without.context["return_rows"] == []
    assert without.context["returns_restricted"] is True
    assert "Mitglieder-Scope fehlt" in text

    grant = DirectPermissionGrant.objects.create(
        user=scoped, permission=MEMBERS_READ, scope_resource="members", scope_id=str(member.pk),
    )
    with_scope = scoped_client.get(path)
    assert with_scope.status_code == HTTPStatus.OK
    content = with_scope.content.decode()
    assert member.display_name in content
    assert f"mailto:{member.contact_email}" in content and "tel:0225199999" in content
    assert "Ausleihen als CSV exportieren" in content
    assert with_scope.context["metrics"]["loaned"] == 1
    assert with_scope.context["returns_restricted"] is False
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    revoked = scoped_client.get(path)
    assert member.display_name not in revoked.content.decode()
    assert revoked.context["return_rows"] == []
    assert revoked.context["metrics"]["loaned"] == 1
    assert "Ausleihen als CSV exportieren" not in revoked.content.decode()
    # Foreign asset loan is never visible to the scoped manager.
    other_type = make_type(manager, client, "Fremd-Dashboard")
    other_asset = make_asset(manager, client, other_type, "FOREIGN-DASH")
    other_user, other_member, _ = make_member("dash-foreign-member")
    issue(request, other_asset, other_member, due=timezone.now() + timedelta(days=1))
    again = scoped_client.get(path)
    assert other_member.display_name not in again.content.decode()
    assert b"FOREIGN-DASH" not in again.content
    del scoped, scoped_client, grant, other_user, other_member, loan


# --- Scoped CSV exports ------------------------------------------------------


def test_inventory_csv_scope_links_filter_and_formula_safety(local_cms):
    manager, client = account("dash-export-inventory", INVENTORY, MEMBERS_READ)
    type_ = make_type(manager, client, "Exporttyp", max_loan_days=14)
    own = make_asset(manager, client, type_, "EXP-OWN")
    own.description = "=1+1"
    own.save(update_fields=["description"])
    services.set_asset_status(
        request_for(manager, client), own.pk, status="maintenance", reason="Defekt",
        condition="kaputt", expected=own.revision,
    )
    other_type = make_type(manager, client, "Fremd-Exporttyp")
    make_asset(manager, client, other_type, "EXP-FOREIGN")
    path = reverse("equipment_admin:inventory_export")
    index = reverse("equipment_admin:index")
    assert path.encode() in client.get(index).content
    response = client.post(path)
    assert response.status_code == HTTPStatus.OK
    assert response["Content-Type"] == "text/csv; charset=utf-8"
    assert response["Content-Disposition"] == 'attachment; filename="geraeteinventar.csv"'
    assert "no-store" in response["Cache-Control"]
    rows = csv_rows(response)
    assert [row["Inventarnummer"] for row in rows] == ["EXP-OWN", "EXP-FOREIGN"]
    own_row = next(row for row in rows if row["Inventarnummer"] == "EXP-OWN")
    assert own_row["Beschreibung"] == "'=1+1"
    assert own_row["Bestandsstatus"] == "Wartung" and own_row["Grund"] == "Defekt"
    assert own_row["Belegungsstatus"] == "Belegung nicht sichtbar"
    assert own_row["Höchstleihdauer (Tage)"] == "14"
    assert "Mitglied" not in own_row
    run = EquipmentExportRun.objects.get(kind="inventory")
    assert run.actor == manager and run.row_count == TWO_EXPORT_ROWS and run.filtered is False
    assert "Mitglied" not in str(run.columns) and "1+1" not in str(run.columns)

    scoped, scoped_client = account(
        "dash-export-inventory-scoped", INVENTORY, scope=("equipment", str(type_.pk)),
    )
    scoped_rows = csv_rows(scoped_client.post(path))
    assert [row["Inventarnummer"] for row in scoped_rows] == ["EXP-OWN"]
    filtered = csv_rows(client.post(path, {"q": "EXP-", "status": "maintenance"}))
    assert [row["Inventarnummer"] for row in filtered] == ["EXP-OWN"]
    assert csv_rows(client.post(path, {"q": "FOREIGN"}))[0]["Inventarnummer"] == "EXP-FOREIGN"
    assert csv_rows(scoped_client.post(path, {"q": "FREMD"})) == []
    DirectPermissionGrant.objects.filter(user=scoped, permission=INVENTORY).update(revoked_at=timezone.now())
    assert scoped_client.post(path).status_code == HTTPStatus.FORBIDDEN
    del manager, client, scoped, scoped_client


def test_inventory_csv_links_validation_csrf_audit_and_limits(local_cms, monkeypatch):
    manager, client = account("dash-export-inventory-limits", INVENTORY, MEMBERS_READ)
    type_ = make_type(manager, client, "Exportgrenze")
    make_asset(manager, client, type_, "EXP-LIMIT")
    path = reverse("equipment_admin:inventory_export")
    index = reverse("equipment_admin:index")
    assert client.get(path).status_code == HTTPStatus.METHOD_NOT_ALLOWED
    assert not EquipmentExportRun.objects.exists()
    assert client.post(path).status_code == HTTPStatus.OK
    filtered_page = client.get(index, {"q": "EXP-", "status": "maintenance"})
    content = filtered_page.content.decode()
    assert f'action="{path}"' in content
    assert 'name="q" value="EXP-"' in content
    assert 'name="status" value="maintenance"' in content
    runs_before = EquipmentExportRun.objects.count()
    assert client.post(path, {"status": "quatsch"}).status_code == HTTPStatus.BAD_REQUEST
    assert EquipmentExportRun.objects.count() == runs_before
    strict = Client(enforce_csrf_checks=True)
    strict.force_login(manager)
    assert strict.post(path).status_code == HTTPStatus.FORBIDDEN
    assert EquipmentExportRun.objects.count() == runs_before
    monkeypatch.setattr(export, "MAX_ROWS", 0)
    too_large = client.post(path)
    assert too_large.status_code == HTTPStatus.BAD_REQUEST
    assert too_large.context["message"].startswith("Maximal 0 Ger")
    assert "Export nicht m".encode() in too_large.content
    monkeypatch.setattr(export, "MAX_ROWS", 500)
    assert EquipmentExportRun.objects.count() == runs_before


def test_inventory_csv_permission_boundaries(local_cms):
    manager, client = account("dash-export-inventory-denied", INVENTORY, MEMBERS_READ)
    path = reverse("equipment_admin:inventory_export")
    index = reverse("equipment_admin:index")
    reservation_only, reservation_client = account("dash-export-no-inventory", RESERVATION)
    assert path.encode() not in reservation_client.get(index).content
    assert reservation_client.post(path).status_code == HTTPStatus.FORBIDDEN
    assert reservation_client.post(path, {"status": "quatsch"}).status_code == HTTPStatus.FORBIDDEN
    assert Client().post(path).status_code == HTTPStatus.FORBIDDEN
    assert Client().post(path, {"status": "quatsch"}).status_code == HTTPStatus.FORBIDDEN
    assert client.post(path, {"status": "quatsch"}).status_code == HTTPStatus.BAD_REQUEST
    no_mfa, no_mfa_client = account("dash-export-no-mfa", INVENTORY)
    no_mfa.mfa_device.delete()
    assert no_mfa_client.post(path).status_code == HTTPStatus.FORBIDDEN
    del manager, client, reservation_only, reservation_client, no_mfa, no_mfa_client


def test_loan_csv_requires_loan_and_fresh_member_scope(local_cms):
    request, manager, client, asset, member_user, member, _ = scenario(
        local_cms, "dash-export-loans", verify=True,
    )
    member.phone = "+49225177777"
    member.given_names = "=Demo"
    member.save(update_fields=["phone", "given_names"])
    own_loan = issue(request, asset, member, due=timezone.now() + timedelta(hours=2))
    other_type = make_type(manager, client, "Export-Fremd")
    other_asset = make_asset(manager, client, other_type, "LOAN-FOREIGN")
    other_user, other_member, _ = make_member("dash-export-other")
    issue(request, other_asset, other_member, due=timezone.now() + timedelta(days=2))

    scoped, scoped_client = account(
        "dash-export-loan-scoped", ISSUE, RETURN, scope=("equipment", str(asset.pk)),
    )
    path = reverse("equipment_admin:loan_export")
    index = reverse("equipment_admin:index")
    assert scoped_client.post(path).status_code == HTTPStatus.FORBIDDEN
    assert path.encode() not in scoped_client.get(index).content
    grant = DirectPermissionGrant.objects.create(
        user=scoped, permission=MEMBERS_READ, scope_resource="members", scope_id=str(member.pk),
    )
    filtered_index = scoped_client.get(index, {"q": "LOAN-", "status": "overdue"})
    content = filtered_index.content.decode()
    assert f'action="{path}"' in content
    assert 'name="q" value="LOAN-"' in content
    assert 'name="status" value="overdue"' in content
    assert path.encode() in scoped_client.get(index).content
    response = scoped_client.post(path)
    assert response.status_code == HTTPStatus.OK
    assert response["Content-Disposition"] == 'attachment; filename="ausleihen.csv"'
    assert "no-store" in response["Cache-Control"]
    rows = csv_rows(response)
    assert len(rows) == 1
    assert rows[0]["Inventarnummer"] == asset.inventory_number
    assert rows[0]["Mitglied"].startswith("'=Demo ")
    assert rows[0]["Telefon"] == "'+49225177777"
    assert other_member.display_name not in response.content.decode()
    run = EquipmentExportRun.objects.get(kind="loans")
    assert run.actor == scoped and run.row_count == 1 and run.filtered is False
    assert "Formel" not in str(run.columns)
    assert scoped_client.post(path, {"status": "quatsch"}).status_code == HTTPStatus.BAD_REQUEST
    assert client.post(path, {"status": "maintenance"}).status_code == HTTPStatus.OK
    assert csv_rows(client.post(path, {"status": "maintenance"})) == []
    assert client.post(path).status_code == HTTPStatus.OK
    assert len(csv_rows(client.post(path))) == TWO_LOANS
    assert len(csv_rows(client.post(path, {"q": "FOREIGN"}))) == 1
    assert csv_rows(client.post(path, {"status": "overdue"})) == []
    assert client.get(path).status_code == HTTPStatus.METHOD_NOT_ALLOWED

    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    assert scoped_client.post(path).status_code == HTTPStatus.FORBIDDEN
    assert path.encode() not in scoped_client.get(index).content
    del own_loan, other_user, other_member


def test_loan_csv_permission_boundaries(local_cms):
    request, manager, client, asset, member_user, member, _ = scenario(
        local_cms, "dash-export-loan-denied", verify=True,
    )
    path = reverse("equipment_admin:loan_export")
    reader, reader_client = account("dash-export-reader", MEMBERS_READ)
    assert reader_client.post(path).status_code == HTTPStatus.FORBIDDEN
    assert reader_client.post(path, {"status": "quatsch"}).status_code == HTTPStatus.FORBIDDEN
    no_member_loan, no_member_client = account(
        "dash-export-loan-nomember", ISSUE, scope=("equipment", str(asset.pk)),
    )
    assert no_member_client.post(path).status_code == HTTPStatus.FORBIDDEN
    assert no_member_client.post(path, {"status": "quatsch"}).status_code == HTTPStatus.FORBIDDEN
    assert Client().post(path).status_code == HTTPStatus.FORBIDDEN
    assert Client().post(path, {"status": "quatsch"}).status_code == HTTPStatus.FORBIDDEN
    del request, manager, client, member_user, member, reader, reader_client
    del no_member_loan, no_member_client


def test_dashboard_anonymized_occupancy_and_unclear_without_occupancy_scope(local_cms):
    request, manager, client, asset, member_user, member, member_client = scenario(
        local_cms, "dash-anon", verify=True,
    )
    loan = issue(request, asset, member, due=timezone.now() + timedelta(hours=2))
    inventory_only, inventory_client = account("dash-anon-inventory", INVENTORY)
    page = inventory_client.get(reverse("equipment_admin:index"))
    assert page.status_code == HTTPStatus.OK
    assert page.context["metrics"]["available"] == 0
    assert page.context["metrics"]["loaned"] == 0
    assert page.context["metrics"]["unclear"] == 1
    assert page.context["asset_rows"][0]["status"] == "unclear"
    assert "Belegung nicht sichtbar" in page.content.decode()

    # Reservation-only view sees anonymized future reservation occupancy.
    reserved_asset = make_asset(manager, client, asset.equipment_type, "ANON-RESERVED")
    reservation = make_reservation(member_user, member_client, reserved_asset, start_in_days=3, days=2)
    services.confirm_reservation(request, reservation.pk, expected=0)
    reservation_only, reservation_client = account(
        "dash-anon-reservation", RESERVATION, scope=("equipment", str(reserved_asset.pk)),
    )
    reserved_page = reservation_client.get(reverse("equipment_admin:index"))
    assert reserved_page.status_code == HTTPStatus.OK
    assert reserved_page.context["metrics"]["reserved"] == 1
    assert reserved_page.context["metrics"]["available"] == 0
    assert reserved_page.context["metrics"]["unclear"] == 0
    assert member.display_name not in reserved_page.content.decode()
    del loan, inventory_only, inventory_client, reservation_only, reservation_client, member_client


def test_dashboard_search_does_not_leak_inventory_description_to_loan_scope(local_cms):
    request, manager, client, asset, member_user, member, _ = scenario(
        local_cms, "dash-search-scope", verify=True,
    )
    asset.description = "Interne geheime Beschreibung"
    asset.save(update_fields=["description"])
    loan_only, loan_client = account(
        "dash-search-loan", ISSUE, RETURN, scope=("equipment", str(asset.pk)),
    )
    hidden = loan_client.get(reverse("equipment_admin:index"), {"q": "geheime"})
    assert hidden.status_code == HTTPStatus.OK
    assert hidden.context["asset_rows"] == []
    assert b"Interne geheime Beschreibung" not in hidden.content
    visible = loan_client.get(reverse("equipment_admin:index"), {"q": asset.inventory_number})
    assert [row["asset"].pk for row in visible.context["asset_rows"]] == [asset.pk]
    manager_page = client.get(reverse("equipment_admin:index"), {"q": "geheime"})
    assert [row["asset"].pk for row in manager_page.context["asset_rows"]] == [asset.pk]
    assert b"Interne geheime Beschreibung" in manager_page.content
    del loan_only, loan_client, member_user, member


def test_reservation_detail_active_loan_requires_borrower_member_scope(local_cms):
    request, manager, client, asset, member_a_user, member_a, member_a_client = scenario(
        local_cms, "res-active-loan", verify=True,
    )
    member_b_user, member_b, _ = make_member("res-active-loan-b")
    now = timezone.now()
    loan_b = issue(request, asset, member_b, due=now + timedelta(days=1))
    reservation = make_reservation(member_a_user, member_a_client, asset, start_in_days=2, days=2)
    services.confirm_reservation(request, reservation.pk, expected=0)
    scoped, scoped_client = account(
        "res-active-scope", RESERVATION, ISSUE, RETURN, scope=("equipment", str(asset.pk)),
    )
    DirectPermissionGrant.objects.create(
        user=scoped, permission=MEMBERS_READ, scope_resource="members", scope_id=str(member_a.pk),
    )
    detail = reverse("equipment_admin:reservation_detail", args=[reservation.pk])
    page = scoped_client.get(detail)
    assert page.status_code == HTTPStatus.OK
    content = page.content.decode()
    assert "Gerät ist aktuell ausgegeben" in content
    assert page.context["can_view_active_loan"] is False
    assert timezone.localtime(loan_b.due_at).strftime("%d.%m.%Y %H:%M") not in content
    assert member_b.display_name not in content

    DirectPermissionGrant.objects.create(
        user=scoped, permission=MEMBERS_READ, scope_resource="members", scope_id=str(member_b.pk),
    )
    allowed = scoped_client.get(detail)
    assert allowed.status_code == HTTPStatus.OK
    assert allowed.context["can_view_active_loan"] is True
    assert timezone.localtime(loan_b.due_at).strftime("%d.%m.%Y %H:%M") in allowed.content.decode()
    assert member_b.display_name not in allowed.content.decode()
    del member_a_user, member_a_client, member_b_user, member_b, loan_b


def test_due_soon_task_expires_at_due_and_overdue_replaces_it(local_cms):
    request, manager, client, asset, member_user, member, _ = scenario(
        local_cms, "due-soon-expiry", verify=True,
    )
    base = timezone.now()
    due = base + timedelta(hours=1)
    loan = issue(request, asset, member, due=due)
    with patch("notifications.mail.transport_ready", return_value=False):
        assert reminders.schedule_due() == 1
    due_soon = EquipmentNotice.objects.get(loan=loan, kind="loan_due_soon")
    assert due_soon.mail_event is None and due_soon.state == "pending"
    assert notifications.manual_notices().filter(pk=due_soon.pk).exists()

    clock = base + timedelta(hours=1, minutes=1)
    with (
        patch("django.utils.timezone.now", side_effect=lambda: clock),
        patch("notifications.mail.transport_ready", return_value=False),
    ):
        assert not notifications.current_loan_notices().filter(pk=due_soon.pk).exists()
        assert reminders.schedule_due() == 1
        due_soon.refresh_from_db()
        overdue = EquipmentNotice.objects.get(loan=loan, kind="loan_overdue")
        assert due_soon.state == "superseded"
        assert overdue.state == "pending" and overdue.mail_event is None
        assert notifications.manual_notices().filter(pk=overdue.pk).exists()
        assert not notifications.manual_notices().filter(pk=due_soon.pk).exists()
        assert selectors.equipment_pending_counts(request)["loan_notices"] == 1
        with pytest.raises(ValidationError, match="nicht mehr offen"):
            services.record_manual_notice(
                request, due_soon.pk, note="Alt", decision=None, expected=loan.revision,
            )
        services.record_manual_notice(
            request, overdue.pk, note="Telefonisch erinnert", decision=None,
            expected=loan.revision,
        )
    del member_user, member


def test_dashboard_inventory_export_effective_max_days_override_and_no_limit(local_cms):
    manager, client = account("dash-export-effective", INVENTORY, MEMBERS_READ)
    type_limited = make_type(manager, client, "Begrenzt", max_loan_days=21)
    inherited = make_asset(manager, client, type_limited, "EFF-INHERIT")
    override = services.create_asset(
        request_for(manager, client), equipment_type_id=type_limited.pk,
        inventory_number="EFF-OVERRIDE", description="", condition="", accessories="",
        storage_location="", max_loan_days=5,
    )
    unlimited_type = make_type(manager, client, "Unbegrenzt")
    make_asset(manager, client, unlimited_type, "EFF-NONE")
    response = client.post(reverse("equipment_admin:inventory_export"))
    assert response.status_code == HTTPStatus.OK
    rows = {row["Inventarnummer"]: row for row in csv_rows(response)}
    assert rows["EFF-INHERIT"]["Höchstleihdauer (Tage)"] == "21"
    assert rows["EFF-OVERRIDE"]["Höchstleihdauer (Tage)"] == "5"
    assert rows["EFF-NONE"]["Höchstleihdauer (Tage)"] == "Keine Begrenzung"
    assert inherited.pk and override.pk


def test_dashboard_crossed_equipment_scopes_are_not_available(local_cms):
    request, manager, client, asset_a, member_user, member, _ = scenario(
        local_cms, "crossed-scopes", verify=True,
    )
    type_ = asset_a.equipment_type
    asset_b = make_asset(manager, client, type_, "CROSSED-B")
    crossed, crossed_client = account(
        "crossed-manager", ISSUE, RETURN, scope=("equipment", str(asset_a.pk)),
    )
    DirectPermissionGrant.objects.create(
        user=crossed, permission=RESERVATION, scope_resource="equipment",
        scope_id=str(asset_b.pk),
    )
    DirectPermissionGrant.objects.create(
        user=crossed, permission=INVENTORY, scope_resource="equipment",
        scope_id=str(type_.pk),
    )
    page = crossed_client.get(reverse("equipment_admin:index"))
    assert page.status_code == HTTPStatus.OK
    assert page.context["metrics"]["available"] == 0
    assert page.context["metrics"]["unclear"] == len({asset_a.pk, asset_b.pk})
    assert {row["asset"].pk: row["status"] for row in page.context["asset_rows"]} == {
        asset_a.pk: "unclear", asset_b.pk: "unclear",
    }
    assert crossed_client.get(
        reverse("equipment_admin:index"), {"status": "available"},
    ).context["asset_rows"] == []
    export_path = reverse("equipment_admin:inventory_export")
    available = crossed_client.post(export_path, {"status": "available"})
    assert available.status_code == HTTPStatus.OK
    assert csv_rows(available) == []
    unclear = crossed_client.post(export_path, {"status": "unclear"})
    rows = {row["Inventarnummer"]: row for row in csv_rows(unclear)}
    assert set(rows) == {asset_a.inventory_number, asset_b.inventory_number}
    assert {row["Belegungsstatus"] for row in rows.values()} == {"Belegung nicht sichtbar"}
    del request, manager, client, crossed, crossed_client, member_user, member


def test_inventory_csv_status_filters_separate_inventory_and_occupancy_status(local_cms):
    data = _dashboard_fixture(local_cms, "csv-status")
    client = data["client"]
    path = reverse("equipment_admin:inventory_export")
    expected = {
        "available": ("Verfügbar", "Frei", data["asset"]),
        "reserved": ("Verfügbar", "Reserviert", data["reserved"]),
        "loaned": ("Verfügbar", "Verliehen", data["loaned"]),
        "overdue": ("Verfügbar", "Überfällig", data["overdue_asset"]),
        "maintenance": ("Wartung", "Frei", data["maintenance"]),
        "retired": ("Ausgemustert", "Frei", data["retired"]),
    }
    for status, (inventory_label, occupancy_label, asset) in expected.items():
        response = client.post(path, {"status": status})
        assert response.status_code == HTTPStatus.OK, status
        rows = csv_rows(response)
        assert [row["Inventarnummer"] for row in rows] == [asset.inventory_number], status
        assert rows[0]["Bestandsstatus"] == inventory_label
        assert rows[0]["Belegungsstatus"] == occupancy_label
    assert client.post(path, {"status": "unbekannt"}).status_code == HTTPStatus.BAD_REQUEST
    del data


# --- Audit scope regressions -------------------------------------------------


def test_audit_and_linked_loan_details_do_not_leak_between_scopes(local_cms):
    request, manager, client, asset, member_user, member, member_client = scenario(
        local_cms, "dash-audit-scope", verify=True,
    )
    reservation = make_reservation(member_user, member_client, asset, start_in_days=2, days=2)
    services.confirm_reservation(request, reservation.pk, expected=0)
    loan = issue(
        request, asset, member, due=reservation.ends_at - timedelta(hours=1),
        reservation_id=reservation.pk,
    )
    services.return_loan(request, loan.pk, expected=loan.revision, condition="ok")
    # Reservation manager with member scope but without loan scope sees no loan
    # dates/status/link or loan audit.
    reservation_only, reservation_client = account(
        "dash-audit-res", RESERVATION, scope=("equipment", str(asset.pk)),
    )
    DirectPermissionGrant.objects.create(
        user=reservation_only, permission=MEMBERS_READ, scope_resource="members",
        scope_id=str(member.pk),
    )
    detail = reverse("equipment_admin:reservation_detail", args=[reservation.pk])
    page = reservation_client.get(detail)
    assert page.status_code == HTTPStatus.OK
    content = page.content.decode()
    assert "übernommen" in content
    assert "nur mit Leihberechtigung" in content
    assert reverse("equipment_admin:loan_detail", args=[loan.pk]) not in content
    assert timezone.localtime(loan.due_at).strftime("%d.%m.%Y %H:%M") not in content
    with pytest.raises(PermissionDenied):
        selectors.audit_queryset(request_for(reservation_only, reservation_client), loan=loan)
    # Loan manager without reservation scope cannot open reservation detail/audit.
    loan_only_user, loan_client = account(
        "dash-audit-loan", ISSUE, RETURN, scope=("equipment", str(asset.pk)),
    )
    DirectPermissionGrant.objects.create(
        user=loan_only_user, permission=MEMBERS_READ, scope_resource="members",
        scope_id=str(member.pk),
    )
    loan_only = loan_only_user
    assert loan_client.get(detail).status_code == HTTPStatus.FORBIDDEN
    with pytest.raises(PermissionDenied):
        selectors.audit_queryset(request_for(loan_only, loan_client), reservation=reservation)
    loan_page = loan_client.get(reverse("equipment_admin:loan_detail", args=[loan.pk]))
    assert loan_page.status_code == HTTPStatus.OK
    loan_content = loan_page.content.decode()
    assert "nur mit Reservierungsberechtigung sichtbar" in loan_content
    assert timezone.localtime(reservation.starts_at).strftime("%d.%m.%Y %H:%M") not in loan_content
    # Inventory-only audit view excludes reservation/loan audit rows and foreign scopes.
    inventory_only, inventory_client = account(
        "dash-audit-inventory", INVENTORY, scope=("equipment", str(asset.pk)),
    )
    asset_audit = list(selectors.audit_queryset(request_for(inventory_only, inventory_client), asset=asset))
    assert not any(row.loan_id or row.reservation_id for row in asset_audit)
    assert any(row.action == "asset_created" for row in asset_audit)
    foreign_asset = make_asset(manager, client, asset.equipment_type, "AUDIT-FOREIGN")
    with pytest.raises(PermissionDenied):
        selectors.audit_queryset(request_for(inventory_only, inventory_client), asset=foreign_asset)
    assert inventory_client.get(reverse("equipment_admin:asset_detail", args=[foreign_asset.pk])).status_code in (
        HTTPStatus.FORBIDDEN, HTTPStatus.NOT_FOUND,
    )
    assert inventory_client.get(reverse("equipment_admin:loan_detail", args=[loan.pk])).status_code == HTTPStatus.FORBIDDEN
    del reservation_only, reservation_client, loan_only, loan_client, inventory_only, inventory_client, member_user, member, member_client
