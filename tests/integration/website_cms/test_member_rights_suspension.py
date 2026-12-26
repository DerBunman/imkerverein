from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.test import Client, RequestFactory
from django.urls import reverse
from django.utils import timezone

from accounts import mfa
from accounts.permissions import PermissionCode
from events import services as event_services
from events.models import Registration
from members import member_rights
from members.models import (
    ColonyReportingYear,
    Member,
    MemberChange,
    Membership,
    MembershipStatusPeriod,
    MembershipType,
)

from .helpers import account
from .test_own_profile import create_profile

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]


def make_member(actor, number="IV-rights", *, active=True, archived=False, suspended=False,
                contact_email="rights@example.invalid"):
    member = Member.objects.create(
        member_number=number, given_names="Demo", family_name=number,
        contact_email=contact_email,
        archived_at=timezone.now() if archived else None,
        rights_suspended=suspended,
    )
    day = timezone.localdate()
    if active:
        Membership.objects.create(
            member=member, membership_type=MembershipType.objects.get(key="ORDINARY"),
            valid_from=day, recorded_by=actor,
        )
    MembershipStatusPeriod.objects.create(
        member=member, status="active" if active else "ended", valid_from=day, recorded_by=actor,
    )
    return member


def request_for(user, client):
    request = RequestFactory().post("/")
    request.user = user
    request.session = client.session
    return request


def rights_url(member):
    return reverse("member_admin:rights_suspension", kwargs={"key": member.pk})


def detail_url(member):
    return reverse("member_admin:detail", kwargs={"key": member.pk})


def test_rights_suspend_restore_reason_audit_and_race(local_cms):
    actor, manager = account("rights-manager", PermissionCode.MEMBERS_MANAGE)
    member = make_member(actor)
    page = manager.get(detail_url(member))
    assert page.status_code == 200
    assert b'id="member-rights-status"' in page.content
    assert "Mitgliedsrechte aktiv".encode() in page.content
    assert rights_url(member).encode() in page.content
    expected = member_rights.revision(member)
    data = {
        "action": "suspend", "expected": expected, "reason": "Synthetischer Beitragsrückstand",
        "confirm": "on",
    }
    # Missing reason or confirmation fails without a write.
    assert manager.post(rights_url(member), {**data, "reason": ""}).status_code == 302
    assert manager.post(rights_url(member), {**data, "confirm": ""}).status_code == 302
    member.refresh_from_db()
    assert not member.rights_suspended and not member.changes.exists()
    # Wrong/stale action revision is rejected.
    assert manager.post(rights_url(member), {**data, "expected": "stale"}).status_code == 302
    member.refresh_from_db()
    assert not member.rights_suspended and not member.changes.exists()
    # Explicit suspend succeeds and audits before/after plus reason.
    response = manager.post(rights_url(member), data)
    assert response.status_code == 302
    assert response.url == detail_url(member) + "#member-rights-status"
    member.refresh_from_db()
    assert member.rights_suspended is True
    change = MemberChange.objects.get(member=member, action="rights_suspended")
    assert change.actor == actor
    assert change.details == {
        "before": False, "after": True, "reason": "Synthetischer Beitragsrückstand",
    }
    # Stale expected token cannot replay the same action.
    assert manager.post(rights_url(member), data).status_code == 302
    assert MemberChange.objects.filter(member=member, action="rights_suspended").count() == 1
    page = manager.get(detail_url(member))
    assert "Mitgliedsrechte ruhen".encode() in page.content
    assert b"Mitgliedsrechte ruhen lassen" in page.content
    assert "Synthetischer Beitragsrückstand".encode() in page.content
    audit = page.context["audit"]
    entry = next(item for item in audit if item["title"] == "Mitgliedsrechte ruhen lassen")
    assert entry["changes"] == [{"label": "Mitgliedsrechte", "before": "Aktiv", "after": "Ruhend"}]
    assert any(note["label"] == "Grund" and note["value"] == "Synthetischer Beitragsrückstand"
               for note in entry["notes"])
    # Restore is manual and separately audited; membership/account rows stay untouched.
    restore = {
        "action": "restore", "expected": member_rights.revision(member), "reason": "Zahlung geklärt",
        "confirm": "on",
    }
    assert manager.post(rights_url(member), restore).status_code == 302
    member.refresh_from_db()
    assert member.rights_suspended is False
    restored = MemberChange.objects.get(member=member, action="rights_restored")
    assert restored.details == {"before": True, "after": False, "reason": "Zahlung geklärt"}
    assert member.memberships.get().superseded is False
    assert member.status_periods.get().status == "active"


