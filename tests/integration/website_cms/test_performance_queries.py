"""Deterministic query-growth regression for the member list."""
from datetime import timedelta

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts import mfa, policy
from accounts.models import DirectPermissionGrant, Role, RoleAssignment, RolePermission, User
from accounts.permissions import PermissionCode
from members import audit_history, lifecycle, member_admin, member_invites, type_admin
from members.models import Member, Membership, MembershipStatusPeriod, MembershipType
from members.selectors import membership_snapshot, membership_snapshots
from website import cms, portal

from .helpers import account
from .performance_fixtures import seed_members, seed_news

# Fixture accounts use force_login; real authentication tests retain Argon2.
pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]


def add_members(actor, start, stop):
    kind = MembershipType.objects.get(key="ORDINARY")
    day = timezone.localdate() - timedelta(days=1)
    members = Member.objects.bulk_create([
        Member(member_number=f"QUERY-{i}", given_names=f"Demo {i:03d}", family_name="Biene",
               person_kind="adult", contact_email=f"query-{i}@example.invalid")
        for i in range(start, stop)
    ])
    Membership.objects.bulk_create([
        Membership(member=member, membership_type=kind, valid_from=day, recorded_by=actor)
        for member in members
    ])
    MembershipStatusPeriod.objects.bulk_create([
        MembershipStatusPeriod(member=member, status="active", valid_from=day, recorded_by=actor)
        for member in members
    ])
    return members


def test_member_list_queries_do_not_grow_per_row(local_cms):
    actor, client = account("query-admin", PermissionCode.MEMBERS_MANAGE,
                            PermissionCode.MEMBER_ACCOUNTS_READ, PermissionCode.MEMBER_INVITATIONS_SEND)
    add_members(actor, 0, 5)
    url = reverse("member_admin:index")
    with CaptureQueriesContext(connection) as small:
        assert client.get(url).status_code == 200
    add_members(actor, 5, 25)
    with CaptureQueriesContext(connection) as large:
        assert client.get(url).status_code == 200
    assert len(large) <= len(small) + 4, (len(small), len(large))
    add_members(actor, 25, 100)
    with CaptureQueriesContext(connection) as full:
        assert client.get(url).status_code == 200
    assert len(full) <= len(large) + 4, (len(large), len(full))


def test_batch_account_state_matches_fresh_state(local_cms):
    actor, _ = account("query-state")
    members = add_members(actor, 0, 4)
    members[1].contact_email = members[0].contact_email
    members[1].save(update_fields=["contact_email"])
    members[2].contact_email = ""
    members[2].save(update_fields=["contact_email"])
    members[3].person_kind = "minor"
    members[3].save(update_fields=["person_kind"])
    day = timezone.localdate()
    snapshots = membership_snapshots(members, day)
    for member in members:
        assert snapshots[member.pk] == membership_snapshot(member, day)
    states = member_invites.list_states(members, snapshots)
    assert states == {member.pk: member_invites.state(member) for member in members}


def test_member_list_account_projection_preserves_object_scopes(local_cms):
    actor, client = account("query-scoped-admin", PermissionCode.MEMBERS_READ)
    first, second, third = add_members(actor, 0, 3)
    grant = DirectPermissionGrant.objects.create(
        user=actor, permission=PermissionCode.MEMBER_ACCOUNTS_READ,
        scope_resource="members", scope_id=str(first.pk),
    )
    DirectPermissionGrant.objects.create(
        user=actor, permission=PermissionCode.MEMBER_ACCOUNTS_READ,
        scope_resource="members", scope_id=str(second.pk),
    )
    for member in (first, third):
        DirectPermissionGrant.objects.create(
            user=actor, permission=PermissionCode.MEMBER_INVITATIONS_SEND,
            scope_resource="members", scope_id=str(member.pk),
        )
    url = reverse("member_admin:index")
    response = client.get(url, {"q": "QUERY-"})
    assert response.status_code == 200
    rows = {row.pk: row for row in response.context["page_obj"]}
    assert (rows[first.pk].can_read_account, rows[first.pk].can_invite) == (True, True)
    assert (rows[second.pk].can_read_account, rows[second.pk].can_invite) == (True, False)
    assert (rows[third.pk].can_read_account, rows[third.pk].can_invite) == (False, False)
    assert rows[third.pk].account_state is None
    for row in rows.values():
        assert row.can_read_account == member_admin.allowed(response.wsgi_request, row, member_admin.ACCOUNT_READ)
        assert row.can_invite == member_admin.can_invite(response.wsgi_request, row)
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    response = client.get(url, {"q": "QUERY-"})
    row = next(row for row in response.context["page_obj"] if row.pk == first.pk)
    assert not row.can_read_account and not row.can_invite and row.account_state is None


