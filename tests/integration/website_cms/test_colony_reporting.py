from datetime import date, timedelta

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import DirectPermissionGrant
from accounts.permissions import PermissionCode
from fees.models import AnnualAssessment, AnnualSelection, FeeItem
from members.models import (
    ColonyCount,
    ColonyCountRevision,
    ColonyReportingYear,
    Member,
    MemberChange,
    Membership,
    MembershipStatusPeriod,
    MembershipType,
    MembershipTypeVersion,
)

from .helpers import account
from .test_fee_approval import complete_schedule
from .test_own_profile import create_profile

# Fixture accounts use force_login; real authentication tests retain Argon2.
pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]

READ = PermissionCode.PROFILE_READ_OWN


@pytest.fixture(autouse=True)
def fixed_colony_clock(monkeypatch):
    """Keep normal self-reporting cases inside the open deadline before 30.09."""
    day = date(2026, 6, 1)
    monkeypatch.setattr(timezone, "localdate", lambda *args, **kwargs: day)


EDIT = PermissionCode.PROFILE_EDIT_OWN
MANAGE = PermissionCode.MEMBERS_MANAGE


def campaign(actor, day):
    return ColonyReportingYear.objects.create(
        year=day.year, reference_date=day, opens_on=day, closes_on=day + timedelta(days=14),
        recorded_by=actor,
    )


def require_reports(actor, member, day):
    kind = member.memberships.get().membership_type
    MembershipTypeVersion.objects.create(
        membership_type=kind, valid_from=day, approved_at=timezone.now(), approved_by=actor,
        colony_reporting_required=True,
    )


def own_path(year):
    return reverse("accounts:colonies") + f"?jahr={year.pk}"


def data(count, expected=0, reason="", **extra):
    return {"count": count, "expected": expected, "reason": reason,
            "late_report_exception": "on", **extra}


def test_own_zero_report_revision_history_and_task(local_cms):
    actor, member, client = create_profile("colony-owner", READ, EDIT)
    _, other, stranger = create_profile("colony-other", READ, EDIT)
    day = timezone.localdate()
    year = campaign(actor, day)
    require_reports(actor, member, day)
    # A configured future year must not hide the currently actionable year.
    future = day.replace(year=day.year + 1, month=1, day=1)
    campaign(actor, future)
    path = own_path(year)
    home = reverse("accounts:home")
    page = client.get(home)
    assert page.context["colony_task_count"] == 1
    tasks = {item.title: item for section in page.context["dashboard_sections"]
             if section.title == "Offene Aufgaben" for item in section.items}
    assert tasks["Völkermeldung"].task_count == 1
    assert tasks["Völkermeldung"].url == reverse("accounts:colonies")
    navigation = {group["key"]: group["items"] for group in page.context["portal_groups"]}
    own_link = next(item for item in navigation["member"] if item["url"] == reverse("accounts:colonies"))
    assert own_link["task_count"] == 1
    assert "club" not in navigation
    assert client.get(reverse("accounts:colonies")).context["year"].pk == year.pk
    assert client.post(path, data(-1)).status_code == 400
    assert not ColonyCount.objects.exists()
    assert client.post(path, data(0, member=other.pk, reason="Synthetische Nullmeldung")).status_code == 302
    report = ColonyCount.objects.get(member=member, reporting_year=year)
    first = report.current_revision
    assert first.count == 0 and first.number == 1
    assert first.author_id == actor.pk and first.reference_date == day
    assert not ColonyCount.objects.filter(member=other).exists()
    assert client.get(home).context["colony_task_count"] == 0
    assert client.post(path, data(4, first.pk)).status_code == 400
    assert client.post(path, data(4, first.pk, "Korrektur")).status_code == 302
    report.refresh_from_db()
    first.refresh_from_db()
    assert first.count == 0
    assert report.current_revision.count == 4 and report.current_revision.number == 2
    assert client.post(path, data(8, first.pk, "Veralteter Stand")).status_code == 400
    assert client.post(path, data(4, report.current_revision_id)).status_code == 302
    assert ColonyCountRevision.objects.filter(report=report).count() == 2
    assert MemberChange.objects.filter(member=member, action="colony_report").count() == 2
    assert stranger.get(path, {"jahr": year.pk, "member": member.pk}).context["current"] is None
    strict = Client(enforce_csrf_checks=True)
    strict.force_login(actor)
    assert strict.post(path, data(5, report.current_revision_id, "Test")).status_code == 403
    DirectPermissionGrant.objects.filter(user=actor, permission=EDIT).update(revoked_at=timezone.now())
    assert client.post(path, data(5, report.current_revision_id, "Test")).status_code == 403


