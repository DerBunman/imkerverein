import re
from datetime import date, timedelta

import pytest
from django.db import connection
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.permissions import PermissionCode
from members import lifecycle, reentry_history
from members.models import (
    Member,
    MemberChange,
    MemberLifecycleEvent,
    Membership,
    MembershipStatusPeriod,
    MembershipType,
)

from .helpers import account

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]

_CSRF_FIELD = re.compile(rb'<input\b[^>]*\bname="csrfmiddlewaretoken"[^>]*>')


def without_csrf_tokens(content):
    """Remove random CSRF values before asserting on short years or hidden values."""
    return _CSRF_FIELD.sub(b"", content)


def request_for(user, client):
    request = RequestFactory().post("/")
    request.user = user
    request.session = client.session
    return request


def make_rejoined_member(manager, manager_client, *, rejoin_date, number):
    """Create a documented prior membership, exclusion and re-entry through lifecycle."""
    start = rejoin_date - timedelta(days=900)
    end = rejoin_date - timedelta(days=30)
    member = Member.objects.create(
        member_number=number, given_names="Demo", family_name=number,
        first_entry_date=start, first_entry_year=start.year,
    )
    kind = MembershipType.objects.get(key="ORDINARY")
    Membership.objects.create(member=member, membership_type=kind, valid_from=start, recorded_by=manager)
    MembershipStatusPeriod.objects.create(member=member, status="active", valid_from=start, recorded_by=manager)
    request = request_for(manager, manager_client)
    lifecycle.apply(request, member.pk, {
        "expected": lifecycle.revision(member), "kind": "exclude", "effective_date": end,
        "reference": "Synthetischer Ausschluss", "confirm": True,
    })
    lifecycle.apply(request, member.pk, {
        "expected": lifecycle.revision(member), "kind": "rejoin", "effective_date": rejoin_date,
        "membership_type": kind, "reference": "Synthetische Wiederaufnahme", "confirm": True,
        "late_entry_exception": True, "late_entry_reason": "Synthetische Ausnahme",
    })
    return member


def test_reentry_history_window_boundary_and_permanent_history(local_cms):
    manager, manager_client = account(
        "reentry-helper", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBER_LIFECYCLE_MANAGE,
    )
    rejoin_date = date(2020, 5, 10)
    member = make_rejoined_member(manager, manager_client, rejoin_date=rejoin_date, number="IV-reentry")
    event = MemberLifecycleEvent.objects.get(member=member, kind="rejoin")
    assert event.effective_date == rejoin_date
    previous = member.memberships.filter(valid_until__isnull=False).get()
    last_day = previous.valid_until - timedelta(days=1)
    within = reentry_history.reentry_history(member, rejoin_date)
    assert within["visible"] is True
    assert within["visible_until"] == date(2030, 5, 10)
    assert within["periods"] == [{
        "from": previous.valid_from, "last_day": last_day, "type_name": previous.membership_type.name,
    }]
    day_before = date(2030, 5, 9)
    assert reentry_history.reentry_history(member, day_before)["visible"] is True
    hidden = reentry_history.reentry_history(member, date(2030, 5, 10))
    assert hidden["visible"] is False and hidden["periods"] == ()
    assert reentry_history.reentry_history(member, date(2030, 5, 11))["periods"] == ()
    assert reentry_history.add_years(date(2020, 2, 29), 10) == date(2030, 2, 28)
    # Displaying expires, but the stored history and events stay intact.
    assert member.memberships.count() == 2
    assert member.status_periods.filter(status="excluded").exists()
    assert member.lifecycle_events.filter(kind="rejoin").exists()


