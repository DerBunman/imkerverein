"""Deterministic query-growth regression for the member list."""
from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import DirectPermissionGrant
from accounts.permissions import PermissionCode
from members import member_admin, member_invites
from members.models import Member, Membership, MembershipStatusPeriod, MembershipType
from members.selectors import membership_snapshot, membership_snapshots

from .helpers import account

pytestmark = pytest.mark.django_db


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
