"""PostgreSQL integration tests for the configurable annual cycle (#124)."""
from datetime import date, timedelta
from http import HTTPStatus
from uuid import uuid4

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import Role, RoleAssignment, RolePermission
from accounts.permissions import PermissionCode
from annualcycle import forms as annual_forms
from annualcycle import projections as annual_projections
from annualcycle import services as annual_services
from annualcycle.models import (
    PROCESS_CHOICES,
    AnnualCycleAudit,
    AnnualCycleReminder,
    AnnualCycleStep,
    AnnualCycleVersion,
    Process,
)
from fees.models import AssociationEvidence, FeeSchedule
from members.models import ColonyReportingYear
from notifications.models import OutboxMessage
from website import portal

from .helpers import account

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]

READ = PermissionCode.PAYMENTS_READ
MANAGE = PermissionCode.PAYMENTS_MANAGE
EXPECTED_TASK_COUNT = 3
QUERY_BUDGET = 120
MAX_PLAN_YEAR = 9998


def step_payload(version, **overrides):
    data = {"reason": "Fristen und Verantwortliche angepasst"}
    for process, _label in PROCESS_CHOICES:
        step = version.steps.get(process=process)
        data[f"{process}_title"] = step.title
        data[f"{process}_opens_on"] = step.opens_on.isoformat() if step.opens_on else ""
        data[f"{process}_due_on"] = overrides.get(
            f"{process}_due_on", step.due_on.isoformat(),
        )
        data[f"{process}_reminder_on"] = overrides.get(
            f"{process}_reminder_on",
            step.reminder_on.isoformat() if step.reminder_on else "",
        )
        data[f"{process}_responsible_role"] = overrides.get(
            f"{process}_responsible_role",
            str(step.responsible_role_id) if step.responsible_role_id else "",
        )
        data[f"{process}_responsible_code"] = overrides.get(
            f"{process}_responsible_code", step.responsible_code,
        )
        data[f"{process}_notes"] = step.notes
    return data


def create_version(client, year, *, reason="Jahresvorlage", submission_id=None):
    return client.post(reverse("annualcycle:create"), {
        "year": year, "reason": reason, "submission_id": str(submission_id or uuid4()),
    })


def _domain_counts():
    return {
        "schedules": FeeSchedule.objects.count(),
        "campaigns": ColonyReportingYear.objects.count(),
        "outbox": OutboxMessage.objects.count(),
        "evidence": AssociationEvidence.objects.count(),
    }


def test_cycle_permissions_create_copy_and_edit(local_cms):
    today = timezone.localdate()
    year = today.year
    _, manager = account("cycle-manager", MANAGE)
    _, reader = account("cycle-reader", READ)
    _, no_mfa = account("cycle-no-mfa", MANAGE, verified=False)
    _, scoped = account("cycle-scoped", MANAGE, scope=("payments", "1"))
    _, outsider = account("cycle-outsider", PermissionCode.MEMBERS_READ)
    index_url = reverse("annualcycle:index")
    assert reader.get(index_url).status_code == HTTPStatus.OK
    assert Client().get(index_url).status_code == HTTPStatus.FORBIDDEN
    assert reader.get(reverse("annualcycle:create")).status_code == HTTPStatus.FORBIDDEN
    assert reader.post(reverse("annualcycle:create"), {"year": year}).status_code == HTTPStatus.FORBIDDEN
    for denied in (no_mfa, scoped, outsider):
        assert denied.get(index_url).status_code in {HTTPStatus.FORBIDDEN, HTTPStatus.FOUND}
        assert denied.get(reverse("annualcycle:create")).status_code == HTTPStatus.FORBIDDEN
    submission = uuid4()
    response = create_version(manager, year, submission_id=submission)
    assert response.status_code == HTTPStatus.FOUND
    version = AnnualCycleVersion.objects.get(year=year, version=1)
    assert version.state == AnnualCycleVersion.State.DRAFT
    assert version.submission_id == submission
    assert version.steps.count() == len(PROCESS_CHOICES)
    assert all(step.reminder_on is not None for step in version.steps.all())
    assert AnnualCycleAudit.objects.filter(version=version, action="create").exists()
    assert create_version(manager, year, submission_id=submission).status_code == HTTPStatus.FOUND
    assert AnnualCycleVersion.objects.filter(year=year).count() == 1
    assert create_version(manager, year, reason="Andere Angabe", submission_id=submission).status_code == HTTPStatus.BAD_REQUEST
    copied = create_version(manager, year + 1, reason="Jahreswechsel")
    assert copied.status_code == HTTPStatus.FOUND
    next_version = AnnualCycleVersion.objects.get(year=year + 1, version=1)
    assert next_version.based_on_id == version.pk
    old_step = version.steps.get(process=Process.CASH_CLOSE_AUDIT)
    new_step = next_version.steps.get(process=Process.CASH_CLOSE_AUDIT)
    assert new_step.due_on == old_step.due_on.replace(year=old_step.due_on.year + 1)
    bad = step_payload(version, cash_close_audit_reminder_on=(today + timedelta(days=400)).isoformat())
    bad["cash_close_audit_due_on"] = today.isoformat()
    assert manager.post(reverse("annualcycle:edit", args=[version.pk]), bad).status_code == HTTPStatus.BAD_REQUEST
    edited = step_payload(version)
    edited["cash_close_audit_due_on"] = (today + timedelta(days=5)).isoformat()
    edited["cash_close_audit_reminder_on"] = (today + timedelta(days=2)).isoformat()
    assert manager.post(reverse("annualcycle:edit", args=[version.pk]), edited).status_code == HTTPStatus.FOUND
    version.refresh_from_db()
    step = version.steps.get(process=Process.CASH_CLOSE_AUDIT)
    assert step.due_on == today + timedelta(days=5)
    assert AnnualCycleAudit.objects.filter(version=version, action="update").count() == 1