def test_reentry_history_displayed_in_admin_detail_and_own_profile(local_cms):
    manager, manager_client = account(
        "reentry-display", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBER_LIFECYCLE_MANAGE,
    )
    today = timezone.localdate()
    current = make_rejoined_member(
        manager, manager_client, rejoin_date=today - timedelta(days=30), number="IV-reentry-current",
    )
    expired = make_rejoined_member(
        manager, manager_client, rejoin_date=today - timedelta(days=365 * 11 + 5),
        number="IV-reentry-expired",
    )
    previous = current.memberships.filter(valid_until__isnull=False).get()
    last_day = previous.valid_until - timedelta(days=1)
    detail = reverse("member_admin:detail", kwargs={"key": current.pk})
    page = manager_client.get(detail)
    assert page.status_code == 200
    assert page.context["reentry_history"]["visible"] is True
    assert b'id="member-reentry-history"' in page.content
    assert "Frühere Mitgliedschaftszeiträume".encode() in page.content
    label = f"Mitglied von {previous.valid_from.strftime('%d.%m.%Y')} bis {last_day.strftime('%d.%m.%Y')}"
    assert label.encode() in page.content
    expired_page = manager_client.get(reverse("member_admin:detail", kwargs={"key": expired.pk}))
    assert expired_page.status_code == 200
    assert expired_page.context["reentry_history"]["visible"] is False
    assert b'id="member-reentry-history"' not in expired_page.content
    assert "Frühere Mitgliedschaftszeiträume".encode() not in expired_page.content
    assert expired.memberships.filter(valid_until__isnull=False).exists()
    # The own member profile uses the same helper and hides expired periods too.
    user, own_client = account("reentry-own", PermissionCode.PROFILE_READ_OWN, PermissionCode.PROFILE_EDIT_OWN)
    current.user = user
    current.save(update_fields=["user"])
    own_page = own_client.get(reverse("accounts:profile"))
    assert own_page.status_code == 200
    assert "Frühere Mitgliedschaftszeiträume".encode() in own_page.content
    assert label.encode() in own_page.content
    current.user = None
    current.save(update_fields=["user"])
    expired.user = user
    expired.save(update_fields=["user"])
    own_expired = own_client.get(reverse("accounts:profile"))
    assert own_expired.status_code == 200
    assert "Frühere Mitgliedschaftszeiträume".encode() not in own_expired.content


def make_type_changed_rejoined_member(manager, manager_client, *, rejoin_date, number):
    start = rejoin_date - timedelta(days=1200)
    changed = rejoin_date - timedelta(days=700)
    end = rejoin_date - timedelta(days=40)
    member = Member.objects.create(
        member_number=number, given_names="Demo", family_name=number,
        first_entry_date=start, first_entry_year=start.year,
    )
    ordinary = MembershipType.objects.get(key="ORDINARY")
    passive = MembershipType.objects.get(key="PASSIVE")
    Membership.objects.create(member=member, membership_type=ordinary, valid_from=start, recorded_by=manager)
    MembershipStatusPeriod.objects.create(member=member, status="active", valid_from=start, recorded_by=manager)
    request = request_for(manager, manager_client)
    lifecycle.apply(request, member.pk, {
        "expected": lifecycle.revision(member), "kind": "type_change", "effective_date": changed,
        "membership_type": passive, "reference": "Synthetischer Typwechsel", "confirm": True,
    })
    lifecycle.apply(request, member.pk, {
        "expected": lifecycle.revision(member), "kind": "exclude", "effective_date": end,
        "reference": "Synthetischer Ausschluss", "confirm": True,
    })
    lifecycle.apply(request, member.pk, {
        "expected": lifecycle.revision(member), "kind": "rejoin", "effective_date": rejoin_date,
        "membership_type": ordinary, "reference": "Synthetische Wiederaufnahme", "confirm": True,
        "late_entry_exception": True, "late_entry_reason": "Synthetische Ausnahme",
    })
    return member, start, end, ordinary, passive