def test_admin_offline_scope_and_late_recording(local_cms):
    actor, manager = account("colony-manager", MANAGE)
    _, online, client = create_profile("colony-late", READ, EDIT)
    day = timezone.localdate()
    # Use a fixed previous year so the deadline is unambiguously closed.
    reference = day.replace(year=day.year - 1, month=12, day=1)
    for period in (online.memberships, online.status_periods):
        period.update(valid_from=reference)
    offline = Member.objects.create(member_number="IV-colony-offline", given_names="Demo", family_name="Biene")
    kind = MembershipType.objects.get(key="ORDINARY")
    Membership.objects.create(member=offline, membership_type=kind, valid_from=reference, recorded_by=actor)
    MembershipStatusPeriod.objects.create(member=offline, status="active", valid_from=reference, recorded_by=actor)
    require_reports(actor, offline, reference)
    index = reverse("member_admin:colony_index")
    assert manager.post(index, {"year": reference.year, "reference_date": reference.isoformat(),
                                "opens_on": reference.isoformat(), "closes_on": reference.isoformat()}).status_code == 302
    year = ColonyReportingYear.objects.get(pk=reference.year)
    own_page = client.get(own_path(year))
    assert own_page.context["report_form"] is None
    assert "Eigene Bearbeitung ist nur in der offenen Frist möglich".encode() in own_page.content
    assert client.get(reverse("accounts:home")).context["colony_task_count"] == 1
    page = manager.get(index, {"jahr": year.pk})
    assert page.status_code == 200
    assert page.context["stats"]["total"] is None
    assert page.context["stats"]["missing_required"] == 2
    home = manager.get(reverse("accounts:home"))
    tasks = {item.title: item for section in home.context["dashboard_sections"]
             if section.title == "Offene Aufgaben" for item in section.items}
    assert tasks["Überfällige Völkermeldungen"].task_count == 2
    assert tasks["Überfällige Völkermeldungen"].url == index + "?status=ueberfaellig"
    assert manager.get(index, {"status": "ueberfaellig"}).context["year"].pk == year.pk
    member_path = reverse("member_admin:colony_member", args=[offline.pk]) + f"?jahr={year.pk}"
    _, scoped = account("colony-scoped", MANAGE, scope=("members", str(online.pk)))
    assert scoped.get(member_path).status_code == 404
    assert scoped.post(member_path, data(99, reason="Nicht erlaubt")).status_code == 404
    assert scoped.get(index, {"jahr": year.pk}).context["stats"]["missing_required"] == 1
    assert scoped.post(index, {"year": day.year}).status_code == 403
    assert manager.post(member_path, data(0)).status_code == 400
    assert manager.post(member_path, data(0, reason="Papiermeldung")).status_code == 302
    report = ColonyCount.objects.get(member=offline)
    assert report.current_revision.count == 0 and report.current_revision.author_id == actor.pk
    assert offline.user_id is None
    stats = manager.get(index, {"jahr": year.pk}).context["stats"]
    assert stats["total"] == 0 and stats["reported"] == 1 and stats["missing_required"] == 1
    missing = manager.get(index, {"jahr": year.pk, "status": "fehlend"})
    assert [item.pk for item in missing.context["page_obj"]] == [online.pk]
    assert client.post(own_path(year), data(0, reason="Synthetische Mitgliedsmeldung")).status_code == 403
    assert not ColonyCount.objects.filter(member=online).exists()
    online_path = reverse("member_admin:colony_member", args=[online.pk]) + f"?jahr={year.pk}"
    assert manager.post(online_path, data(0, reason="Nachmeldung Verwaltung")).status_code == 302
    assert ColonyCount.objects.filter(member=online).exists()
    home = manager.get(reverse("accounts:home"))
    assert not any(item.title == "Überfällige Völkermeldungen"
                   for section in home.context["dashboard_sections"] for item in section.items)