def _assert_step_immutable(version, step, today):
    with pytest.raises(ValueError):
        step.title = "Unzulässig"
        step.save()
    with pytest.raises(ValueError):
        step.delete()
    with pytest.raises(ValueError):
        AnnualCycleStep.objects.filter(pk=step.pk).update(title="Unzulässig")
    with pytest.raises(ValueError):
        AnnualCycleStep.objects.bulk_update([step], ["title"])
    with pytest.raises(ValueError):
        AnnualCycleStep.objects.bulk_create(
            [AnnualCycleStep(version=version, process=Process.COLONY_REPORT, title="x", due_on=today)],
            update_conflicts=True, unique_fields=["version", "process"], update_fields=["title"],
        )


def _assert_reminder_immutable(reminder):
    next_day = reminder.remind_on + timedelta(days=1)
    with pytest.raises(ValueError):
        AnnualCycleReminder.objects.filter(pk=reminder.pk).update(remind_on=next_day)
    with pytest.raises(ValueError):
        reminder.remind_on = next_day
        reminder.save()
    with pytest.raises(ValueError):
        reminder.delete()
    with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(
            "UPDATE annualcycle_annualcyclereminder SET remind_on = %s WHERE id = %s",
            [next_day, reminder.pk],
        )
    reminder.refresh_from_db()
    assert reminder.remind_on != next_day


def _assert_version_immutable(version, manager_user, year):
    with pytest.raises(ValueError):
        version.reason = "Unzulässig"
        version.save()
    with pytest.raises(ValueError):
        AnnualCycleVersion.objects.filter(pk=version.pk).update(reason="Unzulässig")
    with pytest.raises(ValueError):
        AnnualCycleVersion.objects.bulk_update([version], ["reason"])
    with pytest.raises(ValueError):
        version.delete()
    with pytest.raises(ValueError):
        AnnualCycleVersion.objects.bulk_create([
            AnnualCycleVersion(year=year, version=97, created_by=manager_user),
        ], update_conflicts=True, unique_fields=["year", "version"], update_fields=["reason"])


def _assert_audit_immutable(audit):
    with pytest.raises(ValueError):
        audit.delete()
    with pytest.raises(ValueError):
        AnnualCycleAudit.objects.filter(pk=audit.pk).update(action="x")


def _assert_mismatched_reminder_rejected(second, version, today):
    second_step = second.steps.order_by("process").first()
    with pytest.raises(ValueError):
        AnnualCycleReminder.objects.create(
            step=second_step, version=version, remind_on=today,
        )
    with pytest.raises(ValueError):
        AnnualCycleReminder.objects.bulk_create([
            AnnualCycleReminder(step=second_step, version=version, remind_on=today),
        ])
    wrong_day = (second_step.reminder_on or today) + timedelta(days=1)
    with pytest.raises(ValidationError):
        AnnualCycleReminder.objects.create(
            step=second_step, version=second, remind_on=wrong_day,
        )
    with pytest.raises(IntegrityError), transaction.atomic():
        AnnualCycleReminder.objects.bulk_create([
            AnnualCycleReminder(step=second_step, version=second, remind_on=wrong_day),
        ])