def test_reentry_history_merges_type_changes_but_keeps_real_exit_periods(local_cms):
    manager, manager_client = account(
        "reentry-types", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBER_LIFECYCLE_MANAGE,
    )
    rejoin_date = date(2020, 5, 10)
    member, start, end, ordinary, passive = make_type_changed_rejoined_member(
        manager, manager_client, rejoin_date=rejoin_date, number="IV-reentry-types",
    )
    history = reentry_history.reentry_history(member, rejoin_date)
    assert history["visible"] is True
    assert history["periods"] == [{
        "from": start,
        "last_day": end - timedelta(days=1),
        "type_name": f"{ordinary.name} → {passive.name}",
    }]
    # Actual membership exit and re-entry with a later re-entry remain separate,
    # even when the exit and re-entry fall on the same day.
    request = request_for(manager, manager_client)
    later_rejoin = rejoin_date + timedelta(days=200)
    second_end = later_rejoin
    lifecycle.apply(request, member.pk, {
        "expected": lifecycle.revision(member), "kind": "exclude", "effective_date": second_end,
        "reference": "Synthetischer Ausschluss", "confirm": True,
    })
    lifecycle.apply(request, member.pk, {
        "expected": lifecycle.revision(member), "kind": "rejoin", "effective_date": later_rejoin,
        "membership_type": ordinary, "reference": "Synthetische Wiederaufnahme", "confirm": True,
        "late_entry_exception": True, "late_entry_reason": "Synthetische Ausnahme",
    })
    separated = reentry_history.reentry_history(member, later_rejoin)
    assert separated["periods"] == [
        {"from": start, "last_day": end - timedelta(days=1),
         "type_name": f"{ordinary.name} → {passive.name}"},
        {"from": rejoin_date, "last_day": second_end - timedelta(days=1),
         "type_name": ordinary.name},
    ]


def test_reentry_type_change_window_hidden_in_profile_and_admin_detail_with_audit(local_cms):
    manager, manager_client = account(
        "reentry-types-views", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBER_LIFECYCLE_MANAGE,
    )
    today = timezone.localdate()
    current, current_start, current_end, ordinary, passive = make_type_changed_rejoined_member(
        manager, manager_client, rejoin_date=today - timedelta(days=30),
        number="IV-reentry-types-current",
    )
    expired_rejoin = reentry_history.add_years(today, -11)
    expired, expired_start, expired_end, _, _ = make_type_changed_rejoined_member(
        manager, manager_client, rejoin_date=expired_rejoin,
        number="IV-reentry-types-expired",
    )
    expired_changed = expired_rejoin - timedelta(days=700)
    expected_type = f"{ordinary.name} → {passive.name}"
    current_history = reentry_history.reentry_history(current, today)
    assert current_history["periods"] == [{
        "from": current_start, "last_day": current_end - timedelta(days=1),
        "type_name": expected_type,
    }]
    detail = manager_client.get(reverse("member_admin:detail", kwargs={"key": current.pk}))
    assert detail.status_code == 200
    assert "Mitglied von {} bis {}".format(
        current_start.strftime("%d.%m.%Y"), (current_end - timedelta(days=1)).strftime("%d.%m.%Y"),
    ).encode() in detail.content
    _, reader_client = account("reentry-types-reader", PermissionCode.MEMBERS_READ)
    reader_current = reader_client.get(reverse("member_admin:detail", kwargs={"key": current.pk}))
    assert reader_current.status_code == 200
    assert "Mitglied von {} bis {}".format(
        current_start.strftime("%d.%m.%Y"), (current_end - timedelta(days=1)).strftime("%d.%m.%Y"),
    ).encode() in reader_current.content
    user, own_client = account("reentry-types-own", PermissionCode.PROFILE_READ_OWN, PermissionCode.PROFILE_EDIT_OWN)
    current.user = user
    current.save(update_fields=["user"])
    own = own_client.get(reverse("accounts:profile"))
    assert own.status_code == 200
    assert current_start.strftime("%d.%m.%Y").encode() in own.content
    assert "Mitglied von {}".format(current_start.strftime("%d.%m.%Y")).encode() in own.content
    current.user = None
    current.save(update_fields=["user"])

    detail_url = reverse("member_admin:detail", kwargs={"key": expired.pk})
    archive_url = reverse("member_admin:history_archive", kwargs={"key": expired.pk})
    reader_expired = reader_client.get(detail_url)
    assert reader_expired.status_code == 200
    assert reader_expired.context["reentry_history"]["visible"] is False
    assert reader_expired.context["reentry_expired"] is True
    assert reader_expired.context["can_view_history_archive"] is False
    label = "Mitglied von {}".format(expired_start.strftime("%d.%m.%Y")).encode()
    assert label not in reader_expired.content
    assert expired_start.strftime("%d.%m.%Y").encode() not in reader_expired.content
    assert expired_changed.strftime("%d.%m.%Y").encode() not in reader_expired.content
    assert b"Synthetischer Typwechsel" not in reader_expired.content
    assert b'id="member-history-archive"' not in reader_expired.content
    assert archive_url.encode() not in reader_expired.content
    assert reader_client.get(archive_url).status_code == 403

    expired_detail = manager_client.get(detail_url)
    assert expired_detail.status_code == 200
    assert expired_detail.context["reentry_history"]["visible"] is False
    assert expired_detail.context["reentry_expired"] is True
    assert expired_detail.context["can_view_history_archive"] is True
    assert b'id="member-history-archive"' not in expired_detail.content
    assert b"Synthetischer Typwechsel" not in expired_detail.content
    assert expired_start.strftime("%d.%m.%Y").encode() not in expired_detail.content
    assert label not in expired_detail.content
    assert "Mitgliedschaftszeiten vor dem Wiedereintritt werden nach Ablauf von zehn Jahren".encode() in expired_detail.content
    assert "geschützten Archivansicht".encode() in expired_detail.content
    assert archive_url.encode() in expired_detail.content
    assert "Vollständige Historie (Archiv)".encode() in expired_detail.content
    # Audit remains complete in storage and in the separately authorized archive.
    assert expired.memberships.count() == 3
    assert expired.status_periods.count() == 3
    assert expired.lifecycle_events.count() == 3
    assert expired.changes.filter(action="lifecycle").count() == 3
    assert expired.memberships.filter(valid_until__isnull=False).count() == 2
    archive_page = manager_client.get(archive_url)
    assert archive_page.status_code == 200
    assert "Vollständige Mitgliedschaftshistorie".encode() in archive_page.content
    assert expired_start.strftime("%d.%m.%Y").encode() in archive_page.content
    assert expired_changed.strftime("%d.%m.%Y").encode() in archive_page.content
    assert b"Synthetischer Typwechsel" in archive_page.content
    assert "Geschützte Archivansicht nur für berechtigte Verwaltung".encode() in archive_page.content

    expired.user = user
    expired.save(update_fields=["user"])
    own_expired = own_client.get(reverse("accounts:profile"))
    assert own_expired.status_code == 200
    assert expired_start.strftime("%d.%m.%Y").encode() not in own_expired.content
    assert "Ausgeblendet (10 Jahre nach Wiedereintritt abgelaufen)".encode() in own_expired.content
    assert "Frühere Mitgliedschaftszeiträume".encode() not in own_expired.content


