from datetime import timedelta
from unittest.mock import patch

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import DirectPermissionGrant
from accounts.permissions import PermissionCode
from members import type_admin
from members.models import MembershipType, MembershipTypeAudit
from members.selectors import approved_type_version

from .helpers import account

pytestmark = pytest.mark.django_db

MANAGE = PermissionCode.MEMBERSHIP_TYPES_MANAGE
APPROVE = PermissionCode.MEMBERSHIP_TYPES_APPROVE


@pytest.fixture
def ordinary(local_cms):
    kind, _ = MembershipType.objects.get_or_create(
        key="ORDINARY", defaults={"name": "Ordentliches Mitglied"},
    )
    return kind


def detail(kind):
    return reverse("members:type_detail", kwargs={"key": kind.key})


def draft_data(kind, **changes):
    return {
        "action": "draft", "expected": type_admin.revision_token(kind),
        "valid_from": timezone.localdate().isoformat(), "valid_until": "",
        "default_association_fee_group": "",
        **{field: "no" for field, _ in type_admin.FLAGS}, **changes,
    }


def approval_data(kind, **changes):
    return {"action": "approve", "expected": type_admin.revision_token(kind),
            "version": type_admin.latest(kind).pk, "confirm": "on", **changes}


def metadata_data(kind, **changes):
    return {"action": "metadata", "expected": type_admin.revision_token(kind),
            "name": kind.name, "description": kind.description, "is_active": "on", **changes}


def test_type_navigation_scope_mfa_and_revocation(ordinary):
    MembershipType.objects.get_or_create(key="PASSIVE", defaults={"name": "Passiv"})
    index = reverse("members:types")
    create = reverse("members:type_create")
    user, scoped = account("types-scoped", MANAGE, scope=("membership_types", ordinary.key))
    _, unverified = account("types-unverified", MANAGE, verified=False)
    _, outsider = account("types-outsider")
    _, approver = account("types-approve-only", APPROVE)
    for client in (Client(), unverified, outsider):
        assert client.get(index).status_code == 403
        assert client.get(detail(ordinary)).status_code == 403
        assert client.post(detail(ordinary), draft_data(ordinary)).status_code == 403
    response = scoped.get(index)
    assert response.status_code == 200
    assert [row["kind"].key for row in response.context["rows"]] == [ordinary.key]
    assert index.encode() in scoped.get(reverse("accounts:home")).content
    assert scoped.get(reverse("members:type_detail", kwargs={"key": "PASSIVE"})).status_code == 403
    assert scoped.post(create, {"name": "Nicht erlaubt"}).status_code == 403
    assert approver.post(create, {"name": "Nicht erlaubt"}).status_code == 403
    assert approver.post(detail(ordinary), draft_data(ordinary)).status_code == 403
    grant = DirectPermissionGrant.objects.get(user=user, permission=MANAGE)
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    assert scoped.get(index).status_code == 403
    with patch("accounts.role_admin.local_enabled", return_value=False):
        assert approver.get(index).status_code == 403


def test_create_metadata_deactivate_and_stale_token(ordinary):
    actor, client = account("types-manage", MANAGE)
    create = reverse("members:type_create")
    assert client.post(create, {"name": ordinary.name.upper()}).status_code == 200
    result = client.post(create, {"name": "Fördermitglied Test", "description": "Synthetisch"})
    assert result.status_code == 302
    kind = MembershipType.objects.get(name="Fördermitglied Test")
    assert kind.key.startswith("CUSTOM-") and kind.is_active
    assert not kind.versions.exists()
    assert kind.audit_events.get().actor_id == actor.pk
    old = metadata_data(kind, name="Umbenannt")
    assert client.post(detail(kind), old).status_code == 302
    assert client.post(detail(kind), old).status_code == 400
    kind.refresh_from_db()
    assert kind.name == "Umbenannt"
    assert client.post(detail(kind), metadata_data(kind, is_active="")).status_code == 302
    kind.refresh_from_db()
    assert not kind.is_active
    assert client.post(detail(kind), draft_data(kind)).status_code == 400
    rows = client.get(reverse("members:types")).context["rows"]
    assert rows[-1]["kind"].pk == kind.pk
    assert client.post(detail(kind), metadata_data(kind)).status_code == 302
    assert kind.audit_events.count() == 4