def _activate_version_with_reason(manager, activate_url, version, manager_user):
    assert manager.post(activate_url, {}).status_code == HTTPStatus.BAD_REQUEST
    assert manager.post(activate_url, {"reason": "   "}).status_code == HTTPStatus.BAD_REQUEST
    version.refresh_from_db()
    assert version.state == AnnualCycleVersion.State.DRAFT
    assert not AnnualCycleAudit.objects.filter(version=version, action="activate").exists()
    activation_reason = "Vorstandsbeschluss zur Jahresplanung"
    assert manager.post(activate_url, {"reason": activation_reason}).status_code == HTTPStatus.FOUND
    version.refresh_from_db()
    assert version.state == AnnualCycleVersion.State.ACTIVE
    assert version.activated_by_id == manager_user.pk
    activation_audit = AnnualCycleAudit.objects.get(version=version, action="activate")
    assert activation_audit.reason == activation_reason
    reminder_count = AnnualCycleReminder.objects.filter(version=version).count()
    assert reminder_count == version.steps.filter(reminder_on__isnull=False).count() == len(PROCESS_CHOICES)
    audit_count = AnnualCycleAudit.objects.filter(version=version).count()
    assert manager.post(activate_url, {"reason": activation_reason}).status_code == HTTPStatus.FOUND
    assert AnnualCycleReminder.objects.filter(version=version).count() == reminder_count
    assert AnnualCycleAudit.objects.filter(version=version).count() == audit_count
    assert manager.post(activate_url, {}).status_code == HTTPStatus.BAD_REQUEST
    assert AnnualCycleAudit.objects.filter(version=version).count() == audit_count


def test_cycle_activation_immutability_and_superseding(local_cms):
    today = timezone.localdate()
    year = today.year
    manager_user, manager = account("cycle-activate-manager", MANAGE)
    _, reader = account("cycle-activate-reader", READ)
    before_counts = _domain_counts()
    assert create_version(manager, year, reason="Aktivierungstest").status_code == HTTPStatus.FOUND
    version = AnnualCycleVersion.objects.get(year=year, version=1)
    step = version.steps.get(process=Process.CASH_CLOSE_AUDIT)
    activate_url = reverse("annualcycle:activate", args=[version.pk])
    assert reader.post(activate_url).status_code == HTTPStatus.FORBIDDEN
    assert manager.get(activate_url).status_code == HTTPStatus.METHOD_NOT_ALLOWED
    _activate_version_with_reason(manager, activate_url, version, manager_user)
    assert manager.get(reverse("annualcycle:edit", args=[version.pk])).status_code == HTTPStatus.BAD_REQUEST
    assert manager.post(
        reverse("annualcycle:edit", args=[version.pk]), step_payload(version),
    ).status_code == HTTPStatus.BAD_REQUEST
    audit = AnnualCycleAudit.objects.filter(version=version).first()
    _assert_step_immutable(version, step, today)
    active_reminder = AnnualCycleReminder.objects.get(step_id=step.pk)
    _assert_reminder_immutable(active_reminder)
    _assert_version_immutable(version, manager_user, year)
    _assert_audit_immutable(audit)
    assert create_version(manager, year, reason="Neue Version").status_code == HTTPStatus.FOUND
    second = AnnualCycleVersion.objects.get(year=year, version=2)
    _assert_mismatched_reminder_rejected(second, version, today)
    supersede_reason = "Neue Fristen beschlossen"
    assert manager.post(
        reverse("annualcycle:activate", args=[second.pk]), {"reason": supersede_reason},
    ).status_code == HTTPStatus.FOUND
    version.refresh_from_db()
    assert version.state == AnnualCycleVersion.State.SUPERSEDED
    assert AnnualCycleVersion.objects.filter(year=year, state="active").count() == 1
    assert AnnualCycleVersion.objects.get(year=year, state="active").pk == second.pk
    supersede_audit = AnnualCycleAudit.objects.get(version=version, action="supersede")
    assert supersede_audit.actor_id == manager_user.pk
    assert supersede_audit.reason == supersede_reason
    assert supersede_audit.details["before"] == {"state": "active"}
    assert supersede_audit.details["after"]["superseded_by_version"] == second.pk
    with pytest.raises(ValueError):
        version.save()
    with pytest.raises(ValueError):
        version.delete()
    superseded_reminder = AnnualCycleReminder.objects.get(step_id=step.pk)
    _assert_reminder_immutable(superseded_reminder)
    assert _domain_counts() == before_counts