def make_two_reentry_member(manager, manager_client, *, number, r1, r2):
    ordinary = MembershipType.objects.get(key="ORDINARY")
    passive = MembershipType.objects.get(key="PASSIVE")
    start1 = r1 - timedelta(days=400)
    change1 = r1 - timedelta(days=200)
    exit1 = r1 - timedelta(days=40)
    change2 = r1 + timedelta(days=20)
    exit2 = r2 - timedelta(days=10)
    member = Member.objects.create(
        member_number=number, given_names="Demo", family_name=number,
        first_entry_date=start1, first_entry_year=start1.year,
    )
    Membership.objects.create(member=member, membership_type=ordinary, valid_from=start1, recorded_by=manager)
    MembershipStatusPeriod.objects.create(member=member, status="active", valid_from=start1, recorded_by=manager)
    request = request_for(manager, manager_client)
    lifecycle.apply(request, member.pk, {
        "expected": lifecycle.revision(member), "kind": "type_change", "effective_date": change1,
        "membership_type": passive, "reference": "Synthetischer Typwechsel 1", "confirm": True,
    })
    lifecycle.apply(request, member.pk, {
        "expected": lifecycle.revision(member), "kind": "exclude", "effective_date": exit1,
        "reference": "Synthetischer Ausschluss 1", "confirm": True,
    })
    lifecycle.apply(request, member.pk, {
        "expected": lifecycle.revision(member), "kind": "rejoin", "effective_date": r1,
        "membership_type": ordinary, "reference": "Synthetische Wiederaufnahme 1", "confirm": True,
        "late_entry_exception": True, "late_entry_reason": "Synthetische Ausnahme",
    })
    lifecycle.apply(request, member.pk, {
        "expected": lifecycle.revision(member), "kind": "type_change", "effective_date": change2,
        "membership_type": passive, "reference": "Synthetischer Typwechsel 2", "confirm": True,
    })
    lifecycle.apply(request, member.pk, {
        "expected": lifecycle.revision(member), "kind": "exclude", "effective_date": exit2,
        "reference": "Synthetischer Ausschluss 2", "confirm": True,
    })
    lifecycle.apply(request, member.pk, {
        "expected": lifecycle.revision(member), "kind": "rejoin", "effective_date": r2,
        "membership_type": ordinary, "reference": "Synthetische Wiederaufnahme 2", "confirm": True,
        "late_entry_exception": True, "late_entry_reason": "Synthetische Ausnahme",
    })
    return member, {
        "start1": start1, "change1": change1, "exit1": exit1, "r1": r1,
        "change2": change2, "exit2": exit2, "r2": r2, "ordinary": ordinary, "passive": passive,
    }


