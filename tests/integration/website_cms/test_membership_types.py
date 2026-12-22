from datetime import timedelta
from http import HTTPStatus
from unittest.mock import patch

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import DirectPermissionGrant
from accounts.permissions import PermissionCode
from fees.models import FeeRate
from members import type_admin
from members.models import (
    Member,
    Membership,
    MembershipApplication,
    MembershipType,
    MembershipTypeAudit,
    MembershipTypeVersion,
)
from members.selectors import approved_type_version

from .helpers import account

# Fixture accounts use force_login; real authentication tests retain Argon2.
pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]

MANAGE = PermissionCode.MEMBERSHIP_TYPES_MANAGE
APPROVE = PermissionCode.MEMBERSHIP_TYPES_APPROVE
TYPE_LIST_PAGE_SIZE = 25
TYPE_LIST_QUERY_BUDGET = 75
MAX_SEEDED_TYPES = 5
TYPE_LIST_SCALE_COUNTS = (5, TYPE_LIST_PAGE_SIZE, 100)


@pytest.fixture
def ordinary(local_cms):
    kind, _ = MembershipType.objects.get_or_create(
        key="ORDINARY", defaults={"name": "Ordentliches Mitglied"},
    )
    return kind


def detail(kind):
    return reverse("members:type_detail", kwargs={"key": kind.key})


def rule_data(kind, **changes):
    return {
        "action": "save_rules", "expected": type_admin.revision_token(kind),
        "valid_from": timezone.localdate().isoformat(), "valid_until": "",
        **{field: "no" for field, _ in type_admin.FLAGS}, **changes,
    }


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
        assert client.get(index).status_code == HTTPStatus.FORBIDDEN
        assert client.get(detail(ordinary)).status_code == HTTPStatus.FORBIDDEN
        assert client.post(detail(ordinary), rule_data(ordinary)).status_code == HTTPStatus.FORBIDDEN
    response = scoped.get(index)
    assert response.status_code == HTTPStatus.OK
    assert [row["kind"].key for row in response.context["rows"]] == [ordinary.key]
    assert index.encode() in scoped.get(reverse("accounts:home")).content
    assert scoped.get(reverse("members:type_detail", kwargs={"key": "PASSIVE"})).status_code == HTTPStatus.FORBIDDEN
    assert scoped.post(create, {"name": "Nicht erlaubt"}).status_code == HTTPStatus.FORBIDDEN
    assert approver.get(index).status_code == HTTPStatus.FORBIDDEN
    assert approver.get(detail(ordinary)).status_code == HTTPStatus.FORBIDDEN
    assert approver.post(create, {"name": "Nicht erlaubt"}).status_code == HTTPStatus.FORBIDDEN
    assert approver.post(detail(ordinary), rule_data(ordinary)).status_code == HTTPStatus.FORBIDDEN
    grant = DirectPermissionGrant.objects.get(user=user, permission=MANAGE)
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    assert scoped.get(index).status_code == HTTPStatus.FORBIDDEN
    with patch("accounts.role_admin.local_enabled", return_value=False):
        assert approver.get(index).status_code == HTTPStatus.FORBIDDEN


def test_create_metadata_deactivate_and_stale_token(ordinary):
    actor, client = account("types-manage", MANAGE)
    create = reverse("members:type_create")
    assert client.post(create, {"name": ordinary.name.upper()}).status_code == HTTPStatus.OK
    result = client.post(create, {"name": "Fördermitglied Test", "description": "Synthetisch"})
    assert result.status_code == HTTPStatus.FOUND
    kind = MembershipType.objects.get(name="Fördermitglied Test")
    assert kind.key.startswith("CUSTOM-") and kind.is_active
    assert not kind.versions.exists()
    assert kind.audit_events.get().actor_id == actor.pk
    old = metadata_data(kind, name="Umbenannt")
    assert client.post(detail(kind), old).status_code == HTTPStatus.FOUND
    assert client.post(detail(kind), old).status_code == HTTPStatus.BAD_REQUEST
    kind.refresh_from_db()
    assert kind.name == "Umbenannt"
    assert client.post(detail(kind), metadata_data(kind, is_active="")).status_code == HTTPStatus.FOUND
    kind.refresh_from_db()
    assert not kind.is_active
    assert client.post(detail(kind), rule_data(kind)).status_code == HTTPStatus.BAD_REQUEST
    rows = client.get(reverse("members:types")).context["rows"]
    assert rows[-1]["kind"].pk == kind.pk
    assert client.post(detail(kind), metadata_data(kind)).status_code == HTTPStatus.FOUND
    assert kind.audit_events.count() == 4