def test_cycle_reminder_insert_blocked_for_active_and_superseded_versions(local_cms):
    today = timezone.localdate()
    year = today.year
    _, manager = account("cycle-no-reminder-manager", MANAGE)
    assert create_version(manager, year).status_code == HTTPStatus.FOUND
    version = AnnualCycleVersion.objects.get(year=year, version=1)
    step = version.steps.get(process=Process.ANNUAL_REPORT_MEETING)
    step.reminder_on = None
    step.save()
    assert manager.post(
        reverse("annualcycle:activate", args=[version.pk]), {"reason": "Ohne Erinnerung"},
    ).status_code == HTTPStatus.FOUND
    version.refresh_from_db()
    step.refresh_from_db()
    assert version.state == AnnualCycleVersion.State.ACTIVE
    assert step.reminder_on is None
    assert not AnnualCycleReminder.objects.filter(step=step).exists()
    before = {
        row["process"]: row for row in annual_projections.step_rows(version)
    }[Process.ANNUAL_REPORT_MEETING]
    candidate_day = today + timedelta(days=1)

    def assert_insert_blocked(target_version):
        with pytest.raises(ValueError):
            AnnualCycleReminder.objects.create(
                step=step, version=target_version, remind_on=candidate_day,
            )
        with pytest.raises(ValueError):
            AnnualCycleReminder.objects.bulk_create([
                AnnualCycleReminder(
                    step=step, version=target_version, remind_on=candidate_day,
                ),
            ])
        with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO annualcycle_annualcyclereminder "
                "(step_id, version_id, remind_on, created_at) VALUES (%s, %s, %s, %s)",
                [step.pk, target_version.pk, candidate_day, timezone.now()],
            )
        assert not AnnualCycleReminder.objects.filter(step=step).exists()

    assert_insert_blocked(version)
    after = {
        row["process"]: row for row in annual_projections.step_rows(version)
    }[Process.ANNUAL_REPORT_MEETING]
    assert after["reminder_on"] == before["reminder_on"] is None
    assert manager.post(
        reverse("annualcycle:create"),
        {"year": year, "reason": "Ablösung", "submission_id": str(uuid4())},
    ).status_code == HTTPStatus.FOUND
    successor = AnnualCycleVersion.objects.get(year=year, version=2)
    successor.steps.update(reminder_on=None)
    assert manager.post(
        reverse("annualcycle:activate", args=[successor.pk]), {"reason": "Ablösung"},
    ).status_code == HTTPStatus.FOUND
    version.refresh_from_db()
    step.refresh_from_db()
    assert version.state == AnnualCycleVersion.State.SUPERSEDED
    assert_insert_blocked(version)

    assert create_version(manager, year + 1).status_code == HTTPStatus.FOUND
    draft = AnnualCycleVersion.objects.get(year=year + 1, version=1)
    draft_step = draft.steps.get(process=Process.ANNUAL_REPORT_MEETING)
    draft_step.reminder_on = draft_step.due_on
    draft_step.save()
    reminder = AnnualCycleReminder.objects.create(
        step=draft_step, version=draft, remind_on=draft_step.reminder_on,
    )
    assert reminder.remind_on == draft_step.due_on


def test_cycle_tasks_are_scoped_idempotent_and_do_not_double_count_existing_tasks(local_cms):
    today = timezone.localdate()
    year = today.year
    manager, manager_client = account("cycle-task-manager", MANAGE)
    role = Role.objects.create(name="Kassenwart Jahresablauf")
    RolePermission.objects.create(role=role, permission=READ)
    responsible, responsible_client = account("cycle-responsible")
    RoleAssignment.objects.create(user=responsible, role=role)
    version = AnnualCycleVersion.objects.create(
        year=year, version=1, state=AnnualCycleVersion.State.DRAFT,
        created_by=manager, submission_id=uuid4(),
    )
    for process, label in PROCESS_CHOICES:
        AnnualCycleStep.objects.create(
            version=version, process=process, title=label, opens_on=today - timedelta(days=1),
            due_on=today, reminder_on=today, responsible_role=role,
        )
    assert manager_client.post(
        reverse("annualcycle:activate", args=[version.pk]), {"reason": "Jahresplan aktiviert"},
    ).status_code == HTTPStatus.FOUND
    assert AnnualCycleReminder.objects.filter(version=version).count() == len(PROCESS_CHOICES)

    # Responsible finance reader sees the plan and only three non-duplicated tasks.
    page = responsible_client.get(reverse("annualcycle:index"))
    assert page.status_code == HTTPStatus.OK
    assert page.context["can_manage"] is False
    home = responsible_client.get(reverse("accounts:home"))
    tasks = {source.title: (key, source, count)
             for key, source, count in portal.pending_tasks(home.wsgi_request)}
    assert "Jahresablauf-Fristen" in tasks
    key, _source, count = tasks["Jahresablauf-Fristen"]
    assert key == "annual-cycle" and count == EXPECTED_TASK_COUNT
    # Colony report and fee tariff/assessment are excluded from the new adapter to avoid double counting.
    assert {
        step.process for step in version.steps.all()
        if step.process in {Process.COLONY_REPORT, Process.FEE_TARIFF_ASSESSMENT}
    } == {Process.COLONY_REPORT, Process.FEE_TARIFF_ASSESSMENT}
    # Finance readers who are not responsible and outsiders see no annual-cycle task.
    _, other_finance = account("cycle-task-other-finance", READ)
    other_home = other_finance.get(reverse("accounts:home"))
    assert "Jahresablauf-Fristen" not in {
        source.title for _key, source, _count in portal.pending_tasks(other_home.wsgi_request)
    }
    _, outsider = account("cycle-task-outsider", PermissionCode.MEMBERS_READ)
    outsider_home = outsider.get(reverse("accounts:home"))
    assert "Jahresablauf-Fristen" not in {
        source.title for _key, source, _count in portal.pending_tasks(outsider_home.wsgi_request)
    }
    assert outsider.get(reverse("annualcycle:index")).status_code == HTTPStatus.FORBIDDEN
    # Arbitrary report/remittance evidence is only an indicator; it neither hides the
    # due association task nor turns a cash close into annual-meeting completion.
    ColonyReportingYear.objects.create(
        year=year, reference_date=date(year, 1, 1), opens_on=date(year - 1, 12, 1),
        closes_on=date(year, 1, 15), recorded_by=manager,
    )
    AssociationEvidence.objects.create(
        campaign_id=year, kind="report", recipient="IVR", reference="Meldung 1",
        occurred_on=today, actor=manager, snapshot={"synthetic": True},
    )
    AssociationEvidence.objects.create(
        campaign_id=year, kind="remittance", recipient="IVR", reference="Abl 1",
        occurred_on=today, amount_cents=100, actor=manager, snapshot={"synthetic": True},
    )
    home = responsible_client.get(reverse("accounts:home"))
    counts = {source.title: count for _key, source, count in portal.pending_tasks(home.wsgi_request)}
    assert counts["Jahresablauf-Fristen"] == EXPECTED_TASK_COUNT
    # Active version remains active; no new reminders are created by task evaluation.
    assert AnnualCycleReminder.objects.filter(version=version).count() == len(PROCESS_CHOICES)
    assert AnnualCycleVersion.objects.get(pk=version.pk).state == AnnualCycleVersion.State.ACTIVE