def test_unconfirmed_policy_does_not_create_task_and_queries_are_bounded(local_cms):
    actor, member, client = create_profile("colony-unknown", READ, EDIT)
    MembershipType.objects.filter(key="ORDINARY").update(colony_reporting_default=None)
    day = timezone.localdate()
    year = campaign(actor, day)
    home = reverse("accounts:home")
    page = client.get(home)
    assert page.context["colony_task_count"] == 0
    info = next(section for section in page.context["dashboard_sections"] if section.title == "Völkermeldungen")
    assert info.items[0].status == "Meldepflicht ungeklärt"
    assert info.items[0].url == own_path(year)
    assert client.get(own_path(year)).context["reporting_rule"] is None
    assert client.post(own_path(year), data(7, reason="Synthetische Mitgliedsmeldung")).status_code == 302
    assert not any(section.title == "Völkermeldungen" for section in client.get(home).context["dashboard_sections"])
    _, manager = account("colony-query-manager", MANAGE)
    index = reverse("member_admin:colony_index") + f"?jahr={year.pk}"

    def measure():
        with CaptureQueriesContext(connection) as queries:
            response = manager.get(index)
        assert response.status_code == 200
        return len(queries)

    baseline = measure()
    kind = member.memberships.get().membership_type
    for i in range(20):
        obj = Member.objects.create(member_number=f"IV-colony-q-{i}", given_names="Demo", family_name="Biene")
        Membership.objects.create(member=obj, membership_type=kind, valid_from=day, recorded_by=actor)
        MembershipStatusPeriod.objects.create(member=obj, status="active", valid_from=day, recorded_by=actor)
    assert measure() <= baseline + 1


def test_colony_navigation_follows_ordinary_role_and_explicit_optional_policy(local_cms):
    from accounts.models import Role, RoleAssignment, RolePermission

    actor, member, client = create_profile("colony-ordinary-role")
    role = Role.objects.create(name="Mitglied – Völkermeldung")
    RolePermission.objects.bulk_create([RolePermission(role=role, permission=code) for code in (READ, EDIT)])
    RoleAssignment.objects.create(user=actor, role=role)
    day = timezone.localdate()
    year = campaign(actor, day)
    kind = member.memberships.get().membership_type
    MembershipTypeVersion.objects.create(
        membership_type=kind, valid_from=day, approved_at=timezone.now(), approved_by=actor,
        colony_reporting_required=False,
    )
    home = reverse("accounts:home")
    page = client.get(home)
    assert page.context["colony_task_count"] == 0
    assert not any(section.title == "Völkermeldungen" for section in page.context["dashboard_sections"])
    assert any(item["url"] == reverse("accounts:colonies") for group in page.context["portal_groups"]
               if group["key"] == "member" for item in group["items"])
    report = client.get(own_path(year))
    assert report.context["reporting_rule"] is False
    assert report.context["report_form"] is not None
    assert client.get(reverse("member_admin:colony_index")).status_code == 403
    assert client.post(own_path(year), data(0, reason="Synthetische Mitgliedsmeldung")).status_code == 302
    RolePermission.objects.filter(role=role, permission=READ).delete()
    page = client.get(home)
    assert not any(item["url"] == reverse("accounts:colonies") for group in page.context["portal_groups"]
                   for item in group["items"])
    assert client.get(own_path(year)).status_code == 403


def test_seeded_reporting_defaults_and_expired_self_reporting_blocked(local_cms):
    assert dict(MembershipType.objects.filter(key__in=["ORDINARY", "PASSIVE", "HONORARY", "HONORARY_NO_BEES"]).values_list(
        "key", "colony_reporting_default",
    )) == {"ORDINARY": True, "PASSIVE": False, "HONORARY": True, "HONORARY_NO_BEES": False}
    actor, member, client = create_profile("colony-overdue", READ, EDIT)
    day = timezone.localdate().replace(month=1, day=1)
    if day == timezone.localdate():
        day = day.replace(year=day.year - 1)
    member.memberships.update(valid_from=day)
    member.status_periods.update(valid_from=day)
    year = ColonyReportingYear.objects.create(
        year=day.year, reference_date=day, opens_on=day, closes_on=day, recorded_by=actor,
    )
    home = reverse("accounts:home")
    assert client.get(home).context["colony_task_count"] == 1
    page = client.get(own_path(year))
    assert page.status_code == 200
    assert page.context["report_form"] is None
    assert "Eigene Bearbeitung ist nur in der offenen Frist möglich".encode() in page.content
    assert client.post(
        own_path(year),
        data(0, reason="Synthetische Mitgliedsmeldung", late_report_exception="on"),
    ).status_code == 403
    assert not ColonyCount.objects.exists()
    assert client.get(home).context["colony_task_count"] == 1