def test_rights_permissions_mfa_scope_archived_and_csrf(local_cms):
    actor, manager = account("rights-owner", PermissionCode.MEMBERS_MANAGE)
    member = make_member(actor, "IV-rights-auth")
    data = {"action": "suspend", "expected": member_rights.revision(member), "reason": "Test", "confirm": "on"}
    _, reader = account("rights-reader", PermissionCode.MEMBERS_READ)
    assert reader.get(detail_url(member)).status_code == 200
    assert rights_url(member).encode() not in reader.get(detail_url(member)).content
    assert reader.post(rights_url(member), data).status_code == 403
    _, no_mfa = account("rights-no-mfa", PermissionCode.MEMBERS_MANAGE, verified=False)
    assert no_mfa.post(rights_url(member), data).status_code == 403
    _, wrong_scope = account("rights-wrong-scope", PermissionCode.MEMBERS_MANAGE,
                             scope=("members", str(member.pk)))
    other = make_member(actor, "IV-rights-other")
    wrong = {"action": "suspend", "expected": member_rights.revision(other), "reason": "Test", "confirm": "on"}
    assert wrong_scope.post(rights_url(other), wrong).status_code == 403
    assert Client().post(rights_url(member), data).status_code == 403
    strict = Client(enforce_csrf_checks=True)
    strict.force_login(actor)
    session = strict.session
    session[mfa.MARKER] = manager.session[mfa.MARKER]
    session.save()
    assert strict.post(rights_url(member), data).status_code == 403
    archived = make_member(actor, "IV-rights-archived", archived=True)
    archived_data = {"action": "suspend", "expected": member_rights.revision(archived),
                     "reason": "Test", "confirm": "on"}
    assert manager.post(rights_url(archived), archived_data).status_code == 302
    archived.refresh_from_db()
    assert not archived.rights_suspended
    assert not archived.changes.exists()
    member.refresh_from_db()
    assert not member.rights_suspended and not member.changes.exists()


def test_suspended_rights_keep_portal_profile_and_colony_reporting(local_cms):
    owner, member, client = create_profile(
        "rights-colony-owner", PermissionCode.PROFILE_READ_OWN, PermissionCode.PROFILE_EDIT_OWN,
    )
    member.rights_suspended = True
    member.save(update_fields=["rights_suspended"])
    today = timezone.localdate()
    reference = today.replace(year=today.year + 1, month=1, day=1)
    campaign = ColonyReportingYear.objects.create(
        year=reference.year, reference_date=reference, opens_on=today, closes_on=today + timedelta(days=10),
        recorded_by=owner,
    )
    member.memberships.update(valid_from=today)
    member.status_periods.update(valid_from=today)
    assert client.get(reverse("accounts:home")).status_code == 200
    profile = client.get(reverse("accounts:profile"))
    assert profile.status_code == 200
    assert member.family_name.encode() in profile.content
    report_url = reverse("accounts:colonies") + f"?jahr={campaign.pk}"
    page = client.get(report_url)
    assert page.status_code == 200
    assert page.context["report_form"] is not None
    response = client.post(report_url, {"count": "3", "expected": "0", "reason": ""})
    assert response.status_code == 302
    assert member.changes.filter(action="colony_report").exists()
    assert member.rights_suspended is True


def test_suspended_rights_block_event_registration_and_confirmation(local_cms):
    manager, manager_client = account(
        "rights-event-manager", PermissionCode.EVENTS_MANAGE, PermissionCode.MEMBERS_READ,
    )
    manager_request = request_for(manager, manager_client)
    start = timezone.now() + timedelta(days=10)
    event = event_services.create_event(
        manager_request, title="Synthetischer Termin", starts_at=start,
        ends_at=start + timedelta(hours=1), audience="public", capacity=2,
    )
    event_services.publish_event(manager_request, event.pk)
    user, member, member_client = create_profile("rights-event-member")
    member.rights_suspended = True
    member.save(update_fields=["rights_suspended"])
    with pytest.raises(ValidationError) as error:
        event_services.register_self(request_for(user, member_client), event.pk)
    assert "Mitgliedsrechte ruhen" in str(error.value)
    response = member_client.post(reverse("events:detail", args=[event.pk]), {"action": "register"})
    assert response.status_code == 400
    assert "Mitgliedsrechte ruhen".encode() in response.content
    assert not Registration.objects.filter(event=event, member=member).exists()
    with pytest.raises(ValidationError) as error:
        event_services.confirm_member(manager_request, event.pk, member.pk)
    assert "Mitgliedsrechte" in str(error.value)
    assert not Registration.objects.filter(event=event, member=member).exists()
    # A suspended waiting member is not promoted automatically.
    first, first_member, first_client = create_profile("rights-event-first")
    second, second_member, second_client = create_profile("rights-event-second")
    event.capacity = 1
    event.save(update_fields=["capacity"])
    assert event_services.register_self(
        request_for(first, first_client), event.pk,
    ).state == "confirmed"
    assert event_services.register_self(
        request_for(second, second_client), event.pk,
    ).state == "waiting"
    second_member.rights_suspended = True
    second_member.save(update_fields=["rights_suspended"])
    event_services.cancel_self(request_for(first, first_client), event.pk)
    assert Registration.objects.get(event=event, member=second_member).state == "waiting"
