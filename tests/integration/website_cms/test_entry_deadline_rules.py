from datetime import date, timedelta

import pytest
from django.core.exceptions import ValidationError
from django.test import RequestFactory
from django.urls import reverse
from django.utils import timezone

from accounts.permissions import PermissionCode
from members import entry_rules, lifecycle, member_admin
from members.models import (
    ApplicationDecision,
    ColonyReportingYear,
    Member,
    MemberChange,
    Membership,
    MembershipApplication,
    MembershipStatusPeriod,
    MembershipType,
)

from .helpers import account
from .test_own_profile import create_profile

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]


def application(email, given_names="Demo", family_name="Antrag"):
    now = timezone.now()
    return MembershipApplication.objects.create(
        given_names=given_names, family_name=family_name, email=email, notice_version="local-v2",
        created_at=now - timedelta(minutes=5), expires_at=now + timedelta(hours=1),
        verified_at=now, token_digest=None,
    )


def decision_payload(kind, entry_day, **extra):
    return {
        "outcome": "approved", "person_kind": "adult", "membership_type": kind.pk,
        "entry_date": entry_day.isoformat(), "decision_date": timezone.localdate().isoformat(),
        "resolution_reference": "Synthetischer Vorstandsbeschluss", "confirm": "on", **extra,
    }


def manual_payload(kind, entry_day, **extra):
    return {
        "person_kind": "adult", "given_names": "Demo", "family_name": f"Manuell {entry_day.isoformat()}",
        "street": "Teststraße 1", "postal_code": "01234", "locality": "Testort",
        "birth_date": "", "membership_type": kind.pk,
        "entry_date": entry_day.isoformat(), "decision_date": timezone.localdate().isoformat(),
        "resolution_reference": "Vorstand Test", "paper_reference": "Papierantrag Test",
        "confirm": "on", **extra,
    }


def test_late_entry_exception_for_online_decision_and_manual_admission(local_cms):
    _, board = account(
        "late-entry-board", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBERS_APPLICATIONS,
    )
    kind = MembershipType.objects.get(key="ORDINARY")
    today = timezone.localdate()
    early = date(today.year - 2, 9, 30)
    late = date(today.year - 1, 10, 1)

    app = application("late-online@example.invalid", "Spät", "Online")
    decision_url = reverse("member_application_admin:decide", kwargs={"key": app.pk})
    page = board.get(decision_url)
    assert page.status_code == 200
    assert b'name="late_entry_exception"' in page.content
    assert b'name="late_entry_reason"' in page.content
    assert "Spätester unterjähriger Eintritt: 30.09.".encode() in page.content
    response = board.post(decision_url, decision_payload(kind, late))
    assert response.status_code == 400
    assert "late_entry_exception" in response.context["form"].errors
    assert not ApplicationDecision.objects.exists() and not Member.objects.exists()
    response = board.post(decision_url, decision_payload(kind, late, late_entry_exception="on"))
    assert response.status_code == 400
    assert "late_entry_reason" in response.context["form"].errors
    assert not ApplicationDecision.objects.exists() and not Member.objects.exists()
    assert board.post(
        decision_url,
        decision_payload(kind, late, late_entry_exception="on",
                         late_entry_reason="Synthetischer Ausnahmegrund Online"),
    ).status_code == 302
    member = Member.objects.get(contact_email="late-online@example.invalid")
    admission = MemberChange.objects.get(member=member, action="admission")
    assert admission.details["late_entry_exception"] is True
    assert admission.details["late_entry_reason"] == "Synthetischer Ausnahmegrund Online"
    assert admission.details["resolution_reference"] == "Synthetischer Vorstandsbeschluss"
    detail = board.get(reverse("member_admin:detail", kwargs={"key": member.pk}))
    assert "Später Eintritt (nach 30.09.)".encode() in detail.content
    assert "Ausdrücklich als Ausnahme bestätigt".encode() in detail.content
    assert "Synthetischer Ausnahmegrund Online".encode() in detail.content

    early_app = application("early-online@example.invalid", "Früh", "Online")
    early_url = reverse("member_application_admin:decide", kwargs={"key": early_app.pk})
    assert board.post(early_url, decision_payload(kind, early)).status_code == 302
    early_member = Member.objects.get(contact_email="early-online@example.invalid")
    early_details = MemberChange.objects.get(
        member=early_member, action="admission",
    ).details
    assert early_details["late_entry_exception"] is False
    assert early_details["late_entry_reason"] == ""

    manual_url = reverse("member_admin:manual_admission")
    manual_page = board.get(manual_url)
    assert b'name="late_entry_exception"' in manual_page.content
    assert b'name="late_entry_reason"' in manual_page.content
    assert "Spätester unterjähriger Eintritt: 30.09.".encode() in manual_page.content
    response = board.post(manual_url, manual_payload(kind, late))
    assert response.status_code == 400
    assert "late_entry_exception" in response.context["form"].errors
    response = board.post(manual_url, manual_payload(kind, late, late_entry_exception="on"))
    assert response.status_code == 400
    assert "late_entry_reason" in response.context["form"].errors
    assert not Member.objects.filter(contact_email="").exists()  # no late manual admission stored
    assert board.post(
        manual_url,
        manual_payload(kind, late, late_entry_exception="on",
                       late_entry_reason="Synthetischer Ausnahmegrund Manuell"),
    ).status_code == 302
    manual_member = Member.objects.get(given_names="Demo", family_name=f"Manuell {late.isoformat()}")
    manual_change = MemberChange.objects.get(member=manual_member, action="manual_admission")
    assert manual_change.details["late_entry_exception"] is True
    assert manual_change.details["late_entry_reason"] == "Synthetischer Ausnahmegrund Manuell"
    assert board.post(manual_url, manual_payload(kind, early)).status_code == 302
    early_manual = Member.objects.get(given_names="Demo", family_name=f"Manuell {early.isoformat()}")
    early_manual_details = MemberChange.objects.get(
        member=early_manual, action="manual_admission",
    ).details
    assert early_manual_details["late_entry_exception"] is False
    assert early_manual_details["late_entry_reason"] == ""


