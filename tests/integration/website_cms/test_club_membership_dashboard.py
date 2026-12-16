from datetime import timedelta

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from members.models import Member, Membership, MembershipStatusPeriod, MembershipType
from members.selectors import club_membership_summary

from .helpers import account
from .performance_fixtures import seed_members
from .test_own_profile import create_profile

# Fixture accounts use force_login; real authentication tests retain Argon2.
pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]


def test_membership_dashboard_counts_effective_types_and_offline_members(local_cms):
    actor, reader, client = create_profile("club-membership-reader")
    today = timezone.localdate()
    yesterday = today - timedelta(days=1)
    tomorrow = today + timedelta(days=1)
    ordinary = MembershipType.objects.get(key="ORDINARY")
    passive = MembershipType.objects.get(key="PASSIVE")
    custom = MembershipType.objects.create(key="CUSTOM", name="Synthetischer Mitgliedstyp")
    baseline = club_membership_summary(today)
    for index, (kind, status, start, archived) in enumerate((
        (passive, "active", yesterday, False),
        (custom, "active", today, False),
        (ordinary, "ended", yesterday, False),
        (ordinary, "active", yesterday, True),
        (ordinary, "active", tomorrow, False),
        (ordinary, "suspended", yesterday, False),
    )):
        member = Member.objects.create(
            member_number=f"SUMMARY-{index}", given_names="Demo", family_name="Geheim",
            archived_at=timezone.now() if archived else None,
        )
        Membership.objects.create(member=member, membership_type=kind, valid_from=start, recorded_by=actor)
        MembershipStatusPeriod.objects.create(member=member, status=status, valid_from=start, recorded_by=actor)
    # A previous type must not also count when the current assignment starts.
    reader.memberships.update(valid_from=today)
    Membership.objects.create(
        member=reader, membership_type=passive, valid_from=yesterday, valid_until=today, recorded_by=actor,
    )
    url = reverse("accounts:home")
    page = client.get(url)
    assert page.status_code == 200
    summary = next(section.membership_summary for section in page.context["dashboard_sections"]
                   if section.membership_summary is not None)
    before = {row["name"]: row["count"] for row in baseline["types"]}
    after = {row["name"]: row["count"] for row in summary["types"]}
    assert summary["total"] == baseline["total"] + 2
    assert after[ordinary.name] == before[ordinary.name]
    assert after[passive.name] == before[passive.name] + 1
    assert after[custom.name] == 1
    assert sum(after.values()) == summary["total"]
    assert b'id="club-memberships"' in page.content
    assert b"SUMMARY-" not in page.content and b"Geheim" not in page.content
    assert b'id="club-memberships"' not in Client().get(reverse("website:home")).content
    _, unbound = account("club-membership-unbound")
    assert b'id="club-memberships"' not in unbound.get(url).content
    reader.status_periods.update(status="suspended")
    assert b'id="club-memberships"' not in client.get(url).content


def test_membership_dashboard_query_budget_is_independent_of_member_count(local_cms):
    actor, _, client = create_profile("club-membership-query-reader")
    url = reverse("accounts:home")
    with CaptureQueriesContext(connection) as small:
        assert client.get(url).status_code == 200
    seed_members(actor, 100)
    with CaptureQueriesContext(connection) as large:
        assert client.get(url).status_code == 200
    assert len(large) == len(small) <= 75
    with CaptureQueriesContext(connection) as aggregate:
        club_membership_summary(timezone.localdate())
    assert len(aggregate) == 1