def test_year_edit_preserves_reports_audits_changes_and_checks_scope(local_cms):
    from members.models import ColonyYearChange

    actor, manager = account("colony-year-manager", MANAGE)
    _, member, client = create_profile("colony-year-member", READ, EDIT)
    day = timezone.localdate()
    year = campaign(actor, day)
    path = reverse("member_admin:colony_year_edit", args=[year.pk])
    deadline = day + timedelta(days=30)
    payload = {"expected": 0, "reference_date": day.isoformat(), "opens_on": day.isoformat(),
               "closes_on": deadline.isoformat(), "notify_on_creation": "on", "reminder_days": 5,
               "reason": "Frist verlängert"}
    _, scoped = account("colony-year-scoped", MANAGE, scope=("members", str(member.pk)))
    assert scoped.get(path).status_code == 403
    assert scoped.post(path, payload).status_code == 403
    assert client.post(path, payload).status_code == 403
    assert manager.get(path).status_code == 200
    assert manager.post(path, {**payload, "reason": ""}).status_code == 400
    assert manager.post(path, payload).status_code == 302
    change = ColonyYearChange.objects.get(reporting_year=year)
    year.refresh_from_db()
    assert change.actor == actor and change.reason == "Frist verlängert"
    assert change.before["reminder_days"] == 7 and change.after["reminder_days"] == 5
    assert year.closes_on == deadline
    assert manager.post(path, payload).status_code == 400
    assert client.post(own_path(year), data(0, reason="Synthetische Mitgliedsmeldung")).status_code == 302
    report = ColonyCount.objects.get(member=member, reporting_year=year)
    assert manager.get(path).context["form"].fields["reference_date"].disabled
    assert manager.post(path, {**payload, "expected": change.pk,
                               "reference_date": (day + timedelta(days=1)).isoformat()}).status_code == 400
    assert manager.post(path, {**payload, "expected": change.pk,
                               "closes_on": (deadline + timedelta(days=1)).isoformat()}).status_code == 302
    report.refresh_from_db()
    assert report.current_revision.count == 0
    assert report.current_revision.reference_date == day
    assert ColonyYearChange.objects.filter(reporting_year=year).count() == 2


def test_overview_explains_approved_rule_override(local_cms):
    actor, member, _ = create_profile("colony-override", READ, EDIT)
    _, manager = account("colony-override-manager", MANAGE)
    day = timezone.localdate()
    year = campaign(actor, day)
    kind = member.memberships.get().membership_type
    kind.colony_reporting_default = True
    kind.save(update_fields=["colony_reporting_default"])
    MembershipTypeVersion.objects.create(
        membership_type=kind, valid_from=day, approved_at=timezone.now(), approved_by=actor,
        colony_reporting_required=False,
    )
    response = manager.get(reverse("member_admin:colony_index"), {"jahr": year.pk})
    stats = response.context["stats"]
    assert stats["member_count"] == 1 and stats["required"] == 0
    assert stats["optional"] == 1 and stats["unconfirmed"] == 0
    assert "Meldepflicht prüfen" in response.content.decode()
    assert manager.get(reverse("member_admin:colony_index"),
                       {"jahr": year.pk, "status": "freiwillig"}).context["page_obj"].paginator.count == 1