def test_scope_batch_matches_fresh_checks_and_reduces_queries(local_cms):
    read, edit, publish = (PermissionCode.CONTENT_READ_INTERNAL, PermissionCode.CONTENT_EDIT,
                           PermissionCode.CONTENT_PUBLISH)
    actor, client = account("batch-policy", read)
    role = Role.objects.create(name="Batch editor")
    RolePermission.objects.create(role=role, permission=edit)
    RolePermission.objects.create(role=role, permission=publish)
    assignment = RoleAssignment.objects.create(
        user=actor, role=role, scope_resource="content", scope_id="home",
    )
    request = client.get(reverse("accounts:home")).wsgi_request
    context = policy.AccessContext(user_id=actor.pk, active_membership=True,
                                   resource="content", object_allowed=True)
    codes = (read, edit, publish, PermissionCode.MEMBERS_READ, "unknown")
    with CaptureQueriesContext(connection) as individual:
        expected = {code: policy.object_scopes_request(request, code, context=context) for code in codes}
    with CaptureQueriesContext(connection) as batch:
        actual = policy.object_scopes_batch_request(request, codes, context=context)
    assert actual == expected == {
        read: None, edit: frozenset({"home"}), publish: frozenset({"home"}),
        PermissionCode.MEMBERS_READ: frozenset(), "unknown": frozenset(),
    }
    assert len(batch) < len(individual), (len(batch), len(individual))
    assignment.revoked_at = timezone.now()
    assignment.save(update_fields=["revoked_at"])
    assert policy.object_scopes_batch_request(request, codes, context=context)[edit] == frozenset()
    assignment.revoked_at = None
    assignment.save(update_fields=["revoked_at"])
    assert policy.object_scopes_batch_request(request, codes, context=context)[edit] == frozenset({"home"})
    User.objects.filter(pk=actor.pk).update(mfa_epoch=actor.mfa_epoch + 1)
    assert all(value == frozenset() for value in
               policy.object_scopes_batch_request(request, codes, context=context).values())
    request.session.pop(mfa.MARKER, None)
    assert all(value == frozenset() for value in
               policy.object_scopes_batch_request(request, codes, context=context).values())


def test_privileged_scope_batch_does_not_mix_role_codes_or_scopes(local_cms):
    read, manage, account_read = (PermissionCode.MEMBERS_READ, PermissionCode.MEMBERS_MANAGE,
                                  PermissionCode.MEMBER_ACCOUNTS_READ)
    actor, client = account("batch-role-scopes")
    first, second = add_members(actor, 0, 2)
    reader = Role.objects.create(name="Scoped reader")
    RolePermission.objects.create(role=reader, permission=read)
    RolePermission.objects.create(role=reader, permission=PermissionCode.CONTENT_EDIT)
    manager = Role.objects.create(name="Scoped manager")
    RolePermission.objects.create(role=manager, permission=manage)
    RoleAssignment.objects.create(user=actor, role=reader, scope_resource="members", scope_id=str(first.pk))
    RoleAssignment.objects.create(user=actor, role=manager, scope_resource="members", scope_id=str(second.pk))
    RoleAssignment.objects.create(user=actor, role=manager, automatic_member_role=True)
    RoleAssignment.objects.create(user=actor, role=reader, scope_resource="content", scope_id="home")
    grant = DirectPermissionGrant.objects.create(user=actor, permission=account_read)
    request = client.get(reverse("accounts:home")).wsgi_request
    context = member_admin.context(actor)
    codes = (read, manage, account_read)
    expected = {read: frozenset({str(first.pk)}), manage: frozenset({str(second.pk)}), account_read: None}
    assert policy.object_scopes_batch_request(request, codes, context=context) == expected
    assert {code: policy.object_scopes_request(request, code, context=context) for code in codes} == expected
    manager.is_active = False
    manager.save(update_fields=["is_active"])
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    assert policy.object_scopes_batch_request(request, codes, context=context) == {
        read: frozenset({str(first.pk)}), manage: frozenset(), account_read: frozenset(),
    }


