"""Deterministic query-growth regression for the member list."""
from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.permissions import PermissionCode
from members import member_invites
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