def test_cycle_page_queries_are_bounded_with_growing_versions(local_cms):
    today = timezone.localdate()
    year = today.year
    manager, client = account("cycle-query-manager", MANAGE)
    version = AnnualCycleVersion.objects.create(
        year=year, version=1, state=AnnualCycleVersion.State.DRAFT,
        created_by=manager, submission_id=uuid4(),
    )
    for process, label in PROCESS_CHOICES:
        AnnualCycleStep.objects.create(
            version=version, process=process, title=label, due_on=today,
            reminder_on=today, responsible_code=MANAGE,
        )
    assert client.post(
        reverse("annualcycle:activate", args=[version.pk]), {"reason": "Jahresplan aktiviert"},
    ).status_code == HTTPStatus.FOUND
    url = reverse("annualcycle:index") + f"?jahr={year}"

    def count_queries():
        with CaptureQueriesContext(connection) as captured:
            response = client.get(url)
        assert response.status_code == HTTPStatus.OK
        return len(captured)

    baseline = count_queries()
    assert baseline <= QUERY_BUDGET
    for number in range(2, 22):
        AnnualCycleVersion.objects.create(
            year=year, version=number, state=AnnualCycleVersion.State.SUPERSEDED,
            created_by=manager, activated_by=manager, activated_at=timezone.now(),
            submission_id=uuid4(),
        )
    grown = count_queries()
    assert grown <= baseline + 1
    assert grown <= QUERY_BUDGET
    assert client.get(url, {"jahr": "kein-jahr"}).status_code == HTTPStatus.BAD_REQUEST
    # Page is GET-only and write endpoints reject CSRF-less/unauthorized use.
    assert client.post(url).status_code == HTTPStatus.METHOD_NOT_ALLOWED
    strict = Client(enforce_csrf_checks=True)
    strict.cookies = client.cookies
    assert strict.post(reverse("annualcycle:activate", args=[version.pk])).status_code == HTTPStatus.FORBIDDEN


def test_cycle_draft_version_is_selectable_editable_and_activatable(local_cms):
    today = timezone.localdate()
    year = today.year
    _, manager = account("cycle-successor-manager", MANAGE)
    assert create_version(manager, year).status_code == HTTPStatus.FOUND
    first = AnnualCycleVersion.objects.get(year=year, version=1)
    assert manager.post(
        reverse("annualcycle:activate", args=[first.pk]), {"reason": "Erste Fassung"},
    ).status_code == HTTPStatus.FOUND
    created = create_version(manager, year, reason="Nachfolgeentwurf")
    assert created.status_code == HTTPStatus.FOUND
    second = AnnualCycleVersion.objects.get(year=year, version=2)
    assert created.url == reverse("annualcycle:index") + f"?jahr={year}&version={second.pk}"
    page = manager.get(created.url)
    assert page.status_code == HTTPStatus.OK
    assert page.context["version"].pk == second.pk
    html = page.content.decode()
    assert f"Jahresablauf {year}" in html
    assert reverse("annualcycle:edit", args=[second.pk]) in html
    assert reverse("annualcycle:activate", args=[second.pk]) in html
    index = manager.get(reverse("annualcycle:index"), {"jahr": year})
    assert index.context["version"].pk == first.pk
    index_html = index.content.decode()
    assert f"?jahr={year}&amp;version={second.pk}" in index_html
    assert reverse("annualcycle:edit", args=[second.pk]) in index_html
    selected = manager.get(reverse("annualcycle:index"), {"jahr": year, "version": second.pk})
    assert selected.context["version"].pk == second.pk
    assert manager.post(
        reverse("annualcycle:edit", args=[second.pk]), step_payload(second),
    ).status_code == HTTPStatus.FOUND
    assert manager.post(
        reverse("annualcycle:activate", args=[second.pk]), {"reason": "Nachfolge aktiviert"},
    ).status_code == HTTPStatus.FOUND
    assert AnnualCycleVersion.objects.get(pk=second.pk).state == AnnualCycleVersion.State.ACTIVE
    assert AnnualCycleVersion.objects.get(pk=first.pk).state == AnnualCycleVersion.State.SUPERSEDED