def test_colony_deadline_recommendation_and_nonblocking_warning(local_cms):
    actor, manager = account("deadline-manager", PermissionCode.MEMBERS_MANAGE)
    today = timezone.localdate()
    index = reverse("member_admin:colony_index")
    initial = manager.get(index)
    assert initial.status_code == 200
    assert "30.09." in initial.context["year_form"].fields["closes_on"].help_text
    assert "Empfohlener spätester Melldetermin" in initial.content.decode()
    year = today.year
    payload = {
        "year": year, "reference_date": date(year, 1, 1).isoformat(),
        "opens_on": date(year, 1, 1).isoformat(), "closes_on": date(year + 1, 1, 15).isoformat(),
        "notify_on_creation": "on", "reminder_days": 7,
    }
    assert manager.post(index, payload).status_code == 302
    campaign = ColonyReportingYear.objects.get(pk=year)
    assert campaign.closes_on == date(year + 1, 1, 15)
    selected = manager.get(index, {"jahr": year})
    assert selected.status_code == 200
    assert selected.context["deadline_after_cutoff"] is True
    assert "Die konfigurierte Meldefrist liegt nach dem 30.09.".encode() in selected.content
    edit_url = reverse("member_admin:colony_year_edit", args=[year])
    edit_page = manager.get(edit_url)
    assert edit_page.status_code == 200
    assert edit_page.context["deadline_after_cutoff"] is True
    assert "Die konfigurierte Meldefrist liegt nach dem 30.09.".encode() in edit_page.content
    assert manager.post(edit_url, {
        "expected": 0, "reference_date": date(year, 1, 1).isoformat(),
        "opens_on": date(year, 1, 1).isoformat(), "closes_on": date(year + 1, 1, 14).isoformat(),
        "notify_on_creation": "on", "reminder_days": 5, "reason": "Frist angepasst",
    }).status_code == 302
    audit_page = manager.get(edit_url)
    assert "Fachliche Abgrenzung".encode() in audit_page.content
    assert "Hinweis gilt nur für Neuaufnahme/Erhöhung".encode() in audit_page.content

    owner, member, client = create_profile(
        "deadline-member", PermissionCode.PROFILE_READ_OWN, PermissionCode.PROFILE_EDIT_OWN,
    )
    member.memberships.update(valid_from=date(year, 1, 1))
    member.status_periods.update(valid_from=date(year, 1, 1))
    report_url = reverse("accounts:colonies") + f"?jahr={year}"
    report_page = client.get(report_url)
    assert report_page.status_code == 200
    assert report_page.context["report_form"] is not None
    assert report_page.context["late_report"]["late"] is True
    assert b'name="late_report_exception"' not in report_page.content
    assert "Die konfigurierte Meldefrist liegt nach dem 30.09.".encode() in report_page.content
    assert "Die Meldung oder Änderung erfolgt nach dem 30.09.".encode() in report_page.content
    assert client.post(
        report_url,
        {"count": "2", "expected": "0", "reason": "Synthetische Nachmeldung",
         "late_report_exception": "on"},
    ).status_code == 400
    assert not member.changes.filter(action="colony_report").exists()
    admin_report_url = reverse("member_admin:colony_member", args=[member.pk]) + f"?jahr={year}"
    assert manager.post(
        admin_report_url,
        {"count": "2", "expected": "0", "reason": "Synthetische Nachmeldung",
         "late_report_exception": "on"},
    ).status_code == 302
    change = member.changes.get(action="colony_report")
    assert change.actor == actor
    assert change.details["late_report_exception"] is True
    assert change.details["late_report_reason"] == "Synthetische Nachmeldung"


