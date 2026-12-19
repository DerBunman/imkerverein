from datetime import timedelta
from uuid import uuid4

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import DirectPermissionGrant
from accounts.permissions import PermissionCode
from members.models import ApplicationDecision, Member, MembershipApplication, ProfileChangeRequest
from website import portal

from .helpers import account

# Fixture accounts use force_login; real authentication tests retain Argon2.
pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]

MANAGE = PermissionCode.MEMBERS_MANAGE
APPLICATIONS = PermissionCode.MEMBERS_APPLICATIONS


def application(*, verified):
    now = timezone.now()
    return MembershipApplication.objects.create(
        given_names="Demo", family_name="Biene", email=f"{uuid4().hex}@example.invalid",
        notice_version="synthetic", created_at=now - timedelta(hours=1),
        expires_at=now + timedelta(hours=23), verified_at=now if verified else None,
        token_digest=None if verified else uuid4().hex,
    )


def proposal(actor, number):
    member = Member.objects.create(member_number=number, given_names="Demo", family_name="Biene")
    return ProfileChangeRequest.objects.create(
        member=member, requester=actor, field="family_name", old_value="Biene",
        new_value="Beispiel", reason="Synthetische Änderung",
    )


def counts(response):
    assert response.status_code == 200
    return {item["label"]: item["task_count"] for group in response.context["portal_groups"]
            for item in group["items"]}


def dashboard_tasks(response):
    return {item.title: item.task_count for section in response.context["dashboard_sections"]
            if section.title == "Offene Aufgaben" for item in section.items}


def test_task_counts_are_shared_and_clear_after_decisions(local_cms):
    actor, client = account("tasks-manager", MANAGE, APPLICATIONS)
    requester, _ = account("tasks-requester")
    pending = application(verified=True)
    application(verified=False)
    closed = application(verified=True)
    ApplicationDecision.objects.create(application=closed, actor=actor, outcome="rejected")
    first = proposal(requester, "IV-task-first")
    proposal(requester, "IV-task-second")
    own = proposal(actor, "IV-task-own")
    home = reverse("accounts:home")
    page = client.get(home)
    assert counts(page)["Mitglieder"] == 3
    assert counts(page)["Mitgliedsanträge"] == 1
    assert dashboard_tasks(page) == {"Änderungswünsche": 3, "Mitgliedsanträge": 1}
    assert page.context["portal_task_total"] == 4
    assert page.context["dashboard_sections"][0].title == "Offene Aufgaben"
    app_path = reverse("member_application_admin:index")
    assert app_path + "?status=offen" in page.content.decode()
    assert reverse("member_admin:profile_requests") in page.content.decode()
    member_page = client.get(reverse("member_admin:index"))
    assert member_page.context["profile_task_count"] == 3
    assert 'portal-task-action has-tasks' in member_page.content.decode()
    filtered = client.get(app_path, {"status": "offen"})
    assert [row.pk for row in filtered.context["page_obj"]] == [pending.pk]
    assert client.post(reverse("member_admin:profile_request_decide", args=[first.pk]), {
        "outcome": "rejected", "reason": "Synthetische Entscheidung",
    }).status_code == 302
    assert client.post(reverse("member_application_admin:decide", args=[pending.pk]), {
        "outcome": "rejected", "decision_date": timezone.localdate().isoformat(),
        "resolution_reference": "Synthetischer Beschluss", "confirm": "on",
    }).status_code == 302
    assert ApplicationDecision.objects.filter(application=pending, outcome="rejected").exists()
    page = client.get(home)
    assert counts(page)["Mitglieder"] == 2
    assert counts(page)["Mitgliedsanträge"] == 0
    assert dashboard_tasks(page) == {"Änderungswünsche": 2}
    remaining = ProfileChangeRequest.objects.get(member__member_number="IV-task-second")
    assert client.post(reverse("member_admin:profile_request_decide", args=[remaining.pk]), {
        "outcome": "rejected", "reason": "Synthetische Entscheidung",
    }).status_code == 302
    assert dashboard_tasks(client.get(home)) == {"Änderungswünsche": 1}
    assert client.post(reverse("member_admin:profile_request_decide", args=[own.pk]), {
        "outcome": "rejected", "reason": "Synthetische Entscheidung",
    }).status_code == 302
    page = client.get(home)
    assert dashboard_tasks(page) == {}
    assert page.context["portal_task_total"] == 0
    assert b'class="portal-task-count"' not in page.content


def test_task_counts_enforce_scope_decision_permission_and_mfa(local_cms):
    requester, _ = account("tasks-scope-requester")
    first = proposal(requester, "IV-task-visible")
    proposal(requester, "IV-task-hidden")
    application(verified=True)
    actor, scoped = account("tasks-scoped", MANAGE, scope=("members", str(first.member_id)))
    DirectPermissionGrant.objects.create(user=actor, permission=APPLICATIONS)
    _, reader = account("tasks-reader", PermissionCode.MEMBERS_READ, APPLICATIONS)
    _, no_mfa = account("tasks-no-mfa", MANAGE, APPLICATIONS, verified=False)
    home = reverse("accounts:home")
    page = scoped.get(home)
    assert counts(page)["Mitglieder"] == 1
    assert counts(page)["Mitgliedsanträge"] == 0
    assert dashboard_tasks(page) == {"Änderungswünsche": 1}
    assert scoped.get(reverse("member_admin:index")).context["profile_task_count"] == 1
    assert dashboard_tasks(reader.get(home)) == {}
    assert no_mfa.get(home).status_code == 302
    assert b'class="portal-task-count"' not in Client().get(reverse("website:home")).content
    DirectPermissionGrant.objects.filter(user=actor, permission=MANAGE).update(revoked_at=timezone.now())
    assert dashboard_tasks(scoped.get(home)) == {}


def test_task_projection_is_fresh_per_evaluation_and_does_not_scale_with_rows(local_cms):
    _, client = account("tasks-query-manager", MANAGE, APPLICATIONS)
    requester, _ = account("tasks-query-requester")
    proposal(requester, "IV-task-query-0")
    application(verified=True)
    home = reverse("accounts:home")

    def get():
        with CaptureQueriesContext(connection) as captured:
            page = client.get(home)
        return page, len(captured)

    def repeated(page):
        with CaptureQueriesContext(connection) as captured:
            portal.pending_tasks(page.wsgi_request)
            portal.task_section(page.wsgi_request)
            portal.pending_tasks(page.wsgi_request)
        return len(captured)

    before, baseline = get()
    repeated_before = repeated(before)
    for i in range(1, 21):
        proposal(requester, f"IV-task-query-{i}")
        application(verified=True)
    after, grown = get()
    assert dashboard_tasks(before) == {"Änderungswünsche": 1, "Mitgliedsanträge": 1}
    assert dashboard_tasks(after) == {"Änderungswünsche": 21, "Mitgliedsanträge": 21}
    assert grown <= baseline + 1
    assert repeated_before > 0
    assert repeated(after) == repeated_before