def test_cycle_stale_step_relation_cannot_change_activated_plan(local_cms):
    today = timezone.localdate()
    year = today.year
    _, manager = account("cycle-stale-manager", MANAGE)
    assert create_version(manager, year).status_code == HTTPStatus.FOUND
    version = AnnualCycleVersion.objects.get(year=year, version=1)
    stale_step = AnnualCycleStep.objects.select_related("version").get(
        version=version, process=Process.CASH_CLOSE_AUDIT,
    )
    assert stale_step.version.state == AnnualCycleVersion.State.DRAFT
    assert manager.post(
        reverse("annualcycle:activate", args=[version.pk]), {"reason": "Aktivierung"},
    ).status_code == HTTPStatus.FOUND
    stale_step.title = "Nach Aktivierung geändert"
    with pytest.raises(ValueError):
        stale_step.save()
    assert AnnualCycleStep.objects.get(pk=stale_step.pk).title != "Nach Aktivierung geändert"
    reminder = AnnualCycleReminder.objects.get(step_id=stale_step.pk)
    assert reminder.remind_on == stale_step.reminder_on
    _assert_reminder_immutable(reminder)
    version.refresh_from_db()
    rows = {row["process"]: row for row in annual_projections.step_rows(version)}
    assert rows[stale_step.process]["reminder_on"] == stale_step.reminder_on
    with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(
            "UPDATE annualcycle_annualcyclestep SET title = %s WHERE id = %s",
            ("Unzulässig", stale_step.pk),
        )
    with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(
            "DELETE FROM annualcycle_annualcyclestep WHERE id = %s",
            [stale_step.pk],
        )
    assert AnnualCycleStep.objects.filter(pk=stale_step.pk).exists()


def test_cycle_non_finance_responsible_gets_portal_task_without_finance_details(local_cms):
    today = timezone.localdate()
    year = today.year
    manager_user, manager = account("cycle-own-task-manager", MANAGE)
    role = Role.objects.create(name="Nur Ablauf Verantwortlich")
    responsible_user, responsible = account("cycle-own-task-responsible")
    RoleAssignment.objects.create(user=responsible_user, role=role)
    assert create_version(manager, year).status_code == HTTPStatus.FOUND
    version = AnnualCycleVersion.objects.get(year=year, version=1)
    version.steps.update(responsible_role=role, responsible_code="",
                         opens_on=None, due_on=today, reminder_on=today)
    assert manager.post(
        reverse("annualcycle:activate", args=[version.pk]), {"reason": "Aufgabenprüfung"},
    ).status_code == HTTPStatus.FOUND
    home = responsible.get(reverse("accounts:home"))
    assert home.status_code == HTTPStatus.OK
    tasks = {
        source.title: (key, count)
        for key, source, count in portal.pending_tasks(home.wsgi_request)
    }
    assert tasks["Jahresablauf-Fristen"][0] == "annual-cycle"
    assert tasks["Jahresablauf-Fristen"][1] == EXPECTED_TASK_COUNT
    html = home.content.decode()
    assert "Jahresablauf-Fristen" in html
    assert manager_user.email not in html
    # Direct link still only shows own steps and no finance indicators.
    page = responsible.get(reverse("annualcycle:index"), {"jahr": year})
    assert page.status_code == HTTPStatus.OK
    assert page.context["show_finance"] is False
    assert len(page.context["steps"]) == len(PROCESS_CHOICES)