def test_versions_demo_approval_and_history(ordinary):
    editor, edit_client = account("types-editor", MANAGE)
    publisher, approve_client = account("types-publisher", APPROVE)
    url = detail(ordinary)
    today = timezone.localdate()
    tomorrow = today + timedelta(days=1)
    original_count = ordinary.versions.count()
    assert edit_client.post(url, draft_data(ordinary, valid_until=today.isoformat())).status_code == 400
    assert edit_client.post(url, draft_data(ordinary, local_fee_exempt="yes")).status_code == 302
    first = type_admin.latest(ordinary)
    assert first.created_by_id == editor.pk
    assert first.local_fee_exempt is True and first.voting_eligible is False
    assert approved_type_version(ordinary, today) is None
    assert edit_client.post(url, approval_data(ordinary)).status_code == 403
    assert approve_client.post(url, approval_data(ordinary, confirm="")).status_code == 400
    strict = Client(enforce_csrf_checks=True)
    strict.cookies = approve_client.cookies
    assert strict.post(url, approval_data(ordinary)).status_code == 403
    assert approve_client.post(url, approval_data(ordinary)).status_code == 302
    first.refresh_from_db()
    assert first.approved_by_id == publisher.pk
    assert approved_type_version(ordinary, today) == first
    assert edit_client.post(url, draft_data(ordinary, valid_from=tomorrow.isoformat(),
                                            local_fee_exempt="no")).status_code == 302
    second = type_admin.latest(ordinary)
    assert second.pk != first.pk and second.approved_at is None
    assert approve_client.post(url, approval_data(ordinary, version=first.pk)).status_code == 400
    assert approve_client.post(url, approval_data(ordinary)).status_code == 302
    first.refresh_from_db()
    second.refresh_from_db()
    assert first.local_fee_exempt is True and first.valid_until == tomorrow
    assert second.local_fee_exempt is False and second.approved_by_id == publisher.pk
    assert approved_type_version(ordinary, today) == first
    assert approved_type_version(ordinary, tomorrow) == second
    assert ordinary.versions.count() == original_count + 2
    assert MembershipTypeAudit.objects.filter(membership_type=ordinary, action="close_interval").count() == 1
    assert "Freigegeben" in approve_client.get(url).content.decode()
    assert approve_client.post(url, metadata_data(ordinary)).status_code == 403



def test_binary_flags_and_existing_incomplete_draft(ordinary):
    _, client = account("types-binary", MANAGE, APPROVE)
    old = ordinary.versions.create(local_fee_exempt=True)
    response = client.get(detail(ordinary))
    form = response.context["draft"]
    for field, _ in type_admin.FLAGS:
        assert list(form.fields[field].choices) == [("", "Bitte auswählen"), ("yes", "Ja"), ("no", "Nein")]
    assert form.initial["local_fee_exempt"] == "yes"
    assert form.initial["voting_eligible"] == "yes"
    assert form.initial["valid_from"] == timezone.localdate()
    metadata = response.context["metadata"]
    assert list(metadata.fields["colony_reporting_default"].choices) == [
        ("", "Ungeklärt"), ("yes", "Ja"), ("no", "Nein"),
    ]
    assert metadata.initial["colony_reporting_default"] == "yes"
    assert "Ungeklärt" not in form.as_p()
    html = response.content.decode()
    assert "Testbetrieb" not in html and "Testfreigabe" not in html
    assert client.post(detail(ordinary), approval_data(ordinary)).status_code == 400
    assert client.post(detail(ordinary), draft_data(ordinary, voting_eligible="unknown")).status_code == 400
    assert client.post(detail(ordinary), draft_data(ordinary, local_fee_exempt="yes")).status_code == 302
    old.refresh_from_db()
    assert old.approved_at is None and old.voting_eligible is None
    assert type_admin.complete(type_admin.latest(ordinary))
    assert client.post(detail(ordinary), approval_data(ordinary)).status_code == 302