def test_direct_save_versions_and_history(ordinary):
    actor, client = account("types-editor", MANAGE)
    url = detail(ordinary)
    today = timezone.localdate()
    tomorrow = today + timedelta(days=1)
    original_count = ordinary.versions.count()
    assert client.post(url, rule_data(ordinary, valid_from="")).status_code == HTTPStatus.BAD_REQUEST
    assert client.post(url, rule_data(ordinary, valid_until=today.isoformat())).status_code == HTTPStatus.BAD_REQUEST
    strict = Client(enforce_csrf_checks=True)
    strict.cookies = client.cookies
    assert strict.post(url, rule_data(ordinary)).status_code == HTTPStatus.FORBIDDEN
    assert client.post(url, rule_data(ordinary, local_fee_exempt="yes")).status_code == HTTPStatus.FOUND
    first = type_admin.current_version(ordinary)
    assert first.created_by_id == actor.pk and first.approved_by_id == actor.pk
    assert first.local_fee_exempt is True and first.voting_eligible is False
    assert client.post(url, rule_data(ordinary, valid_from=tomorrow.isoformat())).status_code == HTTPStatus.FOUND
    second = type_admin.latest(ordinary)
    first.refresh_from_db()
    assert first.valid_until == tomorrow and first.local_fee_exempt is True
    assert second.local_fee_exempt is False and second.approved_by_id == actor.pk
    assert approved_type_version(ordinary, today) == first
    assert approved_type_version(ordinary, tomorrow) == second
    assert ordinary.versions.count() == original_count + 2
    assert ordinary.audit_events.filter(action="close_interval").count() == 1
    event = ordinary.audit_events.filter(action="save_rules").latest("pk")
    assert event.actor_id == actor.pk
    assert event.details["before"]["local_fee_exempt"] is True
    assert event.details["after"]["local_fee_exempt"] is False


def test_retroactive_rule_requires_free_past_interval(ordinary):
    actor, client = account("types-retroactive", MANAGE)
    url = detail(ordinary)
    today = timezone.localdate()
    old_day = today - timedelta(days=10)
    mid_day = today - timedelta(days=5)
    earlier = today - timedelta(days=20)

    # A historical rule may be entered for a free past interval.
    response = client.post(url, rule_data(
        ordinary, valid_from=old_day.isoformat(), valid_until=today.isoformat(),
        voting_eligible="yes", local_fee_exempt="yes",
    ))
    assert response.status_code == HTTPStatus.FOUND
    historical = ordinary.versions.order_by("-pk").first()
    assert historical.created_by_id == actor.pk and historical.approved_by_id == actor.pk
    assert historical.valid_from == old_day and historical.valid_until == today
    assert approved_type_version(ordinary, mid_day) == historical
    assert approved_type_version(ordinary, today) is None

    # An earlier adjacent historical interval is also allowed.
    response = client.post(url, rule_data(
        ordinary, valid_from=earlier.isoformat(), valid_until=old_day.isoformat(),
        voting_eligible="no",
    ))
    assert response.status_code == HTTPStatus.FOUND
    earliest = ordinary.versions.order_by("-pk").first()
    assert earliest.valid_from == earlier and earliest.valid_until == old_day
    assert approved_type_version(ordinary, earlier) == earliest

    # Today's open-ended rule follows the historical interval.
    response = client.post(url, rule_data(ordinary, valid_from=today.isoformat(), voting_eligible="yes"))
    assert response.status_code == HTTPStatus.FOUND
    current = type_admin.current_version(ordinary)
    assert current.valid_from == today
    assert approved_type_version(ordinary, today) == current

    # Overlapping past intervals are rejected without version or audit changes.
    before = (ordinary.versions.count(), ordinary.audit_events.count())
    assert client.post(url, rule_data(
        ordinary, valid_from=mid_day.isoformat(), valid_until=(today - timedelta(days=1)).isoformat(),
        voting_eligible="no",
    )).status_code == HTTPStatus.BAD_REQUEST
    assert client.post(url, rule_data(
        ordinary, valid_from=(today - timedelta(days=1)).isoformat(), voting_eligible="no",
    )).status_code == HTTPStatus.BAD_REQUEST
    assert (ordinary.versions.count(), ordinary.audit_events.count()) == before

