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
from members.models import Member, Membership, MembershipType, MembershipTypeAudit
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
    html = response.content.decode()
    assert "Ungeklärt" not in html and "Testbetrieb" not in html and "Testfreigabe" not in html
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

def archive_url(kind):
    return reverse("members:type_archive", kwargs={"key": kind.key})


def archive_data(kind, **changes):
    return {"expected": type_admin.revision_token(kind), "confirm": "on", **changes}


def test_archive_unused_type_preserves_rules_and_audit(ordinary):
    actor, client = account("types-archive", MANAGE, APPROVE)
    assert client.post(detail(ordinary), draft_data(ordinary)).status_code == 302
    assert client.post(detail(ordinary), approval_data(ordinary)).status_code == 302
    original = list(ordinary.versions.values_list("pk", flat=True))
    index = reverse("members:types")
    assert client.get(archive_url(ordinary)).status_code == 200
    assert client.post(archive_url(ordinary), archive_data(ordinary, confirm="")).status_code == 400
    assert client.post(archive_url(ordinary), archive_data(ordinary, expected=0)).status_code == 400
    ordinary.refresh_from_db()
    assert ordinary.archived_at is None
    assert client.post(archive_url(ordinary), archive_data(ordinary)).status_code == 302
    ordinary.refresh_from_db()
    assert ordinary.archived_at is not None and not ordinary.is_active
    assert list(ordinary.versions.values_list("pk", flat=True)) == original
    event = ordinary.audit_events.get(action="archive")
    assert event.actor_id == actor.pk
    assert event.details["before"]["is_active"] is True
    assert event.details["after"]["is_active"] is False
    assert event.details["after"]["archived_at"] == ordinary.archived_at.isoformat()
    assert ordinary.key not in [row["kind"].key for row in client.get(index).context["rows"]]
    archived = client.get(index, {"archived": "1", "q": ordinary.name})
    assert [row["kind"].key for row in archived.context["rows"]] == [ordinary.key]
    assert not archived.context["rows"][0]["can_archive"]
    response = client.get(detail(ordinary))
    assert response.status_code == 200 and not response.context["can_manage"]
    assert "Mitgliedschaftstyp archiviert" in response.content.decode()
    assert client.post(detail(ordinary), metadata_data(ordinary)).status_code == 400
    assert client.post(detail(ordinary), draft_data(ordinary)).status_code == 400
    assert client.post(archive_url(ordinary), archive_data(ordinary)).status_code == 403
    ordinary.refresh_from_db()
    assert not ordinary.is_active


def test_archive_checks_permissions_csrf_and_membership_history(ordinary):
    actor, client = account("types-archive-manager", MANAGE)
    _, approver = account("types-archive-approver", APPROVE)
    _, unverified = account("types-archive-no-mfa", MANAGE, verified=False)
    _, scoped = account("types-archive-wrong-scope", MANAGE, scope=("membership_types", "OTHER"))
    url = archive_url(ordinary)
    data = archive_data(ordinary)
    for unauthorized in (Client(), approver, unverified, scoped):
        assert unauthorized.get(url).status_code == 403
        assert unauthorized.post(url, data).status_code == 403
    strict = Client(enforce_csrf_checks=True)
    strict.cookies = client.cookies
    assert strict.post(url, data).status_code == 403
    assert client.get(url).status_code == 200
    member = Member.objects.create(member_number="ARCHIVE-1", given_names="Test", family_name="Historie")
    day = timezone.localdate()
    Membership.objects.create(member=member, membership_type=ordinary, valid_from=day - timedelta(days=2),
                              valid_until=day - timedelta(days=1), recorded_by=actor)
    response = client.post(url, data)
    assert response.status_code == 400
    assert "historischen Mitgliedschaften" in response.content.decode()
    ordinary.refresh_from_db()
    assert ordinary.archived_at is None and ordinary.is_active
    assert not ordinary.audit_events.filter(action="archive").exists()
    assert client.post(detail(ordinary), metadata_data(ordinary, is_active="")).status_code == 302
    ordinary.refresh_from_db()
    assert not ordinary.is_active and ordinary.archived_at is None
    assert client.post(detail(ordinary), metadata_data(ordinary)).status_code == 302
    grant = DirectPermissionGrant.objects.get(user=actor, permission=MANAGE)
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    assert client.post(url, archive_data(ordinary)).status_code == 403


def test_type_list_archive_projection_query_growth(ordinary):
    _, client = account("types-archive-query", MANAGE)
    index = reverse("members:types")
    ordinary.versions.create(local_fee_exempt=False)

    def query_count():
        with CaptureQueriesContext(connection) as captured:
            response = client.get(index)
        assert response.status_code == 200
        return len(captured), response.context["rows"]

    small, _ = query_count()
    for number in range(15):
        kind = MembershipType.objects.create(key=f"QUERY-{number}", name=f"Query {number}")
        kind.versions.create(local_fee_exempt=False)
    large, rows = query_count()
    assert len(rows) >= 16
    assert large <= small + 2
    assert all(row["latest"] is not None for row in rows if row["kind"].key.startswith("QUERY-"))