def test_member_and_club_colony_history_keep_gaps_and_scope(local_cms):
    from members.colony_history import annual_history, club_history

    actor, manager = account("colony-history-manager", MANAGE)
    _, member, client = create_profile("colony-history-member", READ, EDIT)
    _, other, _ = create_profile("colony-history-other", READ)
    today = timezone.localdate()
    for person in (member, other):
        for period in (person.memberships, person.status_periods):
            period.update(valid_from=today.replace(year=today.year - 3, month=1, day=1))
    url = reverse("member_admin:detail", args=[member.pk])
    empty = manager.get(url)
    assert empty.status_code == 200 and empty.context["colony_history"]["latest"] is None
    years = {
        offset: campaign(actor, today.replace(year=today.year + offset, month=1, day=1))
        for offset in (-3, -2, -1, 0)
    }
    report_url = reverse("member_admin:colony_member", args=[member.pk])
    for offset, count in ((-3, 5), (-1, 0), (0, 7)):
        path = report_url + f"?jahr={years[offset].pk}"
        assert manager.post(path, data(count, reason="Testmeldung")).status_code == 302
    current = ColonyCount.objects.get(member=member, reporting_year=years[0])
    assert manager.post(report_url + f"?jahr={years[0].pk}",
                        data(9, expected=current.current_revision_id, reason="Korrektur")).status_code == 302
    other_report = ColonyCount.objects.create(member=other, reporting_year=years[0])
    other_report.current_revision = ColonyCountRevision.objects.create(
        report=other_report, number=1, count=11, reference_date=years[0].reference_date, author=actor,
    )
    other_report.save(update_fields=["current_revision"])
    response = manager.get(url)
    history = response.context["colony_history"]
    assert [row["count"] for row in history["rows"]] == [5, None, 0, 9]
    assert history["latest"]["current_revision__count"] == 9
    assert history["current"]["count"] == 9 and history["change"] == 9
    assert history["previous"]["count"] == 0 and history["change_percent"] is None
    assert len(history["chart"]["segments"]) == 2
    assert [segment["gap"] for segment in history["chart"]["segments"]] == [True, False]
    assert history["chart"]["points"][1]["value"] is None
    assert b'member-colony-line--gap' in response.content
    assert history["chart"]["points"][2]["y"] == 132
    assert "Völkerbestand und Entwicklung" in response.content.decode()
    with CaptureQueriesContext(connection) as individual_queries:
        annual_history(member, today)
    with CaptureQueriesContext(connection) as aggregate_queries:
        aggregate = club_history(today)
    assert len(individual_queries) == len(aggregate_queries) == 2
    assert [row["count"] for row in aggregate["rows"]] == [5, None, 0, 20]
    assert [row["reporters"] for row in aggregate["rows"]] == [1, 0, 1, 2]
    index = reverse("member_admin:colony_index")
    board = manager.get(index, {"jahr": years[0].pk})
    assert board.context["club_history"]["current"]["count"] == board.context["stats"]["total"] == 20
    assert not board.context["club_history_scoped"]
    _, scoped = account("colony-history-scoped", PermissionCode.MEMBERS_READ, scope=("members", str(other.pk)))
    assert scoped.get(url).status_code == 404
    scoped_board = scoped.get(index, {"jahr": years[0].pk})
    assert scoped_board.context["club_history_scoped"]
    assert scoped_board.context["club_history"]["current"]["count"] == 11
    home = client.get(reverse("accounts:home"))
    section = next(item for item in home.context["dashboard_sections"] if item.colony_history is not None)
    assert section.colony_history["current"]["count"] == 20
    assert section.colony_history["current"]["reporters"] == 2
    assert "Völkerbestand des Vereins" in home.content.decode()
    assert not any(item.colony_history for item in manager.get(reverse("accounts:home")).context["dashboard_sections"])


def test_club_history_query_count_and_no_missing_as_zero(local_cms):
    from members.colony_history import club_history

    actor, _ = account("club-history-query", MANAGE)
    today = timezone.localdate()
    with CaptureQueriesContext(connection) as empty:
        history = club_history(today)
    assert history["current"]["count"] is None and history["current"]["reporters"] is None
    for offset in range(10):
        campaign(actor, today.replace(year=today.year - offset, month=1, day=1))
    with CaptureQueriesContext(connection) as full:
        history = club_history(today)
    assert len(history["rows"]) == 10 and history["chart"] is None
    assert history["current"]["count"] is None and history["current"]["reporters"] == 0
    assert len(full) == len(empty) == 2


def test_colony_dashboard_aggregate_is_for_active_members_not_public(local_cms):
    actor, manager = account("club-history-visibility-manager", MANAGE)
    _, member, _ = create_profile("club-history-visibility-reporter", READ)
    _, ordinary, client = create_profile("club-history-visibility-reader")
    today = timezone.localdate()
    previous = today.replace(year=today.year - 1, month=1, day=1)
    for period in (member.memberships, member.status_periods):
        period.update(valid_from=previous)
    old = campaign(actor, previous)
    current = campaign(actor, today)
    for year, count in ((old, 4), (current, 6)):
        path = reverse("member_admin:colony_member", args=[member.pk]) + f"?jahr={year.pk}"
        assert manager.post(path, data(count, reason="Synthetische Jahresmeldung")).status_code == 302
    home = reverse("accounts:home")
    page = client.get(home)
    history = next(section.colony_history for section in page.context["dashboard_sections"] if section.colony_history)
    assert history["previous"]["count"] == 4 and history["current"]["count"] == 6
    assert history["change"] == 2 and history["change_percent"] == 50.0
    assert "Gemeldete Völker je Jahr" in page.content.decode()
    assert member.member_number.encode() not in page.content
    assert b'id="club-colonies"' not in Client().get(reverse("website:home")).content
    ordinary.status_periods.update(status="suspended")
    assert b'id="club-colonies"' not in client.get(home).content