def test_retroactive_rule_handles_open_ended_and_future_plan_conflicts(ordinary):
    _, client = account("types-retroactive-edge", MANAGE)
    url = detail(ordinary)
    today = timezone.localdate()
    tomorrow = today + timedelta(days=1)
    old_day = today - timedelta(days=10)

    # A free past interval may be opened-ended and then becomes current today.
    response = client.post(url, rule_data(
        ordinary, valid_from=old_day.isoformat(), voting_eligible="yes",
    ))
    assert response.status_code == HTTPStatus.FOUND
    opened = type_admin.current_version(ordinary)
    assert opened.valid_from == old_day and opened.valid_until is None
    event = ordinary.audit_events.filter(action="save_rules").latest("pk")
    assert event.details["after"]["valid_from"] == old_day.isoformat()
    assert event.details["after"]["valid_until"] is None
    assert not ordinary.audit_events.filter(action="close_interval").exists()

    # A future plan is preserved; a past rule ending at its start is allowed.
    response = client.post(url, rule_data(
        ordinary, valid_from=tomorrow.isoformat(), voting_eligible="no",
    ))
    assert response.status_code == HTTPStatus.FOUND
    future = type_admin.latest(ordinary)
    opened.refresh_from_db()
    assert opened.valid_until == tomorrow
    # A retroactive rule overlapping the future plan is rejected atomically.
    before = (ordinary.versions.count(), ordinary.audit_events.count())
    assert client.post(url, rule_data(
        ordinary, valid_from=old_day.isoformat(), valid_until=(tomorrow + timedelta(days=1)).isoformat(),
        voting_eligible="yes",
    )).status_code == HTTPStatus.BAD_REQUEST
    assert (ordinary.versions.count(), ordinary.audit_events.count()) == before
    future.refresh_from_db()
    assert future.valid_until is None

    # Another type can have a free open-ended retroactive rule without conflicts.
    kind = MembershipType.objects.create(key="CUSTOM-RETRO-OPEN", name="Retro offen")
    response = client.post(detail(kind), rule_data(
        kind, valid_from=(today - timedelta(days=3)).isoformat(), voting_eligible="yes",
    ))
    assert response.status_code == HTTPStatus.FOUND
    assert type_admin.current_version(kind).valid_from == today - timedelta(days=3)

def test_binary_flags_and_existing_incomplete_draft(ordinary):
    _, client = account("types-binary", MANAGE)
    old = ordinary.versions.create(local_fee_exempt=True)
    response = client.get(detail(ordinary), {"edit": "rules"})
    form = response.context["rules"]
    for field, _ in type_admin.FLAGS:
        assert list(form.fields[field].choices) == [("", "Bitte auswählen"), ("yes", "Ja"), ("no", "Nein")]
    assert form.initial["local_fee_exempt"] == "no"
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
    assert client.post(detail(ordinary), rule_data(ordinary, voting_eligible="unknown")).status_code == HTTPStatus.BAD_REQUEST
    assert client.post(detail(ordinary), rule_data(ordinary, local_fee_exempt="yes")).status_code == HTTPStatus.FOUND
    old.refresh_from_db()
    assert old.approved_at is None and old.voting_eligible is None
    assert type_admin.complete(type_admin.current_version(ordinary))


def test_statutory_class_cannot_be_reinterpreted(ordinary):
    _, client = account("types-classification", MANAGE)
    result = client.post(reverse("members:type_create"), {
        "name": "Zusatztyp", "statutory_class": "ordinary",
    })
    assert result.status_code == HTTPStatus.FOUND
    kind = MembershipType.objects.get(name="Zusatztyp")
    assert kind.statutory_class == "ordinary"
    assert client.post(detail(kind), metadata_data(kind, statutory_class="honorary")).status_code == HTTPStatus.BAD_REQUEST
    kind.refresh_from_db()
    assert kind.statutory_class == "ordinary"