@pytest.mark.parametrize("codes", [
    (), (PermissionCode.WEBSITE_MANAGE_THEME,), (PermissionCode.WEBSITE_PUBLISH_THEME,),
    (PermissionCode.WEBSITE_MANAGE_THEME, PermissionCode.WEBSITE_PUBLISH_THEME),
])
def test_theme_navigation_projection_matches_object_policy(local_cms, codes):
    actor, client = account("theme-projection", *codes, scope=("website", "theme"))
    request = client.get(reverse("accounts:home")).wsgi_request
    def expected():
        return {
            "theme": any(cms.authorized(request, "theme", publish=publish) for publish in (False, True)),
            "identity": cms.can_manage_identity(request),
        }
    assert cms.theme_navigation_permissions(request) == expected()
    DirectPermissionGrant.objects.filter(user=actor).update(revoked_at=timezone.now())
    assert cms.theme_navigation_permissions(request) == expected() == {"theme": False, "identity": False}


def test_member_detail_action_projection_matches_fresh_object_policy(local_cms):
    actor, client = account("detail-projection", PermissionCode.MEMBERS_READ)
    first, second = add_members(actor, 0, 2)
    for code in (PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBER_ACCOUNTS_READ,
                 PermissionCode.MEMBER_INVITATIONS_SEND, PermissionCode.MEMBER_LIFECYCLE_MANAGE):
        DirectPermissionGrant.objects.create(
            user=actor, permission=code, scope_resource="members", scope_id=str(first.pk),
        )
    for member, allowed in ((first, True), (second, False)):
        response = client.get(reverse("member_admin:detail", kwargs={"key": member.pk}))
        assert response.status_code == 200
        assert response.context["can_invite"] == member_admin.can_invite(response.wsgi_request, member) == allowed
        assert response.context["can_manage_lifecycle"] == lifecycle.can_manage(response.wsgi_request, member) == allowed
    DirectPermissionGrant.objects.filter(user=actor, permission=PermissionCode.MEMBER_INVITATIONS_SEND).update(
        revoked_at=timezone.now(),
    )
    assert member_admin.detail_action_flags(response.wsgi_request, first)["can_invite"] is False


def test_collection_navigation_matches_registered_policies_and_revocation(local_cms):
    contact, applications, member_import = (PermissionCode.WEBSITE_MANAGE_CONTACT,
                                            PermissionCode.MEMBERS_APPLICATIONS,
                                            PermissionCode.MEMBERS_IMPORT)
    actor, client = account("navigation-collections", contact)
    role = Role.objects.create(name="Navigation collection")
    RolePermission.objects.create(role=role, permission=applications)
    RolePermission.objects.create(role=role, permission=member_import)
    assignment = RoleAssignment.objects.create(user=actor, role=role)
    RoleAssignment.objects.create(user=actor, role=role, automatic_member_role=True)
    DirectPermissionGrant.objects.create(user=actor, permission=member_import,
                                         scope_resource="members", scope_id="not-global")
    request = client.get(reverse("accounts:home")).wsgi_request
    keys = ("contact-settings", "member-applications", "member-import")
    assert policy.local_collection_navigation_permissions(
        request, (contact, applications, member_import, PermissionCode.MEMBERS_READ),
    ) == {contact, applications, member_import}
    for key in keys:
        assert portal.navigation_permissions(request)[key] == portal.NAVIGATION[key].allowed(request)
    assignment.revoked_at = timezone.now()
    assignment.save(update_fields=["revoked_at"])
    assert policy.local_collection_navigation_permissions(request, (contact, applications, member_import)) == {contact}
    projected = portal.navigation_permissions(request)
    assert {key: projected[key] for key in keys} == dict.fromkeys(keys, False) | {"contact-settings": True}
    User.objects.filter(pk=actor.pk).update(mfa_epoch=actor.mfa_epoch + 1)
    assert not policy.local_collection_navigation_permissions(request, (contact, applications, member_import))


@pytest.mark.parametrize(("code", "scope"), [
    (PermissionCode.CONTENT_EDIT, ("content", "news")),
    (PermissionCode.CONTENT_PUBLISH, ("content", "home")),
    (PermissionCode.CONTENT_EDIT, ("content", "internal-downloads")),
    (PermissionCode.CONTENT_READ_INTERNAL, ("content", "home")),
    (PermissionCode.CONTENT_READ_BOARD, ("content", "news-000000000000000000000001")),
])
def test_content_navigation_projection_matches_registered_policies(local_cms, code, scope):
    _, client = account("navigation-content", code, scope=scope)
    request = client.get(reverse("accounts:home")).wsgi_request
    projected = cms.content_navigation_permissions(request)
    assert projected == {key: portal.NAVIGATION[key].allowed(request) for key in ("news", "pages")}