def test_multiple_reentries_show_each_period_only_until_following_reentry_window(local_cms):
    manager, manager_client = account(
        "reentry-multi-window", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBER_LIFECYCLE_MANAGE,
    )
    r1, r2 = date(2010, 6, 1), date(2015, 1, 1)
    member, dates = make_two_reentry_member(
        manager, manager_client, number="IV-reentry-multi-window", r1=r1, r2=r2,
    )
    type_name = f"{dates['ordinary'].name} → {dates['passive'].name}"
    p1 = {
        "from": dates["start1"], "last_day": dates["exit1"] - timedelta(days=1),
        "type_name": type_name,
    }
    p2 = {
        "from": r1, "last_day": dates["exit2"] - timedelta(days=1), "type_name": type_name,
    }
    both = reentry_history.reentry_history(member, date(2019, 1, 1))
    assert both["periods"] == [p1, p2]
    assert both["has_hidden_periods"] is False
    assert reentry_history.reentry_history(member, date(2020, 5, 31))["periods"] == [p1, p2]
    after_first_window = reentry_history.reentry_history(member, date(2020, 6, 1))
    assert after_first_window["periods"] == [p2]
    assert after_first_window["has_hidden_periods"] is True
    assert reentry_history.reentry_history(member, date(2024, 12, 31))["periods"] == [p2]
    ended = reentry_history.reentry_history(member, date(2025, 1, 1))
    assert ended["periods"] == ()
    assert ended["visible"] is False
    assert ended["has_hidden_periods"] is True


def test_multiple_reentries_regular_views_hide_only_expired_old_period(local_cms):
    manager, manager_client = account(
        "reentry-multi-views", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBER_LIFECYCLE_MANAGE,
    )
    today = timezone.localdate()
    r1 = reentry_history.add_years(today, -12)
    r2 = today - timedelta(days=30)
    member, dates = make_two_reentry_member(
        manager, manager_client, number="IV-reentry-multi-views", r1=r1, r2=r2,
    )
    type_name = f"{dates['ordinary'].name} → {dates['passive'].name}"
    history = reentry_history.reentry_history(member, today)
    assert history["visible"] is True
    assert history["periods"] == [{
        "from": r1, "last_day": dates["exit2"] - timedelta(days=1), "type_name": type_name,
    }]
    assert history["has_hidden_periods"] is True
    old_label = "Mitglied von {}".format(dates["start1"].strftime("%d.%m.%Y")).encode()
    new_label = "Mitglied von {}".format(r1.strftime("%d.%m.%Y")).encode()
    detail_url = reverse("member_admin:detail", kwargs={"key": member.pk})
    detail = manager_client.get(detail_url)
    assert detail.status_code == 200
    assert detail.context["reentry_expired"] is True
    assert new_label in detail.content
    assert old_label not in detail.content
    assert dates["start1"].strftime("%d.%m.%Y").encode() not in detail.content
    assert dates["change1"].strftime("%d.%m.%Y").encode() not in detail.content
    assert b"Synthetischer Typwechsel 1" not in detail.content
    assert b"Synthetischer Typwechsel 2" in detail.content
    archive_url = reverse("member_admin:history_archive", kwargs={"key": member.pk})
    assert archive_url.encode() in detail.content
    archive = manager_client.get(archive_url)
    assert archive.status_code == 200
    assert dates["start1"].strftime("%d.%m.%Y").encode() in archive.content
    assert dates["change1"].strftime("%d.%m.%Y").encode() in archive.content
    assert b"Synthetischer Typwechsel 1" in archive.content
    assert b"Synthetischer Typwechsel 2" in archive.content
    user, own_client = account(
        "reentry-multi-own", PermissionCode.PROFILE_READ_OWN, PermissionCode.PROFILE_EDIT_OWN,
    )
    member.user = user
    member.save(update_fields=["user"])
    profile = own_client.get(reverse("accounts:profile"))
    assert profile.status_code == 200
    assert new_label in profile.content
    assert old_label not in profile.content
    assert dates["start1"].strftime("%d.%m.%Y").encode() not in profile.content
    assert "Ausgeblendet (10 Jahre nach Wiedereintritt abgelaufen)".encode() in profile.content
    assert member.memberships.count() == 5
    assert member.lifecycle_events.count() == 6