def test_editor_saves_directly_and_stale_submission_is_rejected(ordinary):
    actor, editor = account("types-direct-editor", MANAGE, scope=("membership_types", ordinary.key))
    url = detail(ordinary)
    payload = rule_data(ordinary, colony_reporting_required="yes")
    original_count = ordinary.versions.count()
    page = editor.get(url, {"edit": "rules"})
    assert page.status_code == HTTPStatus.OK and page.context["editing"]
    assert 'value="save_rules"' in page.content.decode()
    assert "Änderungen prüfen" not in page.content.decode()
    assert "Zur Freigabe speichern" not in page.content.decode()
    for action in ("draft", "approve", "preview", "save_and_approve"):
        assert editor.post(url, {**payload, "action": action}).status_code == HTTPStatus.FORBIDDEN
    assert ordinary.versions.count() == original_count
    assert editor.post(url, payload).status_code == HTTPStatus.FOUND
    current = type_admin.current_version(ordinary)
    assert current.colony_reporting_required is True
    assert current.created_by_id == actor.pk and current.approved_by_id == actor.pk
    assert editor.post(url, payload).status_code == HTTPStatus.BAD_REQUEST
    assert ordinary.versions.count() == original_count + 1
    assert editor.post(url, rule_data(ordinary)).status_code == HTTPStatus.FOUND
    current.refresh_from_db()
    assert current.superseded and current.valid_until == current.valid_from
    assert current.colony_reporting_required is True
    assert type_admin.current_version(ordinary).colony_reporting_required is False
    assert ordinary.versions.count() == original_count + 2


def test_legacy_drafts_and_approval_grants_are_not_tasks_or_write_authority(ordinary):
    _, editor = account("types-task-editor", MANAGE)
    _, approver = account("types-task-approver", APPROVE, scope=("membership_types", ordinary.key))
    draft = ordinary.versions.create(
        valid_from=timezone.localdate(), **{field: True for field, _ in type_admin.FLAGS},
    )
    home = reverse("accounts:home")
    url = detail(ordinary)
    for client in (editor, approver):
        page = client.get(home)
        assert page.status_code == HTTPStatus.OK
        assert all(item.title != "Vereinsregeln freigeben" for section in page.context["dashboard_sections"]
                   for item in section.items)
        assert "Vereinsregeln freigeben" not in page.content.decode()
    assert approver.get(url).status_code == HTTPStatus.FORBIDDEN
    assert approver.post(url, rule_data(ordinary)).status_code == HTTPStatus.FORBIDDEN
    assert editor.post(url, {"action": "approve", "expected": type_admin.revision_token(ordinary),
                              "version": draft.pk, "confirm": "on"}).status_code == HTTPStatus.FORBIDDEN
    assert "Regeln zur Freigabe" not in editor.get(reverse("members:types")).content.decode()
    draft.refresh_from_db()
    assert draft.approved_at is None and type_admin.current_version(ordinary) is None


def test_policy_list_query_growth_and_future_rules(ordinary):
    actor, client = account("types-query", MANAGE)
    today = timezone.localdate()
    tomorrow = today + timedelta(days=1)
    assert client.post(detail(ordinary), rule_data(ordinary, valid_from=tomorrow.isoformat())).status_code == HTTPStatus.FOUND
    page = client.get(detail(ordinary))
    assert page.context["current"] is None
    assert page.context["current_flags"][1][1] is True
    assert page.context["rules"].initial["colony_reporting_required"] == "yes"
    assert len(page.context["scheduled"]) == 1
    url = reverse("members:types")
    with CaptureQueriesContext(connection) as small:
        assert client.get(url).status_code == HTTPStatus.OK
    for index in range(20):
        kind = MembershipType.objects.create(key=f"QUERY-{index}", name=f"Testtyp {index}")
        kind.versions.create(created_by=actor, valid_from=today, **{field: True for field, _ in type_admin.FLAGS})
    with CaptureQueriesContext(connection) as large:
        result = client.get(url)
    assert result.status_code == HTTPStatus.OK
    assert result.context["page"].paginator.count >= 20
    assert len(large) <= len(small) + 1


