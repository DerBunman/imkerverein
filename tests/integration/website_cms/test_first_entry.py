from datetime import date

import pytest
from django.urls import reverse
from django.utils import timezone

from accounts.permissions import PermissionCode
from members.models import ColonyCount, ColonyCountRevision, ColonyReportingYear, MemberChange

from .helpers import account
from .test_own_profile import create_profile

pytestmark = pytest.mark.django_db

MANAGE = PermissionCode.MEMBERS_MANAGE
LIFECYCLE = PermissionCode.MEMBER_LIFECYCLE_MANAGE


def entry_url(member):
    return reverse("member_admin:first_entry", args=[member.pk])


def form_data(client, member, **changes):
    page = client.get(entry_url(member))
    assert page.status_code == 200
    return {"expected": page.context["form"].initial["expected"],
            "reason": "Historische Mitgliederliste", "confirm": "on", **changes}


def test_first_entry_year_and_exact_date_are_audited(local_cms):
    actor, manager = account("entry-manager", MANAGE)
    _, member, _ = create_profile("entry-member")
    today = timezone.localdate()
    year = today.year - 8
    detail = reverse("member_admin:detail", args=[member.pk])
    assert entry_url(member).encode() in manager.get(detail).content
    payload = form_data(manager, member, first_entry_year=year)
    assert manager.post(entry_url(member), payload).status_code == 302
    member.refresh_from_db()
    assert member.first_entry_year == year and member.first_entry_date is None
    assert member.memberships.get().valid_from == today
    assert member.status_periods.get().valid_from == today
    assert manager.post(entry_url(member), payload).status_code == 400
    day = date(year, 5, 12)
    assert manager.post(entry_url(member), form_data(manager, member, first_entry_date=day.isoformat())).status_code == 302
    member.refresh_from_db()
    assert member.first_entry_date == day and member.first_entry_year == year
    events = member.changes.filter(action="first_entry_corrected").order_by("pk")
    assert events.count() == 2
    event = events.last()
    assert event.actor_id == actor.pk
    assert event.details["changes"]["first_entry_date"] == {"before": None, "after": day.isoformat()}
    assert event.details["reason"] == "Historische Mitgliederliste"
    assert "Ersteintritt korrigiert" in manager.get(detail).content.decode()
    assert manager.post(entry_url(member), form_data(manager, member, first_entry_date=day.isoformat(),
                        first_entry_year=year + 1)).status_code == 400


def test_first_entry_authority_and_explicit_initial_period_correction(local_cms):
    _, member, _ = create_profile("entry-period-member")
    _, other, _ = create_profile("entry-period-other")
    _, readonly = account("entry-readonly", PermissionCode.MEMBERS_READ)
    _, manager = account("entry-period-manager", MANAGE)
    actor, scoped = account("entry-period-scoped", MANAGE, LIFECYCLE, scope=("members", str(member.pk)))
    assert readonly.get(entry_url(member)).status_code == 403
    assert scoped.get(entry_url(other)).status_code == 404
    today = timezone.localdate()
    day = date(today.year - 3, 1, 1)
    payload = form_data(manager, member, first_entry_date=day.isoformat(), adjust_periods="on")
    assert manager.post(entry_url(member), payload).status_code == 403
    payload = form_data(scoped, member, first_entry_date=day.isoformat(), adjust_periods="on")
    assert scoped.post(entry_url(member), payload).status_code == 302
    member.refresh_from_db()
    assert member.memberships.get().valid_from == day
    assert member.status_periods.get().valid_from == day
    event = member.changes.get(action="first_entry_corrected")
    assert event.details["period_changes"]["membership_start"]["before"] == today.isoformat()
    assert event.details["period_changes"]["status_start"]["after"] == day.isoformat()
    year = ColonyReportingYear.objects.create(year=day.year, reference_date=day, opens_on=day,
                                              closes_on=day, recorded_by=actor)
    report = ColonyCount.objects.create(member=member, reporting_year=year)
    report.current_revision = ColonyCountRevision.objects.create(
        report=report, number=1, count=3, reference_date=day, author=actor,
    )
    report.save(update_fields=["current_revision"])
    later = date(day.year + 1, 1, 1)
    payload = form_data(scoped, member, first_entry_date=later.isoformat(), adjust_periods="on")
    assert scoped.post(entry_url(member), payload).status_code == 400
    member.refresh_from_db()
    assert member.first_entry_date == day and member.memberships.get().valid_from == day