def test_board_reporting_progress_uses_confirmed_required_members(local_cms):
    actor, manager = account("club-progress-manager", MANAGE)
    _, first, _ = create_profile("club-progress-first", READ)
    _, second, _ = create_profile("club-progress-second", READ)
    today = timezone.localdate()
    year = campaign(actor, today)
    require_reports(actor, first, today)
    path = reverse("member_admin:colony_member", args=[first.pk]) + f"?jahr={year.pk}"
    assert manager.post(path, data(0, reason="Nullmeldung")).status_code == 302
    index = reverse("member_admin:colony_index")
    page = manager.get(index, {"jahr": year.pk})
    assert page.context["stats"]["reported_required"] == 1
    assert page.context["stats"]["required"] == 2
    assert b'<progress class="colony-report-progress" value="1" max="2"' in page.content
    assert "50 %" in page.content.decode()
    pending = manager.get(index, {"jahr": year.pk, "status": "fehlend"})
    assert [member.pk for member in pending.context["page_obj"]] == [second.pk]


def test_colony_chart_connects_only_real_points_across_missing_years():
    from members.colony_history import chart_geometry

    rows = [{"year": year, "count": count} for year, count in (
        (2022, None), (2023, 44), (2024, None), (2025, None), (2026, 29), (2027, 0), (2028, None),
    )]
    chart = chart_geometry(rows)
    assert [segment["gap"] for segment in chart["segments"]] == [True, False]
    first, second = chart["segments"]
    assert first["x1"] == chart["points"][1]["x"]
    assert first["x2"] == chart["points"][4]["x"]
    assert second["x2"] == chart["points"][5]["x"]
    assert second["y2"] == 132
    assert all(point["y"] is None for point in chart["points"] if point["value"] is None)
    assert chart_geometry([{"year": 2026, "count": None}]) is None
    assert chart_geometry([{"year": 2026, "count": 0}])["segments"] == []


def test_annual_live_preview_uses_unsaved_count_and_options_without_writing(local_cms):
    actor, member, client = create_profile("annual-live-preview", READ, EDIT)
    schedule = complete_schedule(actor)
    schedule.approved_at = timezone.now()
    schedule.approved_by = actor
    schedule.save(update_fields=["approved_at", "approved_by"])
    day = schedule.reporting_date
    today = timezone.localdate()
    member.memberships.update(valid_from=min(day, today))
    member.status_periods.update(valid_from=min(day, today))
    year = ColonyReportingYear.objects.create(
        year=day.year, reference_date=day, opens_on=min(day, today),
        closes_on=max(day, today) + timedelta(days=14), recorded_by=actor,
    )
    path = own_path(year)
    page = client.get(path)
    assert page.status_code == 200
    assert page.context["integrated"]
    assert page.context["annual"]["total"] is None
    payload = data(18, expected_selection=0, schedule_id=schedule.pk)
    header = {"X-Fee-Preview": "1"}
    live = client.post(path, payload, headers=header)
    assert live.status_code == 200
    assert live.headers["X-Fee-Preview"] == "1"
    assert live.context["annual"]["total"] == "76,96 €"
    assert "<html" not in live.content.decode()
    option = FeeItem.objects.get(key="IGV_EXTRA_450")
    selected = client.post(path, payload | {"options": [option.pk]}, headers=header)
    assert selected.status_code == 200
    assert selected.context["annual"]["total"] == "81,46 €"
    manual = client.post(path, payload | {"action": "preview"})
    assert manual.status_code == 200
    assert manual.context["annual"]["total"] == "76,96 €"
    assert not ColonyCount.objects.filter(member=member).exists()
    assert not AnnualSelection.objects.filter(member=member).exists()
    assert not AnnualAssessment.objects.filter(member=member).exists()