def test_year_granular_and_mixed_audit_deltas_after_history_window(local_cms):
    manager, manager_client = account(
        "reentry-year-audit", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBER_LIFECYCLE_MANAGE,
    )
    today = timezone.localdate()
    member = make_rejoined_member(
        manager, manager_client,
        rejoin_date=reentry_history.add_years(today, -11), number="IV-reentry-year-audit",
    )
    MemberChange.objects.create(member=member, actor=manager, action="first_entry_corrected", details={
        "fields": ["first_entry_year"],
        "changes": {"first_entry_year": {"before": "1990", "after": "1991"}},
        "period_changes": {}, "reason": "Jahreskorrektur",
    })
    MemberChange.objects.create(member=member, actor=manager, action="import_update", details={
        "fields": ["first_entry_year", "locality"],
        "changes": {
            "first_entry_year": {"before": "1992", "after": "1993"},
            "locality": {"before": "Altort", "after": "Neuort"},
        },
        "source": "import",
    })
    _, reader_client = account("reentry-year-reader", PermissionCode.MEMBERS_READ)
    detail_url = reverse("member_admin:detail", kwargs={"key": member.pk})
    for client, editable in ((reader_client, False), (manager_client, True)):
        page = client.get(detail_url)
        assert page.status_code == 200
        content = without_csrf_tokens(page.content)
        assert b"1990" not in content and b"1991" not in content
        assert b"1992" not in content and b"1993" not in content
        assert b"Eintrittsjahr" not in content
        assert not any(entry["title"] == "Ersteintritt korrigiert" for entry in page.context["audit"])
        mixed = [entry for entry in page.context["audit"]
                 if entry["title"] == "Stammdaten durch CSV-Import geändert"]
        assert len(mixed) == 1
        if editable:
            assert any(change["label"] == "Ort" for change in mixed[0]["changes"])
        else:
            assert any(note["label"] == "Geändertes Feld" and note["value"] == "Ort"
                       for note in mixed[0]["notes"])
        assert not any("Eintrittsjahr" in note["value"] for note in mixed[0]["notes"])
        assert not any(change["label"] == "Eintrittsjahr" for change in mixed[0]["changes"])
    archive_url = reverse("member_admin:history_archive", kwargs={"key": member.pk})
    archive = manager_client.get(archive_url)
    assert archive.status_code == 200
    content = without_csrf_tokens(archive.content)
    assert b"1990" in content and b"1991" in content
    assert b"1992" in content and b"1993" in content
    assert b"Eintrittsjahr" in content
    assert reader_client.get(archive_url).status_code == 403