def request_for(user, client):
    request = RequestFactory().post("/")
    request.user = user
    request.session = client.session
    return request


def test_late_entry_services_fail_closed_without_confirmation_and_reason(local_cms):
    board_user, board = account(
        "late-service-board", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBERS_APPLICATIONS,
    )
    kind = MembershipType.objects.get(key="ORDINARY")
    today = timezone.localdate()
    late = date(today.year - 1, 10, 1)
    request = request_for(board_user, board)
    app = application("late-service-online@example.invalid", "Service", "Online")
    decision_data = {
        "outcome": "approved", "person_kind": "adult", "membership_type": kind,
        "entry_date": late, "decision_date": today,
        "resolution_reference": "Synthetischer Vorstandsbeschluss", "confirm": True,
    }
    with pytest.raises(ValidationError):
        member_admin.decide(request, app.pk, decision_data)
    with pytest.raises(ValidationError):
        member_admin.decide(request, app.pk, {**decision_data, "late_entry_exception": True})
    assert not Member.objects.filter(contact_email="late-service-online@example.invalid").exists()
    decision = member_admin.decide(
        request, app.pk, {**decision_data, "late_entry_exception": True,
                          "late_entry_reason": "Service-Grund Online"},
    )
    assert decision.member.changes.get(action="admission").details["late_entry_reason"] == "Service-Grund Online"

    manual_data = {
        "person_kind": "adult", "given_names": "Demo", "family_name": "Service Manuell",
        "street": "Teststraße 1", "postal_code": "01234", "locality": "Testort",
        "membership_type": kind, "entry_date": late, "decision_date": today,
        "resolution_reference": "Vorstand Service", "paper_reference": "Papier Service",
        "confirm": True,
    }
    with pytest.raises(ValidationError):
        member_admin.admit_manually(request, manual_data)
    with pytest.raises(ValidationError):
        member_admin.admit_manually(request, {**manual_data, "late_entry_exception": True})
    assert not Member.objects.filter(family_name="Service Manuell").exists()
    member = member_admin.admit_manually(
        request, {**manual_data, "late_entry_exception": True,
                  "late_entry_reason": "Service-Grund Manuell"},
    )
    assert member.changes.get(action="manual_admission").details["late_entry_reason"] == "Service-Grund Manuell"


def ended_member(actor, client, number, rejoin_date, kind):
    start = rejoin_date - timedelta(days=90)
    end = rejoin_date - timedelta(days=10)
    member = Member.objects.create(member_number=number, given_names="Demo", family_name=number)
    Membership.objects.create(member=member, membership_type=kind, valid_from=start, recorded_by=actor)
    MembershipStatusPeriod.objects.create(member=member, status="active", valid_from=start, recorded_by=actor)
    lifecycle.apply(request_for(actor, client), member.pk, {
        "expected": lifecycle.revision(member), "kind": "exclude", "effective_date": end,
        "reference": "Synthetischer Ausschluss", "confirm": True,
    })
    return member