def test_cycle_task_link_and_default_selection_open_accessible_version(local_cms):
    today = timezone.localdate()
    year, newer_year = today.year, today.year + 1
    _, manager = account("cycle-accessible-manager", MANAGE)
    role = Role.objects.create(name="Nur älterer Plan verantwortlich")
    responsible_user, responsible = account("cycle-accessible-responsible")
    RoleAssignment.objects.create(user=responsible_user, role=role)
    assert create_version(manager, year).status_code == HTTPStatus.FOUND
    current = AnnualCycleVersion.objects.get(year=year, version=1)
    current.steps.update(
        responsible_role=role, responsible_code="", opens_on=None,
        due_on=today, reminder_on=today,
    )
    assert manager.post(
        reverse("annualcycle:activate", args=[current.pk]), {"reason": "Aktueller Plan"},
    ).status_code == HTTPStatus.FOUND
    assert create_version(manager, newer_year).status_code == HTTPStatus.FOUND
    older_newer = AnnualCycleVersion.objects.get(year=newer_year, version=1)
    older_newer.steps.update(responsible_role=role, responsible_code="")
    assert manager.post(
        reverse("annualcycle:activate", args=[older_newer.pk]), {"reason": "Erste Fassung"},
    ).status_code == HTTPStatus.FOUND
    assert create_version(manager, newer_year, reason="Ablösung").status_code == HTTPStatus.FOUND
    newer = AnnualCycleVersion.objects.get(year=newer_year, version=2)
    newer.steps.update(responsible_role=None, responsible_code=MANAGE)
    assert manager.post(
        reverse("annualcycle:activate", args=[newer.pk]), {"reason": "Neue Fassung"},
    ).status_code == HTTPStatus.FOUND
    older_newer.refresh_from_db()
    assert older_newer.state == AnnualCycleVersion.State.SUPERSEDED

    home = responsible.get(reverse("accounts:home"))
    assert home.status_code == HTTPStatus.OK
    section = portal.task_section(home.wsgi_request)
    item = next(item for item in section.items if item.title == "Jahresablauf-Fristen")
    assert f"jahr={year}" in item.url and f"version={current.pk}" in item.url
    linked = responsible.get(item.url)
    assert linked.status_code == HTTPStatus.OK
    assert linked.context["version"].pk == current.pk
    assert linked.context["show_finance"] is False
    default = responsible.get(reverse("annualcycle:index"))
    assert default.status_code == HTTPStatus.OK
    assert default.context["version"].pk == current.pk
    explicit_year = responsible.get(reverse("annualcycle:index"), {"jahr": newer_year})
    assert explicit_year.status_code == HTTPStatus.OK
    assert explicit_year.context["version"].pk == older_newer.pk


def test_cycle_finance_pages_do_not_grow_queries_with_active_plan_years(local_cms):
    from .test_finance_audit import role_client

    actor, client, _assignment, _role = role_client(
        "cycle-query-auditor", valid_until=timezone.now() + timedelta(hours=2),
    )
    url = reverse("payments:finance_audit")

    def count_queries():
        with CaptureQueriesContext(connection) as captured:
            response = client.get(url, {"jahr": timezone.localdate().year})
        assert response.status_code == HTTPStatus.OK
        return len(captured)

    baseline = count_queries()
    manager = account("cycle-query-owner", PermissionCode.MEMBERS_MANAGE)[0]
    counts = []
    for year in (timezone.localdate().year - 1, timezone.localdate().year,
                 timezone.localdate().year + 1):
        version = AnnualCycleVersion.objects.create(
            year=year, version=1, state=AnnualCycleVersion.State.DRAFT,
            created_by=manager, submission_id=uuid4(),
        )
        version.steps.bulk_create([
            AnnualCycleStep(
                version=version, process=process, title=label,
                due_on=timezone.localdate(), reminder_on=timezone.localdate(),
                responsible_code=MANAGE,
            )
            for process, label in PROCESS_CHOICES
        ])
        version.state = AnnualCycleVersion.State.ACTIVE
        version.activated_by = manager
        version.activated_at = timezone.now()
        version.save(update_fields=["state", "activated_by", "activated_at"])
        counts.append(count_queries())
    assert counts[0] == counts[1] == counts[2]
    assert counts[0] <= baseline + 12
    assert counts[0] <= QUERY_BUDGET
    assert actor.pk and manager.pk


def test_cycle_authorization_precedes_year_validation(local_cms):
    today = timezone.localdate()
    year = today.year
    _, manager = account("cycle-order-manager", MANAGE)
    _, outsider = account("cycle-order-outsider", PermissionCode.MEMBERS_READ)
    url = reverse("annualcycle:index") + "?jahr=kein-jahr"
    anonymous = Client().get(url)
    assert anonymous.status_code in {HTTPStatus.FORBIDDEN, HTTPStatus.FOUND}
    assert "Bitte ein gültiges Jahr angeben" not in anonymous.content.decode()
    denied = outsider.get(url)
    assert denied.status_code in {HTTPStatus.FORBIDDEN, HTTPStatus.FOUND}
    assert "Bitte ein gültiges Jahr angeben" not in denied.content.decode()
    assert create_version(manager, year).status_code == HTTPStatus.FOUND
    assert manager.get(url).status_code == HTTPStatus.BAD_REQUEST