def test_expired_history_audit_filters_before_sql_pagination(local_cms):
    manager, manager_client = account(
        "reentry-audit-growth", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBER_LIFECYCLE_MANAGE,
    )
    today = timezone.localdate()
    rejoin_date = reentry_history.add_years(today, -11)
    member = make_rejoined_member(
        manager, manager_client, rejoin_date=rejoin_date, number="IV-reentry-audit-growth",
    )
    MemberChange.objects.create(member=member, actor=manager, action="contact", details={
        "fields": ["locality"],
        "changes": {"locality": {"before": "Altort", "after": "Neuort"}},
    })
    detail_url = reverse("member_admin:detail", kwargs={"key": member.pk})
    with CaptureQueriesContext(connection) as initial:
        page = manager_client.get(detail_url)
    assert page.status_code == 200
    assert page.context["audit_page"].paginator.count == 1
    old_day = (rejoin_date - timedelta(days=200)).isoformat()
    MemberChange.objects.bulk_create([
        MemberChange(
            member=member, actor=manager, action="lifecycle",
            details={"event": 10000 + index, "kind": "type_change", "date": old_day},
        )
        for index in range(80)
    ])
    with CaptureQueriesContext(connection) as grown:
        page = manager_client.get(detail_url)
    assert page.status_code == 200
    assert page.context["audit_page"].paginator.count == 1
    assert len(page.context["audit"]) == 1
    assert len(grown) == len(initial)
    assert any("LIMIT" in query["sql"].upper() for query in grown.captured_queries)


def test_pure_old_correction_and_import_rows_are_filtered_before_pagination(local_cms):
    manager, manager_client = account(
        "reentry-old-corrections", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBER_LIFECYCLE_MANAGE,
    )
    today = timezone.localdate()
    rejoin_date = reentry_history.add_years(today, -11)
    member = make_rejoined_member(
        manager, manager_client, rejoin_date=rejoin_date, number="IV-reentry-old-corrections",
    )
    visible_count = 21
    MemberChange.objects.bulk_create([
        MemberChange(
            member=member, actor=manager, action="import_update",
            details={
                "fields": ["first_entry_year", "locality"],
                "changes": {
                    "first_entry_year": {"before": "1901", "after": "1901"},
                    "locality": {"before": "Altort", "after": "Neuort"},
                },
            },
        )
        for _ in range(visible_count)
    ])
    detail_url = reverse("member_admin:detail", kwargs={"key": member.pk})
    with CaptureQueriesContext(connection) as initial:
        page = manager_client.get(detail_url)
    assert page.status_code == 200
    assert page.context["audit_page"].paginator.count == visible_count
    assert len(page.context["audit"]) == 20
    MemberChange.objects.bulk_create([
        MemberChange(
            member=member, actor=manager, action="first_entry_corrected",
            details={
                "fields": ["first_entry_year"],
                "changes": {"first_entry_year": {"before": "1900", "after": "1900"}},
                "period_changes": {}, "reason": "Alte Jahreskorrektur",
            },
        )
        for _ in range(40)
    ] + [
        MemberChange(
            member=member, actor=manager, action="import_update",
            details={
                "fields": ["first_entry_year"],
                "changes": {"first_entry_year": {"before": 1900, "after": 1900}},
            },
        )
        for _ in range(40)
    ])
    with CaptureQueriesContext(connection) as grown:
        page = manager_client.get(detail_url)
    assert len(grown) == len(initial)
    assert any("LIMIT" in query["sql"].upper() for query in grown.captured_queries)
    page_two = manager_client.get(detail_url, {"audit_page": 2})
    for response, expected in ((page, 20), (page_two, 1)):
        assert response.status_code == 200
        assert response.context["audit_page"].paginator.count == visible_count
        assert response.context["audit_page"].paginator.num_pages == 2
        assert len(response.context["audit"]) == expected
        content = without_csrf_tokens(response.content)
        assert b"1900" not in content and b"1901" not in content

    _, reader_client = account("reentry-old-corrections-reader", PermissionCode.MEMBERS_READ)
    reader_page = reader_client.get(detail_url)
    assert reader_page.status_code == 200
    assert reader_page.context["audit_page"].paginator.count == visible_count
    assert len(reader_page.context["audit"]) == 20
    content = without_csrf_tokens(reader_page.content)
    assert b"1900" not in content and b"1901" not in content
    assert any(note["label"] == "Geändertes Feld" and note["value"] == "Ort"
               for entry in reader_page.context["audit"] for note in entry["notes"])
    archive_url = reverse("member_admin:history_archive", kwargs={"key": member.pk})
    archive = manager_client.get(archive_url)
    assert archive.status_code == 200
    assert archive.context["audit_page"].paginator.count == visible_count + 82
    assert archive.context["audit_page"].paginator.num_pages == 6
    assert len(archive.context["audit"]) == 20
    assert b"1900" in without_csrf_tokens(archive.content)
    archive_last = manager_client.get(archive_url, {"audit_page": 6})
    assert archive_last.status_code == 200
    assert len(archive_last.context["audit"]) == 3
    assert b"1901" in without_csrf_tokens(archive_last.content)
    assert reader_client.get(archive_url).status_code == 403