def test_rejoin_late_entry_warning_confirmation_reason_and_audit(local_cms):
    actor, manager = account(
        "rejoin-late-manager", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBER_LIFECYCLE_MANAGE,
    )
    kind = MembershipType.objects.get(key="ORDINARY")
    today = timezone.localdate()
    late_date = date(today.year, 10, 1)
    if late_date > today:
        late_date = date(today.year - 1, 10, 1)
    early_date = date(late_date.year, 9, 30)

    # Use the real manager client for the HTTP form path.
    start = late_date - timedelta(days=90)
    end = late_date - timedelta(days=10)
    late_member = Member.objects.create(member_number="IV-rejoin-http", given_names="Demo", family_name="HTTP")
    Membership.objects.create(member=late_member, membership_type=kind, valid_from=start, recorded_by=actor)
    MembershipStatusPeriod.objects.create(member=late_member, status="active", valid_from=start, recorded_by=actor)
    path = reverse("member_admin:lifecycle", kwargs={"key": late_member.pk})
    exclude = {"expected": lifecycle.revision(late_member), "kind": "exclude",
               "effective_date": end.isoformat(), "reference": "Synthetischer Ausschluss", "confirm": "on"}
    assert manager.post(path, exclude).status_code == 302
    page = manager.get(path, {"vorgang": "rejoin"})
    assert page.status_code == 200
    assert b'name="late_entry_exception"' in page.content
    assert b'name="late_entry_reason"' in page.content
    assert "Wiedereintritt nach dem 30.09.".encode() in page.content
    data = {
        "expected": lifecycle.revision(late_member), "kind": "rejoin",
        "effective_date": late_date.isoformat(), "membership_type": kind.pk,
        "reference": "Synthetische Wiederaufnahme", "confirm": "on",
    }
    assert manager.post(path, data).status_code == 400
    assert manager.post(path, {**data, "late_entry_exception": "on"}).status_code == 400
    assert not late_member.lifecycle_events.filter(kind="rejoin").exists()
    assert manager.post(path, {
        **data, "late_entry_exception": "on", "late_entry_reason": "Synthetischer Wiedereintrittsgrund",
    }).status_code == 302
    event = late_member.lifecycle_events.get(kind="rejoin")
    assert event.effective_date == late_date
    change = late_member.changes.get(action="lifecycle", details__event=event.pk)
    assert change.details["late_entry_exception"] is True
    assert change.details["late_entry_reason"] == "Synthetischer Wiedereintrittsgrund"
    detail = manager.get(reverse("member_admin:detail", kwargs={"key": late_member.pk}))
    assert "Synthetischer Wiedereintrittsgrund".encode() in detail.content

    # Service-side fail-closed path without the HTTP form.
    service_member = ended_member(actor, manager, "IV-rejoin-service", late_date, kind)
    service_data = {
        "expected": lifecycle.revision(service_member), "kind": "rejoin",
        "effective_date": late_date, "membership_type": kind,
        "reference": "Synthetische Wiederaufnahme", "confirm": True,
    }
    request = request_for(actor, manager)
    with pytest.raises(ValidationError):
        lifecycle.apply(request, service_member.pk, service_data)
    with pytest.raises(ValidationError):
        lifecycle.apply(request, service_member.pk, {**service_data, "late_entry_exception": True})
    assert not service_member.lifecycle_events.filter(kind="rejoin").exists()
    lifecycle.apply(request, service_member.pk, {
        **service_data, "late_entry_exception": True, "late_entry_reason": "Service-Wiedereintritt",
    })
    service_event = service_member.lifecycle_events.get(kind="rejoin")
    assert service_member.changes.get(
        action="lifecycle", details__event=service_event.pk,
    ).details["late_entry_reason"] == "Service-Wiedereintritt"

    early_member = ended_member(actor, manager, "IV-rejoin-early", early_date, kind)
    early_data = {
        "expected": lifecycle.revision(early_member), "kind": "rejoin",
        "effective_date": early_date, "membership_type": kind,
        "reference": "Synthetische Wiederaufnahme", "confirm": True,
    }
    lifecycle.apply(request_for(actor, manager), early_member.pk, early_data)
    early_event = early_member.lifecycle_events.get(kind="rejoin")
    early_details = early_member.changes.get(
        action="lifecycle", details__event=early_event.pk,
    ).details
    assert early_details["late_entry_exception"] is False
    assert early_details["late_entry_reason"] == ""