def test_immediate_policy_preserves_and_can_cancel_future_plan(ordinary):
    _, client = account("types-immediate", MANAGE)
    _, editor = account("types-cancel-denied", APPROVE)
    today = timezone.localdate()
    tomorrow = today + timedelta(days=1)
    url = detail(ordinary)
    assert client.post(url, rule_data(ordinary)).status_code == HTTPStatus.FOUND
    first = type_admin.current_version(ordinary)
    assert client.post(url, rule_data(ordinary,
                                       valid_from=tomorrow.isoformat(), voting_eligible="yes")).status_code == HTTPStatus.FOUND
    future = type_admin.latest(ordinary)
    page = client.get(url, {"edit": "rules"})
    assert "Geplante Regeln bleiben bestehen" in page.content.decode()
    assert client.post(url, rule_data(ordinary, colony_reporting_required="yes")).status_code == HTTPStatus.FOUND
    current = type_admin.current_version(ordinary)
    first.refresh_from_db()
    assert first.superseded and first.valid_until == today
    assert current.colony_reporting_required and current.valid_until == tomorrow
    assert approved_type_version(ordinary, tomorrow) == future
    cancel = {"action": "cancel_scheduled", "expected": type_admin.revision_token(ordinary),
              "version": future.pk, "reason": "Planung nicht mehr benötigt", "confirm": "on"}
    assert editor.post(url, cancel).status_code == HTTPStatus.FORBIDDEN
    assert client.post(url, {**cancel, "version": current.pk}).status_code == HTTPStatus.BAD_REQUEST
    assert client.post(url, {**cancel, "reason": ""}).status_code == HTTPStatus.BAD_REQUEST
    assert client.post(url, cancel).status_code == HTTPStatus.FOUND
    future.refresh_from_db()
    current.refresh_from_db()
    assert future.superseded and future.valid_until == future.valid_from
    assert future.voting_eligible is True and future.approved_at is not None
    assert current.valid_until is None
    assert approved_type_version(ordinary, tomorrow) == current
    assert not list(client.get(url).context["scheduled"])
    assert client.post(url, cancel).status_code == HTTPStatus.BAD_REQUEST
    event = MembershipTypeAudit.objects.get(membership_type=ordinary, action="cancel_scheduled")
    assert event.details["reason"] == cancel["reason"]
    assert event.details["before"]["valid_until"] is None


def test_same_day_save_retains_prior_day_and_historical_flags(ordinary):
    actor, editor = account("types-immediate-editor", MANAGE)
    today = timezone.localdate()
    yesterday = today - timedelta(days=1)
    historical = ordinary.versions.create(
        valid_from=yesterday, approved_at=timezone.now(), approved_by=actor,
        **{field: False for field, _ in type_admin.FLAGS},
    )
    url = detail(ordinary)
    assert editor.post(url, rule_data(ordinary, voting_eligible="yes")).status_code == HTTPStatus.FOUND
    first = type_admin.current_version(ordinary)
    assert editor.post(url, rule_data(ordinary, equipment_loans_eligible="yes")).status_code == HTTPStatus.FOUND
    first.refresh_from_db()
    historical.refresh_from_db()
    assert first.superseded and first.voting_eligible
    assert historical.valid_until == today and not historical.superseded
    assert approved_type_version(ordinary, yesterday) == historical
    assert type_admin.current_version(ordinary).equipment_loans_eligible

def test_overlapping_future_rule_rolls_back_without_audit_or_draft(ordinary):
    _, client = account("types-conflict", MANAGE)
    today = timezone.localdate()
    tomorrow = today + timedelta(days=1)
    later = tomorrow + timedelta(days=1)
    url = detail(ordinary)
    assert client.post(url, rule_data(ordinary, valid_from=tomorrow.isoformat())).status_code == HTTPStatus.FOUND
    before = (ordinary.versions.count(), ordinary.audit_events.count())
    assert client.post(url, rule_data(ordinary, valid_from=tomorrow.isoformat(),
                                      valid_until=later.isoformat())).status_code == HTTPStatus.BAD_REQUEST
    assert (ordinary.versions.count(), ordinary.audit_events.count()) == before
    assert approved_type_version(ordinary, tomorrow) is not None


def archive_url(kind):
    return reverse("members:type_archive", kwargs={"key": kind.key})


def archive_data(kind, **changes):
    return {"expected": type_admin.revision_token(kind), "confirm": "on", **changes}