def test_statutory_class_cannot_be_reinterpreted(ordinary):
    _, client = account("types-classification", MANAGE)
    result = client.post(reverse("members:type_create"), {
        "name": "Zusatztyp", "statutory_class": "ordinary",
    })
    assert result.status_code == 302
    kind = MembershipType.objects.get(name="Zusatztyp")
    assert kind.statutory_class == "ordinary"
    assert client.post(detail(kind), metadata_data(kind, statutory_class="honorary")).status_code == 400
    kind.refresh_from_db()
    assert kind.statutory_class == "ordinary"


def test_rule_preview_and_combined_approval_are_permission_bound(ordinary):
    _, editor = account("types-preview-editor", MANAGE)
    actor, both = account("types-preview-both", MANAGE, APPROVE)
    url = detail(ordinary)
    payload = draft_data(ordinary, action="preview", colony_reporting_required="yes")
    original_count = ordinary.versions.count()
    page = editor.post(url, payload)
    assert page.status_code == 200 and page.context["preview"]
    assert ordinary.versions.count() == original_count
    edited = editor.post(url, {**payload, "action": "edit"})
    assert edited.status_code == 200 and not edited.context["preview"]
    assert edited.context["draft"]["colony_reporting_required"].value() == "yes"
    assert editor.post(url, {**payload, "action": "save_and_approve"}).status_code == 403
    assert ordinary.versions.count() == original_count
    assert both.post(url, {**payload, "action": "save_and_approve"}).status_code == 302
    current = type_admin.current_version(ordinary)
    assert current.colony_reporting_required is True
    assert current.created_by_id == actor.pk and current.approved_by_id == actor.pk
    assert both.post(url, {**payload, "action": "save_and_approve"}).status_code == 400
    assert ordinary.versions.count() == original_count + 1
    assert both.post(url, draft_data(ordinary, action="save_and_approve")).status_code == 302
    current.refresh_from_db()
    assert current.superseded and current.valid_until == current.valid_from
    assert current.colony_reporting_required is True
    assert type_admin.current_version(ordinary).colony_reporting_required is False
    assert ordinary.versions.count() == original_count + 2


def test_pending_policy_task_and_filtered_worklist(ordinary):
    _, editor = account("types-task-editor", MANAGE)
    actor, approver = account("types-task-approver", APPROVE, scope=("membership_types", ordinary.key))
    home = reverse("accounts:home")
    url = detail(ordinary)
    assert editor.post(url, draft_data(ordinary)).status_code == 302
    page = approver.get(home)
    tasks = {item.title: item.task_count for section in page.context["dashboard_sections"]
             if section.title == "Offene Aufgaben" for item in section.items}
    assert tasks["Vereinsregeln freigeben"] == 1
    assert type_admin.pending_approval_count(page.wsgi_request) == 1
    filtered = approver.get(reverse("members:types"), {"status": "freigabe"})
    assert [row["kind"].pk for row in filtered.context["rows"]] == [ordinary.pk]
    assert editor.get(reverse("members:types"), {"status": "freigabe"}).context["rows"] == []
    assert approver.post(url, approval_data(ordinary)).status_code == 302
    assert type_admin.pending_approval_count(approver.get(home).wsgi_request) == 0
    DirectPermissionGrant.objects.filter(user=actor, permission=APPROVE).update(revoked_at=timezone.now())
    assert approver.get(url).status_code == 403


def test_policy_worklist_query_growth_and_future_rules(ordinary):
    actor, client = account("types-query", MANAGE, APPROVE)
    today = timezone.localdate()
    tomorrow = today + timedelta(days=1)
    assert client.post(detail(ordinary), draft_data(ordinary, valid_from=tomorrow.isoformat())).status_code == 302
    assert client.post(detail(ordinary), approval_data(ordinary)).status_code == 302
    page = client.get(detail(ordinary))
    assert page.context["current"] is None
    assert page.context["current_flags"][1][1] is True
    assert page.context["draft"].initial["colony_reporting_required"] == "yes"
    assert len(page.context["scheduled"]) == 1
    url = reverse("members:types")
    with CaptureQueriesContext(connection) as small:
        assert client.get(url).status_code == 200
    for index in range(20):
        kind = MembershipType.objects.create(key=f"QUERY-{index}", name=f"Testtyp {index}")
        kind.versions.create(created_by=actor, valid_from=today, **{field: True for field, _ in type_admin.FLAGS})
    with CaptureQueriesContext(connection) as large:
        result = client.get(url)
    assert result.status_code == 200
    assert result.context["pending_approvals"] == 20
    assert len(large) <= len(small) + 1
    assert client.get(url, {"status": "freigabe"}).context["page"].paginator.count == 20


