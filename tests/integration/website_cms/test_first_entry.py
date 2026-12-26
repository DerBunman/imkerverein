from datetime import date

import pytest
from django.urls import reverse
from django.utils import timezone

from accounts.permissions import PermissionCode
from members.models import (
    ColonyCount,
    ColonyCountRevision,
    ColonyReportingYear,
    Membership,
    MembershipType,
)

from .helpers import account
from .test_own_profile import create_profile

# Fixture accounts use force_login; real authentication tests retain Argon2.
pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]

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


def test_backfill_preserves_later_type_change_and_allows_historical_reporting(local_cms):
    actor, manager = account("entry-history-manager", MANAGE, LIFECYCLE)
    _, member, _ = create_profile("entry-history-member")
    today = timezone.localdate()
    day = date(today.year - 3, 1, 1)
    initial = member.memberships.get()
    status = member.status_periods.get()
    ordinary = MembershipType.objects.get(key="ORDINARY")
    passive = MembershipType.objects.get(key="PASSIVE")
    initial.membership_type = passive
    initial.valid_until = initial.valid_from
    initial.superseded = True
    initial.save(update_fields=["membership_type", "valid_until", "superseded"])
    current = Membership.objects.create(member=member, membership_type=ordinary,
                                        valid_from=initial.valid_from, recorded_by=actor)
    year = ColonyReportingYear.objects.create(year=day.year, reference_date=day, opens_on=day,
                                              closes_on=day, recorded_by=actor)
    report_url = reverse("member_admin:colony_member", args=[member.pk]) + f"?jahr={year.pk}"
    before = manager.get(report_url)
    assert not before.context["member_at_reference"]
    assert "Keine berechtigende Mitgliedschaft am Stichtag dokumentiert" in before.content.decode()
    payload = form_data(manager, member, first_entry_date=day.isoformat(), adjust_periods="on")
    assert manager.post(entry_url(member), payload).status_code == 400
    payload["historical_type"] = ordinary.pk
    assert manager.post(entry_url(member), payload).status_code == 302
    current.refresh_from_db()
    initial.refresh_from_db()
    status.refresh_from_db()
    assert current.valid_from == today and initial.superseded
    assert status.valid_from == today
    historical = member.memberships.get(valid_from=day)
    assert historical.membership_type == ordinary and historical.valid_until == today
    assert member.status_periods.get(valid_from=day).valid_until == today
    assert manager.get(report_url).context["report_form"] is not None
    assert manager.post(
        report_url,
        {"count": 5, "expected": 0, "reason": "Altmeldung", "late_report_exception": "on"},
    ).status_code == 302
    event = member.changes.get(action="first_entry_corrected")
    assert event.details["period_changes"]["historical_membership"]["from"] == day.isoformat()


def test_historical_type_choices_use_member_type_names(local_cms):
    _, manager = account("entry-type-labels", MANAGE, LIFECYCLE)
    _, member, _ = create_profile("entry-type-label-member")
    response = manager.get(entry_url(member))
    assert response.status_code == 200
    field = response.context["form"].fields["historical_type"]
    for kind in field.queryset:
        assert field.label_from_instance(kind) == kind.name
    assert b"MembershipType object" not in response.content