def test_type_list_query_count_is_page_bounded(local_cms):
    actor, client = account("type-query-list", MANAGE)
    path = reverse("members:types")
    existing = MembershipType.objects.count()
    assert existing <= MAX_SEEDED_TYPES
    counts = []
    created = existing
    created_keys = []
    for total in TYPE_LIST_SCALE_COUNTS:
        additions = [MembershipType(key=f"QUERY-TYPE-{index:03d}", name=f"Query Type {index:03d}")
                     for index in range(created, total)]
        kinds = MembershipType.objects.bulk_create(additions)
        created_keys.extend(kind.key for kind in kinds)
        MembershipTypeVersion.objects.bulk_create([
            MembershipTypeVersion(membership_type=kind, valid_from=timezone.localdate(), created_by=actor)
            for kind in kinds
        ])
        created = total
        with CaptureQueriesContext(connection) as captured:
            response = client.get(path)
        assert response.status_code == HTTPStatus.OK
        assert response.context["page"].paginator.count == total
        assert len(response.context["page"]) == min(total, TYPE_LIST_PAGE_SIZE)
        counts.append(len(captured))
    # One page measured 63 queries; leave only bounded headroom for the shared portal shell.
    assert max(counts) <= TYPE_LIST_QUERY_BUDGET, counts
    assert counts[1] <= counts[0] + 2
    assert counts[2] <= counts[1] + 2

    archived_counts = []
    archived_so_far = 0
    for total in (*TYPE_LIST_SCALE_COUNTS[:2], len(created_keys)):
        MembershipType.objects.filter(key__in=created_keys[archived_so_far:total]).update(
            is_active=False, archived_at=timezone.now(),
        )
        archived_so_far = total
        with CaptureQueriesContext(connection) as captured:
            response = client.get(path, {"archived": "1"})
        assert response.status_code == HTTPStatus.OK
        assert response.context["page"].paginator.count == total
        assert len(response.context["page"]) == min(total, TYPE_LIST_PAGE_SIZE)
        archived_counts.append(len(captured))
    assert max(archived_counts) <= TYPE_LIST_QUERY_BUDGET, archived_counts
    assert archived_counts[1] <= archived_counts[0] + 2
    assert archived_counts[2] <= archived_counts[1] + 2


def test_archive_unused_type_preserves_rules_and_audit(local_cms):
    actor, client = account("types-archive", MANAGE)
    kind = MembershipType.objects.create(key="CUSTOM-ARCHIVE", name="Unbenutzter Typ")
    assert client.post(detail(kind), rule_data(kind)).status_code == HTTPStatus.FOUND
    assert client.post(detail(kind), rule_data(
        kind, valid_from=(timezone.localdate() + timedelta(days=1)).isoformat(),
    )).status_code == HTTPStatus.FOUND
    versions = list(kind.versions.order_by("pk").values())
    path, index = archive_url(kind), reverse("members:types")
    assert client.get(path).status_code == HTTPStatus.OK
    assert client.post(path, archive_data(kind, confirm="")).status_code == HTTPStatus.BAD_REQUEST
    assert client.post(path, archive_data(kind, expected=0)).status_code == HTTPStatus.BAD_REQUEST
    assert client.post(path, archive_data(kind)).status_code == HTTPStatus.FOUND
    kind.refresh_from_db()
    assert kind.archived_at is not None and not kind.is_active
    assert list(kind.versions.order_by("pk").values()) == versions
    event = kind.audit_events.get(action="archive")
    assert event.actor_id == actor.pk
    assert event.details["before"]["archived_at"] is None
    assert event.details["before"]["is_active"] is True
    assert event.details["after"]["is_active"] is False
    assert event.details["after"]["archived_at"] == kind.archived_at.isoformat()
    assert kind.pk not in [row["kind"].pk for row in client.get(index).context["rows"]]
    archived = client.get(index, {"archived": "1", "q": kind.name})
    assert [row["kind"].pk for row in archived.context["rows"]] == [kind.pk]
    assert not archived.context["can_create"]
    html = archived.content.decode()
    assert 'name="archived"' in html and 'value="1" selected' in html
    assert f'value="{kind.name}"' in html
    assert 'data-portal-icon="archive"' in html
    assert 'data-live-reset href="' + index + '"' in html
    empty = client.get(index, {"q": "nicht-vorhandener-typ"})
    assert "Keine passenden Typen" in empty.content.decode()
    assert 'class="portal-empty-state"' in empty.content.decode()
    response = client.get(detail(kind))
    assert response.status_code == HTTPStatus.OK and not response.context["can_manage"]
    assert "Mitgliedschaftstyp archiviert" in response.content.decode()
    assert client.post(detail(kind), metadata_data(kind)).status_code == HTTPStatus.FORBIDDEN
    assert client.post(detail(kind), rule_data(kind)).status_code == HTTPStatus.FORBIDDEN
    assert client.post(detail(kind), {"action": "cancel_scheduled"}).status_code == HTTPStatus.FORBIDDEN
    assert client.post(path, archive_data(kind)).status_code == HTTPStatus.FORBIDDEN
    assert client.post(reverse("members:type_create"), {"name": kind.name}).status_code == HTTPStatus.OK
    kind.refresh_from_db()
    assert not kind.is_active and kind.archived_at is not None


