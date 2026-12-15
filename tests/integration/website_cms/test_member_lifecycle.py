from datetime import date, timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from accounts.models import DirectPermissionGrant, User
from accounts.permissions import PermissionCode
from members import lifecycle
from members.models import Member, Membership, MembershipStatusPeriod, MembershipType

from .helpers import account

pytestmark = pytest.mark.django_db


def create_member(actor, *, user=None):
    today = timezone.localdate()
    member = Member.objects.create(member_number="IV-LIFE", given_names="Demo", family_name="Biene", user=user)
    Membership.objects.create(member=member, membership_type=MembershipType.objects.get(key="ORDINARY"),
                              valid_from=today - timedelta(days=30), recorded_by=actor)
    MembershipStatusPeriod.objects.create(member=member, status="active",
                                          valid_from=today - timedelta(days=30), recorded_by=actor)
    return member


def payload(member, **kwargs):
    return {"expected": lifecycle.revision(member), "reference": "Synthetischer Nachweis", "confirm": "on", **kwargs}


def test_resignation_cutoff():
    assert lifecycle.resignation_boundary(date(2026, 9, 30)) == date(2027, 1, 1)
    assert lifecycle.resignation_boundary(date(2026, 10, 1)) == date(2028, 1, 1)


def test_lifecycle_end_and_rejoin(local_cms):
    actor, manager = account("lifecycle-manager", PermissionCode.MEMBERS_MANAGE)
    user = User.objects.create_user("ended-member@example.invalid", password="Synthetic life test 42!")
    member = create_member(actor, user=user)
    grant = DirectPermissionGrant.objects.create(user=user, permission=PermissionCode.DOWNLOADS_READ_INTERNAL)
    path = reverse("member_admin:lifecycle", kwargs={"key": member.pk})
    _, reader = account("lifecycle-reader", PermissionCode.MEMBERS_READ)
    today = timezone.localdate()
    values = payload(member, kind="exclude", effective_date=(today - timedelta(days=1)).isoformat())
    assert reader.post(path, values).status_code == 403
    assert manager.post(path, values).status_code == 302
    assert member.status_periods.order_by("-valid_from").first().status == "excluded"
    grant.refresh_from_db()
    user.refresh_from_db()
    assert grant.revoked_at is not None
    assert user.mfa_epoch == 1 and user.is_active
    assert member.lifecycle_events.get(kind="exclude").processed_at is not None
    assert manager.post(path, values).status_code == 400
    assert manager.post(path, payload(member, kind="rejoin", effective_date=today.isoformat(),
                                      membership_type=MembershipType.objects.get(key="PASSIVE").pk)).status_code == 302
    assert member.status_periods.order_by("-valid_from").first().status == "active"
    assert member.memberships.order_by("-valid_from").first().membership_type.key == "PASSIVE"
    grant.refresh_from_db()
    assert grant.revoked_at is not None