def test_mixed_before_after_correction_rows_match_redaction_for_pagination(local_cms):
    manager, manager_client = account(
        "reentry-mixed-redaction", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBER_LIFECYCLE_MANAGE,
    )
    today = timezone.localdate()
    rejoin_date = reentry_history.add_years(today, -11)
    old_before = (rejoin_date - timedelta(days=100)).isoformat()
    new_after = today.isoformat()

    def hidden_rows(member, count):
        MemberChange.objects.bulk_create([
            MemberChange(
                member=member, actor=manager, action="first_entry_corrected",
                details={
                    "fields": ["first_entry_date"],
                    "changes": {"first_entry_date": {"before": old_before, "after": new_after}},
                    "period_changes": {}, "reason": "Gemischte Alt-/Neu-Korrektur",
                },
            )
            for _ in range(count)
        ])

    only_hidden = make_rejoined_member(
        manager, manager_client, rejoin_date=rejoin_date, number="IV-reentry-mixed-only-hidden",
    )
    hidden_rows(only_hidden, 25)
    detail_only = reverse("member_admin:detail", kwargs={"key": only_hidden.pk})
    _, reader_client = account("reentry-mixed-reader", PermissionCode.MEMBERS_READ)
    for client in (reader_client, manager_client):
        page = client.get(detail_only)
        assert page.status_code == 200
        assert page.context["audit_page"].paginator.count == 0
        assert page.context["audit"] == []
        assert old_before.encode() not in page.content
    archive_only = manager_client.get(
        reverse("member_admin:history_archive", kwargs={"key": only_hidden.pk}),
    )
    assert archive_only.status_code == 200
    assert archive_only.context["audit_page"].paginator.count == 27
    assert old_before.encode() in archive_only.content

    with_visible = make_rejoined_member(
        manager, manager_client, rejoin_date=rejoin_date, number="IV-reentry-mixed-with-visible",
    )
    hidden_rows(with_visible, 25)
    MemberChange.objects.bulk_create([
        MemberChange(
            member=with_visible, actor=manager, action="import_update",
            details={
                "fields": ["first_entry_year", "locality"],
                "changes": {
                    "first_entry_year": {"before": "1902", "after": "1902"},
                    "locality": {"before": "Altort", "after": "Neuort"},
                },
            },
        )
        for _ in range(21)
    ])
    detail_url = reverse("member_admin:detail", kwargs={"key": with_visible.pk})
    page_one = manager_client.get(detail_url)
    page_two = manager_client.get(detail_url, {"audit_page": 2})
    for response, expected in ((page_one, 20), (page_two, 1)):
        assert response.status_code == 200
        assert response.context["audit_page"].paginator.count == 21
        assert response.context["audit_page"].paginator.num_pages == 2
        assert len(response.context["audit"]) == expected
        content = without_csrf_tokens(response.content)
        assert old_before.encode() not in content
        assert b"1902" not in content
    reader_page = reader_client.get(detail_url)
    assert reader_page.status_code == 200
    assert reader_page.context["audit_page"].paginator.count == 21
    assert len(reader_page.context["audit"]) == 20
    assert any(note["label"] == "Geändertes Feld" and note["value"] == "Ort"
               for entry in reader_page.context["audit"] for note in entry["notes"])
    archive_url = reverse("member_admin:history_archive", kwargs={"key": with_visible.pk})
    archive_with_visible = manager_client.get(archive_url)
    assert archive_with_visible.status_code == 200
    assert archive_with_visible.context["audit_page"].paginator.count == 25 + 21 + 2
    assert b"1902" in without_csrf_tokens(archive_with_visible.content)
    archive_hidden = manager_client.get(archive_url, {"audit_page": 2})
    assert archive_hidden.status_code == 200
    assert old_before.encode() in archive_hidden.content