def test_archive_requires_permissions_csrf_and_no_domain_references(local_cms):
    actor, manager = account("types-archive-guard", MANAGE)
    _, approver = account("types-archive-approve", APPROVE)
    _, unverified = account("types-archive-no-mfa", MANAGE, verified=False)
    _, scoped = account("types-archive-scope", MANAGE, scope=("membership_types", "OTHER"))
    kind = MembershipType.objects.create(key="CUSTOM-ARCHIVE-MEMBER", name="Historisch verwendet")
    path = archive_url(kind)
    for client in (Client(), approver, unverified, scoped):
        assert client.get(path).status_code == HTTPStatus.FORBIDDEN
        assert client.post(path, archive_data(kind)).status_code == HTTPStatus.FORBIDDEN
    strict = Client(enforce_csrf_checks=True)
    strict.cookies = manager.cookies
    assert strict.post(path, archive_data(kind)).status_code == HTTPStatus.FORBIDDEN
    member = Member.objects.create(member_number="ARCHIVE-1", given_names="Test", family_name="Historie")
    today = timezone.localdate()
    Membership.objects.create(member=member, membership_type=kind, valid_from=today - timedelta(days=2),
                              valid_until=today - timedelta(days=1), recorded_by=actor)
    assert manager.post(path, archive_data(kind)).status_code == HTTPStatus.BAD_REQUEST
    kind.refresh_from_db()
    assert kind.is_active and kind.archived_at is None
    assert manager.post(detail(kind), metadata_data(kind, is_active="")).status_code == HTTPStatus.FOUND
    assert manager.post(detail(kind), metadata_data(kind)).status_code == HTTPStatus.FOUND

    application_kind = MembershipType.objects.create(key="CUSTOM-APP", name="Antragstyp")
    now = timezone.now()
    MembershipApplication.objects.create(
        given_names="Test", family_name="Antrag", email="archive@example.invalid",
        requested_type=application_kind, notice_version="test", created_at=now,
        expires_at=now + timedelta(days=1), verified_at=now, token_digest=None,
    )
    assert manager.post(archive_url(application_kind), archive_data(application_kind)).status_code == HTTPStatus.BAD_REQUEST

    fee_kind = MembershipType.objects.create(key="CUSTOM-FEE", name="Tariftyp")
    rate = FeeRate.objects.filter(membership_type__isnull=False).first()
    assert rate is not None
    rate.pk = None
    rate.membership_type = fee_kind
    rate.save(force_insert=True)
    assert manager.post(archive_url(fee_kind), archive_data(fee_kind)).status_code == HTTPStatus.BAD_REQUEST
    for referenced in (kind, application_kind, fee_kind):
        referenced.refresh_from_db()
        assert referenced.archived_at is None
        assert not referenced.audit_events.filter(action="archive").exists()
    rows = manager.get(reverse("members:types")).context["rows"]
    assert {row["kind"].pk for row in rows if row["archive_blocked"]} >= {
        kind.pk, application_kind.pk, fee_kind.pk,
    }
    grant = DirectPermissionGrant.objects.get(user=actor, permission=MANAGE)
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    assert manager.post(path, archive_data(kind)).status_code == HTTPStatus.FORBIDDEN