def test_cycle_non_finance_responsible_scope_hides_finance_details_and_foreign_steps(local_cms):
    today = timezone.localdate()
    year = today.year
    manager_user, manager = account("cycle-scope-manager", MANAGE)
    own_role = Role.objects.create(name="Nur Völkermeldung Ablauf")
    foreign_role = Role.objects.create(name="Fremde Ablaufrolle")
    responsible_user, responsible = account("cycle-scope-responsible")
    RoleAssignment.objects.create(user=responsible_user, role=own_role)
    ColonyReportingYear.objects.create(
        year=year, reference_date=date(year, 1, 1), opens_on=date(year - 1, 12, 1),
        closes_on=date(year, 1, 15), recorded_by=manager_user,
    )
    assert create_version(manager, year, reason="Scope-Test").status_code == HTTPStatus.FOUND
    version = AnnualCycleVersion.objects.get(year=year, version=1)
    version.steps.filter(process=Process.COLONY_REPORT).update(
        responsible_role=own_role, responsible_code="",
    )
    version.steps.exclude(process=Process.COLONY_REPORT).update(
        responsible_role=foreign_role, responsible_code="",
    )
    assert manager.post(
        reverse("annualcycle:activate", args=[version.pk]), {"reason": "Scope-Test"},
    ).status_code == HTTPStatus.FOUND

    response = responsible.get(reverse("annualcycle:index"), {"jahr": year})
    assert response.status_code == HTTPStatus.OK
    assert response.context["can_manage"] is False
    assert response.context["show_finance"] is False
    assert [row["process"] for row in response.context["steps"]] == [Process.COLONY_REPORT]
    assert response.context["audits"] == [] and response.context["versions"] == []
    html = response.content.decode()
    assert "Völkermeldung" in html and "Nur Völkermeldung Ablauf" in html
    assert "Kassenabschluss und Prüfung" not in html
    assert "Fremde Ablaufrolle" not in html
    assert "Meldejahr eingerichtet" not in html
    assert "Bestehender Prozess" not in html
    assert "Änderungsprotokoll" not in html
    assert "Kassenbericht" not in html
    assert manager_user.email not in html
    # Own year list only and direct foreign year access fails closed.
    assert response.context["years"] == [year]
    foreign_year = year + 1
    assert manager.post(reverse("annualcycle:create"), {
        "year": foreign_year, "reason": "Fremdes Jahr", "submission_id": str(uuid4()),
    }).status_code == HTTPStatus.FOUND
    foreign_version = AnnualCycleVersion.objects.get(year=foreign_year, version=1)
    foreign_version.steps.update(responsible_role=foreign_role, responsible_code="")
    assert responsible.get(reverse("annualcycle:index"), {"jahr": foreign_year}).status_code == HTTPStatus.FORBIDDEN
    assert responsible.get(
        reverse("annualcycle:index") + "?jahr=kein-jahr",
    ).status_code == HTTPStatus.BAD_REQUEST


def test_cycle_copy_handles_archived_responsible_role(local_cms):
    today = timezone.localdate()
    year = today.year
    _, manager = account("cycle-archive-manager", MANAGE)
    role = Role.objects.create(name="Archivierte Jahresrolle")
    assert create_version(manager, year).status_code == HTTPStatus.FOUND
    source = AnnualCycleVersion.objects.get(year=year, version=1)
    source.steps.filter(process=Process.CASH_CLOSE_AUDIT).update(
        responsible_role=role, responsible_code="",
    )
    role.archived_at = timezone.now()
    role.is_active = False
    role.save(update_fields=["archived_at", "is_active"])
    assert create_version(manager, year + 1, reason="Jahreswechsel").status_code == HTTPStatus.FOUND
    copied = AnnualCycleVersion.objects.get(year=year + 1, version=1)
    step = copied.steps.get(process=Process.CASH_CLOSE_AUDIT)
    assert step.responsible_role_id is None
    assert step.responsible_code
    assert all(item.responsible_role_id != role.pk for item in copied.steps.all())
    edit_url = reverse("annualcycle:edit", args=[copied.pk])
    page = manager.get(edit_url)
    assert page.status_code == HTTPStatus.OK
    archived_picker = Role.objects.create(
        name="Picker Archivrolle", archived_at=timezone.now(), is_active=False,
    )
    role_choices = page.context["form"].fields["cash_close_audit_responsible_role"].choices
    assert archived_picker.pk not in {int(value) for value, _label in role_choices if value}
    assert manager.post(edit_url, step_payload(copied)).status_code == HTTPStatus.FOUND


def test_cycle_rejects_year_9999_without_server_error(local_cms):
    _, manager = account("cycle-year-max", MANAGE)
    assert annual_forms.MAX_YEAR == MAX_PLAN_YEAR
    with pytest.raises(ValidationError):
        annual_services._default_steps(9999)
    response = create_version(manager, 9999)
    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert not AnnualCycleVersion.objects.filter(year=9999).exists()
    assert manager.get(reverse("annualcycle:create")).status_code == HTTPStatus.OK