@pytest.mark.parametrize("verified", [True, False])
def test_local_object_scope_projection_preserves_adapter_guards(local_cms, verified):
    read, manage, internal = (PermissionCode.MEMBERS_READ, PermissionCode.MEMBERS_MANAGE,
                              PermissionCode.CONTENT_READ_INTERNAL)
    actor, client = account("local-projection", read, manage, internal, verified=verified)
    request = client.get(reverse("accounts:home")).wsgi_request
    codes = (read, manage)
    with CaptureQueriesContext(connection) as individual:
        expected = {code: member_admin.scopes(request, code) for code in codes}
    with CaptureQueriesContext(connection) as batch:
        actual = member_admin.scopes_many(request, *codes)
    assert actual == expected
    assert actual == dict.fromkeys(codes, None if verified else frozenset())
    if verified:
        assert len(batch) < len(individual), (len(batch), len(individual))
    type_codes = (type_admin.MANAGE, PermissionCode.MEMBERSHIP_TYPES_APPROVE)
    assert type_admin.scopes_many(request, *type_codes) == {
        code: type_admin.scopes(request, code) for code in type_codes
    }
    assert policy.local_object_scopes_batch_request(
        request, (internal,), resource="content",
    ) == {internal: None if verified else frozenset()}
    request.method = "POST"
    assert policy.local_object_scopes_batch_request(
        request, codes, resource="members", require_mfa=True,
    ) == dict.fromkeys(codes, frozenset())
    request.method = "GET"
    User.objects.filter(pk=actor.pk).update(is_active=False)
    assert member_admin.scopes_many(request, *codes) == dict.fromkeys(codes, frozenset())


def test_privileged_read_projections_without_mfa_marker_do_not_query(local_cms):
    code = PermissionCode.MEMBERS_READ
    _, client = account("no-marker-projection", code)
    request = client.get(reverse("accounts:home")).wsgi_request
    marker = request.session.pop(mfa.MARKER)
    with CaptureQueriesContext(connection) as captured:
        assert member_admin.scopes_many(request, code) == {code: frozenset()}
        assert not policy.local_collection_navigation_permissions(
            request, (PermissionCode.MEMBERS_APPLICATIONS,),
        )
        assert not portal.can_manage_roles(request)
    assert not len(captured)
    request.session[mfa.MARKER] = marker
    assert member_admin.scopes_many(request, code) == {code: None}


def test_member_list_admission_button_matches_current_policy(local_cms):
    actor, client = account("list-admission", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBERS_APPLICATIONS)
    url = reverse("member_admin:index")
    response = client.get(url)
    assert response.status_code == 200
    assert response.context["can_admit_manually"] is member_admin.can_decide(response.wsgi_request) is True
    DirectPermissionGrant.objects.filter(user=actor, permission=PermissionCode.MEMBERS_APPLICATIONS).update(
        revoked_at=timezone.now(),
    )
    response = client.get(url)
    assert response.status_code == 200
    assert response.context["can_admit_manually"] is member_admin.can_decide(response.wsgi_request) is False


def test_local_scope_projection_rechecks_bound_membership_on_same_request(local_cms):
    code = PermissionCode.MEMBERS_READ
    actor, client = account("local-bound-projection", code)
    member = Member.objects.create(member_number="LOCAL-BOUND", given_names="Demo",
                                   family_name="Biene", user=actor)
    request = client.get(reverse("accounts:home")).wsgi_request
    assert member_admin.scopes_many(request, code) == {code: frozenset()}
    today = timezone.localdate()
    status = MembershipStatusPeriod.objects.create(
        member=member, status="active", valid_from=today, recorded_by=actor,
    )
    assert member_admin.scopes_many(request, code) == {code: frozenset()}
    Membership.objects.create(member=member, membership_type=MembershipType.objects.get(key="ORDINARY"),
                              valid_from=today, recorded_by=actor)
    assert member_admin.scopes_many(request, code) == {code: None}
    status.status = "ended"
    status.save(update_fields=["status"])
    assert member_admin.scopes_many(request, code) == {code: frozenset()}


def test_representative_route_query_budgets(local_cms):
    """Deterministic SQL limits, separate from optional wall-clock benchmarks."""
    actor, client = account(
        "query-budgets", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBERS_READ,
        PermissionCode.MEMBER_ACCOUNTS_READ, PermissionCode.MEMBER_INVITATIONS_SEND,
        PermissionCode.CONTENT_EDIT, PermissionCode.CONTENT_PUBLISH,
        PermissionCode.CONTENT_READ_INTERNAL, PermissionCode.CONTENT_READ_BOARD,
    )
    members = seed_members(actor, 25)
    seed_news(actor, 50)
    public = Client()
    cases = (
        (public, reverse("website:home"), 20),
        (public, reverse("website:news_list"), 12),
        (client, reverse("accounts:home"), 75),
        (client, reverse("website:news_admin"), 75),
        (client, reverse("member_admin:index"), 90),
        (client, reverse("member_admin:detail", kwargs={"key": members[0].pk}), 120),
    )
    for browser, url, budget in cases:
        with CaptureQueriesContext(connection) as captured:
            response = browser.get(url)
        assert response.status_code == 200
        assert len(captured) <= budget, (url, len(captured), budget)