def test_immediate_policy_preserves_and_can_cancel_future_plan(ordinary):
    _, client = account("types-immediate", MANAGE, APPROVE)
    _, editor = account("types-cancel-denied", MANAGE)
    today = timezone.localdate()
    tomorrow = today + timedelta(days=1)
    url = detail(ordinary)
    assert client.post(url, draft_data(ordinary, action="save_and_approve")).status_code == 302
    first = type_admin.current_version(ordinary)
    assert client.post(url, draft_data(ordinary, action="save_and_approve",
                                       valid_from=tomorrow.isoformat(), voting_eligible="yes")).status_code == 302
    future = type_admin.latest(ordinary)
    payload = draft_data(ordinary, action="preview", colony_reporting_required="yes")
    page = client.post(url, payload)
    assert page.status_code == 200 and page.context["preview_end"] == tomorrow
    assert page.context["limited_by_plan"]
    assert client.post(url, {**payload, "action": "save_and_approve"}).status_code == 302
    current = type_admin.current_version(ordinary)
    first.refresh_from_db()
    assert first.superseded and first.valid_until == today
    assert current.colony_reporting_required and current.valid_until == tomorrow
    assert approved_type_version(ordinary, tomorrow) == future
    cancel = {"action": "cancel_scheduled", "expected": type_admin.revision_token(ordinary),
              "version": future.pk, "reason": "Planung nicht mehr benötigt", "confirm": "on"}
    assert editor.post(url, cancel).status_code == 403
    assert client.post(url, {**cancel, "version": current.pk}).status_code == 400
    assert client.post(url, {**cancel, "reason": ""}).status_code == 400
    assert client.post(url, cancel).status_code == 302
    future.refresh_from_db()
    current.refresh_from_db()
    assert future.superseded and future.valid_until == future.valid_from
    assert future.voting_eligible is True and future.approved_at is not None
    assert current.valid_until is None
    assert approved_type_version(ordinary, tomorrow) == current
    assert not list(client.get(url).context["scheduled"])
    assert client.post(url, cancel).status_code == 400
    event = MembershipTypeAudit.objects.get(membership_type=ordinary, action="cancel_scheduled")
    assert event.details["reason"] == cancel["reason"]
    assert event.details["before"]["valid_until"] is None


def test_separate_same_day_approval_updates_task_and_retains_prior_day(ordinary):
    _, editor = account("types-immediate-editor", MANAGE)
    actor, approver = account("types-immediate-approver", APPROVE)
    today = timezone.localdate()
    yesterday = today - timedelta(days=1)
    historical = ordinary.versions.create(
        valid_from=yesterday, approved_at=timezone.now(), approved_by=actor,
        **{field: False for field, _ in type_admin.FLAGS},
    )
    url = detail(ordinary)
    assert editor.post(url, draft_data(ordinary, voting_eligible="yes")).status_code == 302
    assert approver.post(url, approval_data(ordinary)).status_code == 302
    first = type_admin.current_version(ordinary)
    assert editor.post(url, draft_data(ordinary, equipment_loans_eligible="yes")).status_code == 302
    home = approver.get(reverse("accounts:home"))
    assert type_admin.pending_approval_count(home.wsgi_request) == 1
    assert approver.post(url, approval_data(ordinary)).status_code == 302
    assert type_admin.pending_approval_count(approver.get(reverse("accounts:home")).wsgi_request) == 0
    first.refresh_from_db()
    historical.refresh_from_db()
    assert first.superseded and first.voting_eligible
    assert historical.valid_until == today and not historical.superseded
    assert approved_type_version(ordinary, yesterday) == historical
    assert type_admin.current_version(ordinary).equipment_loans_eligible