def test_colony_report_late_warning_exception_audit_and_member_limits(local_cms, monkeypatch):
    actor, manager = account("report-late-manager", PermissionCode.MEMBERS_MANAGE)
    day = [date(2027, 9, 30)]
    monkeypatch.setattr(timezone, "localdate", lambda *args, **kwargs: day[0])
    campaign = ColonyReportingYear.objects.create(
        year=2027, reference_date=date(2027, 1, 1), opens_on=date(2027, 1, 1),
        closes_on=date(2027, 9, 30), recorded_by=actor,
    )
    _, member, client = create_profile(
        "report-late-member", PermissionCode.PROFILE_READ_OWN, PermissionCode.PROFILE_EDIT_OWN,
    )
    member.memberships.update(valid_from=date(2027, 1, 1))
    member.status_periods.update(valid_from=date(2027, 1, 1))
    own_url = reverse("accounts:colonies") + f"?jahr={campaign.pk}"
    page = client.get(own_url)
    assert page.status_code == 200
    assert page.context["late_report"]["late"] is False
    assert "Die Meldung oder Änderung erfolgt nach dem 30.09.".encode() not in page.content
    assert client.post(own_url, {"count": "3", "expected": "0", "reason": ""}).status_code == 302
    assert member.changes.filter(action="colony_report").count() == 1
    first = member.colony_counts.get(reporting_year=campaign).current_revision

    day[0] = date(2027, 10, 1)
    page = client.get(own_url)
    assert page.status_code == 200
    assert page.context["late_report"] == {
        "after_cutoff": True, "after_deadline": True, "late": True,
    }
    assert "Die Meldung oder Änderung erfolgt nach dem 30.09.".encode() in page.content
    assert "Eigene Bearbeitung ist nur in der offenen Frist möglich".encode() in page.content
    # After the configured deadline own editing is closed: no self-confirmed revision.
    assert client.post(
        own_url,
        {"count": "4", "expected": first.pk, "reason": "Synthetische Ausnahme Mitglied",
         "late_report_exception": "on"},
    ).status_code == 403
    assert client.post(
        own_url, {"count": "2", "expected": first.pk, "reason": "Synthetische Senkung"},
    ).status_code == 403
    assert member.changes.filter(action="colony_report").count() == 1

    # Inside the open configured deadline after 30.09: members still may not self-confirm
    # an increase; only the administration may authorize the 30.09 exception.
    campaign.closes_on = date(2027, 10, 15)
    campaign.save(update_fields=["closes_on"])
    page = client.get(own_url)
    assert page.status_code == 200
    assert page.context["late_report"] == {
        "after_cutoff": True, "after_deadline": False, "late": True,
    }
    assert "Die konfigurierte Meldefrist liegt nach dem 30.09.".encode() in page.content
    assert "Die Meldung oder Änderung erfolgt nach dem 30.09.".encode() in page.content
    assert b'name="late_report_exception"' not in page.content
    increase_response = client.post(
        own_url, {"count": "4", "expected": first.pk, "reason": "Synthetische Erhöhung"},
    )
    assert increase_response.status_code == 400
    assert "Mitgliederverwaltung".encode() in increase_response.content
    assert client.post(
        own_url,
        {"count": "4", "expected": first.pk, "reason": "Synthetische Ausnahme Mitglied",
         "late_report_exception": "on"},
    ).status_code == 400
    assert member.changes.filter(action="colony_report").count() == 1
    assert client.post(
        own_url, {"count": "2", "expected": first.pk, "reason": "Synthetische Senkung"},
    ).status_code == 302
    decrease_event = member.changes.get(action="colony_report", details__revision=2)
    assert decrease_event.details["late_report_increase"] is False
    assert decrease_event.details["late_report_exception"] is False
    assert decrease_event.details["late_report_reason"] == ""
    third = member.colony_counts.get(reporting_year=campaign).current_revision

    # Deadline expired again: no own revision even for decreases.
    campaign.closes_on = date(2027, 9, 30)
    campaign.save(update_fields=["closes_on"])
    assert client.post(
        own_url, {"count": "1", "expected": third.pk, "reason": "Synthetische späte Senkung"},
    ).status_code == 403
    assert member.changes.filter(action="colony_report").count() == 2

    offline = Member.objects.create(member_number="IV-report-late-admin", given_names="Demo", family_name="Admin")
    kind = MembershipType.objects.get(key="ORDINARY")
    Membership.objects.create(member=offline, membership_type=kind, valid_from=date(2027, 1, 1), recorded_by=actor)
    MembershipStatusPeriod.objects.create(
        member=offline, status="active", valid_from=date(2027, 1, 1), recorded_by=actor,
    )
    admin_url = reverse("member_admin:colony_member", args=[offline.pk]) + f"?jahr={campaign.pk}"
    admin_page = manager.get(admin_url)
    assert admin_page.status_code == 200
    assert b'name="late_report_exception"' in admin_page.content
    assert "Die Meldung oder Änderung erfolgt nach dem 30.09.".encode() in admin_page.content
    assert manager.post(admin_url, {"count": "5", "expected": "0", "reason": "Adminmeldung"}).status_code == 400
    assert manager.post(
        admin_url,
        {"count": "5", "expected": "0", "reason": "Adminmeldung", "late_report_exception": "on"},
    ).status_code == 302
    admin_change = offline.changes.get(action="colony_report")
    assert admin_change.details["late_report_increase"] is True
    assert admin_change.details["late_report_exception"] is True
    assert admin_change.details["late_report_reason"] == "Adminmeldung"
    detail = manager.get(reverse("member_admin:detail", kwargs={"key": offline.pk}))
    assert "Begründung der Ausnahme".encode() in detail.content
    assert "Adminmeldung".encode() in detail.content
    admin_revision = offline.colony_counts.get(reporting_year=campaign).current_revision
    assert manager.post(
        admin_url,
        {"count": "3", "expected": admin_revision.pk, "reason": "Synthetische Senkung Verwaltung"},
    ).status_code == 302
    admin_decrease = offline.changes.get(action="colony_report", details__revision=2)
    assert admin_decrease.details["late_report_increase"] is False
    assert admin_decrease.details["late_report_exception"] is False

    # Existing hard permission/date limits for normal members remain in force.
    day[0] = date(2026, 12, 31)
    assert client.post(own_url, {"count": "6", "expected": third.pk, "reason": "Zu früh"}).status_code == 403
    assert member.changes.filter(action="colony_report").count() == 2


def test_late_report_exception_only_for_new_or_increased_colony_reports():
    late_day = date(2027, 10, 1)
    closes_on = date(2027, 9, 30)
    decrease_or_selection = entry_rules.validate_late_report_exception(
        2027, closes_on, late_day, False, "", is_increase=False,
    )
    assert decrease_or_selection["late_report_exception"] is False
    assert decrease_or_selection["late_report_increase"] is False
    assert decrease_or_selection["late"] is True
    assert entry_rules.colony_report_increase(None, 0) is False
    assert entry_rules.colony_report_increase(None, 1) is True
    assert entry_rules.colony_report_increase(5, 5) is False
    assert entry_rules.colony_report_increase(5, 3) is False
    assert entry_rules.colony_report_increase(5, 6) is True
    with pytest.raises(ValidationError):
        entry_rules.validate_late_report_exception(
            2027, closes_on, late_day, False, "", is_increase=True,
        )
    increased = entry_rules.validate_late_report_exception(
        2027, closes_on, late_day, True, "Synthetischer Grund", is_increase=True,
    )
    assert increased["late_report_exception"] is True
    assert increased["late_report_reason"] == "Synthetischer Grund"