def test_detail_audit_actor_projection_preserves_privacy(local_cms):
    viewer, client = account("audit-viewer")
    first, second = add_members(viewer, 0, 2)
    visible_user = User.objects.create_user("visible-actor@example.invalid")
    hidden_user = User.objects.create_user("hidden-actor@example.invalid")
    first.user, second.user = visible_user, hidden_user
    first.save(update_fields=["user"])
    second.save(update_fields=["user"])
    grant = DirectPermissionGrant.objects.create(
        user=viewer, permission=PermissionCode.MEMBERS_READ, scope_resource="members", scope_id=str(first.pk),
    )
    request = client.get(reverse("accounts:home")).wsgi_request
    actors = {visible_user.pk: visible_user, hidden_user.pk: hidden_user}
    scopes = member_admin.detail_display_scopes(request)
    labels = audit_history.actor_labels(request, actors, display_scopes=scopes)
    assert labels == audit_history.actor_labels(request, actors) == {
        visible_user.pk: first.display_name, hidden_user.pk: f"Konto #{hidden_user.pk}",
    }
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    scopes = member_admin.detail_display_scopes(request)
    assert audit_history.actor_labels(request, actors, display_scopes=scopes) == {
        user_id: f"Konto #{user_id}" for user_id in actors
    }
    request.method = "POST"
    # An earlier GET projection must never be accepted on the POST path.
    assert audit_history.actor_labels(request, actors, display_scopes={
        member_admin.READ: None, member_admin.MANAGE: None,
    }) == {user_id: f"Konto #{user_id}" for user_id in actors}


def test_content_navigation_groups_board_reader_scope_without_extra_queries(local_cms):
    code = PermissionCode.CONTENT_READ_BOARD
    key = "news-000000000000000000000001"
    actor, client = account("board-menu-projection", code, scope=("content", key))
    request = client.get(reverse("accounts:home")).wsgi_request
    # Start a new projection for this rendering test, without the dashboard's
    # already populated CMS list cache.
    request._cms_scope_cache = {}
    cms.content_navigation_permissions(request)
    with CaptureQueriesContext(connection) as captured:
        assert portal.NAVIGATION["internal"].allowed(request)
        assert cms.permission_scopes(request, code) == frozenset({key})
    assert not len(captured)
    DirectPermissionGrant.objects.filter(user=actor, permission=code).update(revoked_at=timezone.now())
    fresh = client.get(reverse("accounts:home")).wsgi_request
    assert not portal.NAVIGATION["internal"].allowed(fresh)


def test_content_scope_batch_matches_fresh_checks(local_cms):
    read = PermissionCode.CONTENT_READ_INTERNAL
    board = PermissionCode.CONTENT_READ_BOARD
    actor, client = account("ordinary-content-batch", read)
    role = Role.objects.create(name="Scoped board news")
    RolePermission.objects.create(role=role, permission=board)
    RolePermission.objects.create(role=role, permission=PermissionCode.CONTENT_EDIT)
    assignment = RoleAssignment.objects.create(
        user=actor, role=role, scope_resource="content", scope_id="news-000000000000000000000001",
    )
    request = client.get(reverse("accounts:home")).wsgi_request
    context = policy.AccessContext(
        user_id=actor.pk, active_membership=True, resource="content", object_allowed=True,
    )
    codes = (read, board, PermissionCode.CONTENT_EDIT)
    with CaptureQueriesContext(connection) as individual:
        expected = {code: policy.object_scopes_request(request, code, context=context) for code in codes}
    with CaptureQueriesContext(connection) as batch:
        actual = policy.object_scopes_batch_request(request, codes, context=context)
    assert actual == expected
    assert actual[read] is None
    assert actual[board] == frozenset({"news-000000000000000000000001"})
    assert len(batch) < len(individual)
    assignment.revoked_at = timezone.now()
    assignment.save(update_fields=["revoked_at"])
    assert policy.object_scopes_batch_request(request, codes, context=context)[board] == frozenset()
