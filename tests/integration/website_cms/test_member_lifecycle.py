from datetime import date, timedelta

import pytest
from django.test import Client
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
    actor, manager = account("lifecycle-manager", PermissionCode.MEMBERS_MANAGE,
                             PermissionCode.MEMBER_LIFECYCLE_MANAGE)
    user = User.objects.create_user("ended-member@example.invalid", password="Synthetic life test 42!")
    member = create_member(actor, user=user)
    grant = DirectPermissionGrant.objects.create(user=user, permission=PermissionCode.CONTENT_READ_INTERNAL)
    path = reverse("member_admin:lifecycle", kwargs={"key": member.pk})
    _, reader = account("lifecycle-reader", PermissionCode.MEMBERS_READ)
    today = timezone.localdate()
    values = payload(member, kind="exclude", effective_date=(today - timedelta(days=1)).isoformat())
    assert reader.post(path, values).status_code == 403
    _, contact_manager = account("lifecycle-contact-only", PermissionCode.MEMBERS_MANAGE)
    assert contact_manager.post(path, values).status_code == 403
    assert manager.post(path, values).status_code == 302
    assert member.status_periods.order_by("-valid_from").first().status == "excluded"
    grant.refresh_from_db()
    user.refresh_from_db()
    assert grant.revoked_at is not None
    assert user.mfa_epoch == 1 and not user.is_active
    assert member.lifecycle_events.get(kind="exclude").processed_at is not None
    former = Client()
    assert former.post(reverse("accounts:login"), {"username": user.email,
                      "password": "Synthetic life test 42!"}).status_code == 200
    assert former.get(reverse("accounts:home")).status_code == 302
    assert former.get(reverse("accounts:security")).status_code == 302
    assert former.get(reverse("accounts:profile")).status_code == 302
    assert manager.post(path, values).status_code == 400
    assert manager.post(path, payload(member, kind="rejoin", effective_date=today.isoformat(),
                                      membership_type=MembershipType.objects.get(key="PASSIVE").pk,
                                      late_entry_exception=True,
                                      late_entry_reason="Synthetische Ausnahme")).status_code == 302
    assert member.status_periods.order_by("-valid_from").first().status == "active"
    assert member.memberships.order_by("-valid_from").first().membership_type.key == "PASSIVE"
    user.refresh_from_db()
    assert not user.is_active  # real readmission requires explicit verified unlock
    assert former.get(reverse("accounts:home")).status_code == 302
    grant.refresh_from_db()
    assert grant.revoked_at is not None

def test_death_disables_account_but_preserves_identity(local_cms):
    actor, manager = account("death-manager", PermissionCode.MEMBERS_MANAGE,
                             PermissionCode.MEMBER_LIFECYCLE_MANAGE)
    user = User.objects.create_user("death-member@example.invalid", password="Synthetic life test 43!")
    member = create_member(actor, user=user)
    path = reverse("member_admin:lifecycle", kwargs={"key": member.pk})
    assert manager.post(path, payload(member, kind="death",
                                      effective_date=timezone.localdate().isoformat())).status_code == 302
    user.refresh_from_db()
    member.refresh_from_db()
    assert not user.is_active
    assert member.user_id == user.pk
    assert member.status_periods.order_by("-valid_from").first().status == "deceased"
    former = Client()
    assert former.post(reverse("accounts:login"), {"username": user.email,
                      "password": "Synthetic life test 43!"}).status_code == 200
    assert former.get(reverse("accounts:home")).status_code == 302


def test_recovery_authority_cannot_be_removed_by_lifecycle_manager(local_cms):
    from accounts.models import RoleAdministration

    actor, manager = account("recovery-target-manager", PermissionCode.MEMBERS_MANAGE,
                             PermissionCode.MEMBER_LIFECYCLE_MANAGE)
    target, _ = account("protected-recovery", PermissionCode.MEMBERS_READ)
    RoleAdministration.objects.create(user=target, recovery=True, can_manage=True, can_assign=True)
    member = create_member(actor, user=target)
    path = reverse("member_admin:lifecycle", kwargs={"key": member.pk})
    assert manager.post(path, payload(member, kind="death",
                                      effective_date=timezone.localdate().isoformat())).status_code == 403
    target.refresh_from_db()
    assert target.is_active
    assert RoleAdministration.objects.get(user=target).revoked_at is None
    assert not member.lifecycle_events.exists()


def test_lifecycle_shows_only_relevant_fields_and_explains_honorary(local_cms):
    actor, manager = account("lifecycle-ui-manager", PermissionCode.MEMBERS_MANAGE,
                             PermissionCode.MEMBER_LIFECYCLE_MANAGE)
    member = create_member(actor)
    path = reverse("member_admin:lifecycle", kwargs={"key": member.pk})
    response = manager.get(path)
    assert response.status_code == 200
    assert b'name="effective_date"' in response.content
    assert b'name="membership_type"' in response.content
    assert b'name="notice_date"' not in response.content
    assert response.context["form"].initial["effective_date"] == timezone.localdate()
    response = manager.get(path, {"vorgang": "resign"})
    assert b'name="notice_date"' in response.content
    assert b'name="effective_date"' not in response.content
    assert b'name="membership_type"' not in response.content
    response = manager.get(path, {"vorgang": "archive"})
    assert b'name="effective_date"' not in response.content
    assert b'name="notice_date"' not in response.content
    response = manager.get(path, {"vorgang": "honorary"})
    assert b"Hauptversammlung" in response.content
    assert b"Noch nicht freigegeben" in response.content
    assert response.context["form"] is None
    response = manager.post(path, payload(member, kind="honorary"))
    assert response.status_code == 400
    assert not member.honorary_awards.exists()
    assert not member.lifecycle_events.exists()
    future = timezone.localdate() + timedelta(days=1)
    response = manager.post(path, payload(member, kind="type_change", effective_date=future.isoformat(),
                                         membership_type=MembershipType.objects.get(key="PASSIVE").pk))
    assert response.status_code == 400
    assert "Zukunft" in response.context["form"].errors["effective_date"][0]
    assert not member.lifecycle_events.exists()
    response = manager.post(path, payload(member, kind="type_change",
                                         effective_date=timezone.localdate().isoformat(),
                                         membership_type=MembershipType.objects.get(key="PASSIVE").pk))
    assert response.status_code == 302
    assert member.memberships.order_by("-valid_from").first().membership_type.key == "PASSIVE"


@pytest.mark.parametrize("days_ago", [0, 10])
@pytest.mark.parametrize("kind", ["type_change", "death", "exclude", "dissolve"])
def test_lifecycle_same_effective_day_preserves_history(local_cms, kind, days_ago):
    from members.selectors import membership_snapshot

    actor, manager = account("same-day-manager", PermissionCode.MEMBERS_MANAGE,
                             PermissionCode.MEMBER_LIFECYCLE_MANAGE)
    user = User.objects.create_user("same-day-member@example.invalid", password="Synthetic life test 44!")
    member = create_member(actor, user=user)
    day = timezone.localdate() - timedelta(days=days_ago)
    member.memberships.update(valid_from=day)
    member.status_periods.update(valid_from=day)
    path = reverse("member_admin:lifecycle", kwargs={"key": member.pk})
    data = {"kind": kind, "effective_date": day.isoformat()}
    if kind == "type_change":
        data["membership_type"] = MembershipType.objects.get(key="PASSIVE").pk
    assert manager.post(path, payload(member, **data)).status_code == 302
    original = member.memberships.get(superseded=True)
    assert original.valid_from == original.valid_until == day
    snapshot = membership_snapshot(member, day)
    user.refresh_from_db()
    if kind == "type_change":
        assert snapshot["membership"].membership_type.key == "PASSIVE"
        assert snapshot["status"].status == "active"
        assert user.is_active
        assert member.changes.get(action="lifecycle").details["old_type_id"] == original.membership_type_id
    else:
        assert snapshot["membership"] is None
        assert snapshot["status"].status == lifecycle.END_STATES[kind]
        assert member.status_periods.get(superseded=True).valid_until == day
        assert not user.is_active
        if kind == "exclude":
            assert manager.post(path, payload(member, kind="appeal", effective_date=day.isoformat())).status_code == 302
            assert manager.post(path, payload(member, kind="rejoin", effective_date=day.isoformat(),
                                             membership_type=MembershipType.objects.get(key="ORDINARY").pk,
                                             late_entry_exception=True,
                                             late_entry_reason="Synthetische Ausnahme")).status_code == 302
            assert membership_snapshot(member, day)["status"].status == "active"
            assert member.status_periods.filter(superseded=True).count() == 2


def test_retroactive_change_cannot_overwrite_later_type(local_cms):
    actor, manager = account("retro-manager", PermissionCode.MEMBERS_MANAGE,
                             PermissionCode.MEMBER_LIFECYCLE_MANAGE)
    member = create_member(actor)
    path = reverse("member_admin:lifecycle", kwargs={"key": member.pk})
    today = timezone.localdate()
    change = today - timedelta(days=5)
    assert manager.post(path, payload(member, kind="type_change", effective_date=change.isoformat(),
                                     membership_type=MembershipType.objects.get(key="PASSIVE").pk)).status_code == 302
    assert manager.post(path, payload(member, kind="death",
                                     effective_date=(change - timedelta(days=1)).isoformat())).status_code == 400
    assert member.lifecycle_events.count() == 1
    assert member.status_periods.get().status == "active"


def test_backdated_resignation_uses_original_notice_date(local_cms):
    from members.selectors import membership_snapshot

    actor, manager = account("retro-resign-manager", PermissionCode.MEMBERS_MANAGE,
                             PermissionCode.MEMBER_LIFECYCLE_MANAGE)
    user = User.objects.create_user("retro-resign-member@example.invalid", password="Synthetic life test 45!")
    member = create_member(actor, user=user)
    boundary = date(timezone.localdate().year, 1, 1)
    notice = date(boundary.year - 1, 9, 30)
    member.memberships.update(valid_from=notice - timedelta(days=30))
    member.status_periods.update(valid_from=notice - timedelta(days=30))
    grant = DirectPermissionGrant.objects.create(user=user, permission=PermissionCode.CONTENT_READ_INTERNAL)
    path = reverse("member_admin:lifecycle", kwargs={"key": member.pk})
    assert manager.post(path, payload(member, kind="resign", notice_date=notice.isoformat())).status_code == 302
    event = member.lifecycle_events.get(kind="resign")
    assert event.notice_date == notice and event.effective_date == boundary
    assert event.processed_at is not None
    assert membership_snapshot(member, boundary - timedelta(days=1))["status"].status == "active"
    assert membership_snapshot(member, boundary)["membership"] is None
    assert membership_snapshot(member, boundary)["status"].status == "ended"
    grant.refresh_from_db()
    user.refresh_from_db()
    assert grant.revoked_at is not None and not user.is_active


@pytest.mark.parametrize("days_ago", [0, 10])
def test_unclassified_member_can_change_to_regular_type(local_cms, days_ago):
    from members.selectors import membership_snapshot

    actor, manager = account("unclassified-manager", PermissionCode.MEMBERS_MANAGE,
                             PermissionCode.MEMBER_LIFECYCLE_MANAGE)
    member = create_member(actor)
    legacy = MembershipType.objects.create(key="CUSTOM-LEGACY", name="Altbestand Test")
    day = timezone.localdate() - timedelta(days=days_ago)
    member.memberships.update(membership_type=legacy, valid_from=day)
    member.status_periods.update(valid_from=day)
    other = Member.objects.create(member_number="IV-OTHER-LEGACY", given_names="Demo", family_name="Andere")
    other_period = Membership.objects.create(member=other, membership_type=legacy, valid_from=day, recorded_by=actor)
    path = reverse("member_admin:lifecycle", kwargs={"key": member.pk})
    assert b"noch keine Satzungszuordnung" in manager.get(path).content
    passive = MembershipType.objects.get(key="PASSIVE")
    assert manager.post(path, payload(member, kind="type_change", effective_date=day.isoformat(),
                                     membership_type=passive.pk)).status_code == 302
    assert membership_snapshot(member, day)["membership"].membership_type_id == passive.pk
    assert member.memberships.get(superseded=True).membership_type_id == legacy.pk
    audit = member.changes.get(action="lifecycle").details
    assert audit["old_statutory_class"] == "unclassified"
    assert audit["new_statutory_class"] == "passive"
    assert not member.honorary_awards.exists()
    legacy.refresh_from_db()
    other_period.refresh_from_db()
    assert legacy.statutory_class == "unclassified"
    assert other_period.membership_type_id == legacy.pk and other_period.valid_until is None


def test_honorary_source_and_unclassified_target_remain_protected(local_cms):
    actor, manager = account("protected-type-manager", PermissionCode.MEMBERS_MANAGE,
                             PermissionCode.MEMBER_LIFECYCLE_MANAGE)
    member = create_member(actor)
    path = reverse("member_admin:lifecycle", kwargs={"key": member.pk})
    today = timezone.localdate().isoformat()
    legacy = MembershipType.objects.create(key="CUSTOM-UNKNOWN", name="Ungeklärter Testtyp")
    honorary = MembershipType.objects.get(key="HONORARY")
    for target in (legacy, honorary):
        response = manager.post(path, payload(member, kind="type_change", effective_date=today,
                                             membership_type=target.pk))
        assert response.status_code == 400
        assert "membership_type" in response.context["form"].errors
    member.memberships.update(membership_type=honorary)
    passive = MembershipType.objects.get(key="PASSIVE")
    response = manager.post(path, payload(member, kind="type_change", effective_date=today,
                                         membership_type=passive.pk))
    assert response.status_code == 400
    assert b"bestehende Ehrenmitgliedschaft" in response.content
    assert not member.lifecycle_events.exists()
    assert member.memberships.get().membership_type_id == honorary.pk


@pytest.mark.parametrize("days_ago", [0, 10])
def test_erroneous_death_correction_restores_original_periods(local_cms, days_ago):
    from members.selectors import membership_snapshot

    actor, manager = account("death-correction-manager", PermissionCode.MEMBERS_MANAGE,
                             PermissionCode.MEMBER_LIFECYCLE_MANAGE)
    user = User.objects.create_user("death-correction-target@example.invalid", password="Synthetic correction 93!")
    member = create_member(actor, user=user)
    day = timezone.localdate() - timedelta(days=days_ago)
    member.memberships.update(valid_from=day)
    member.status_periods.update(valid_from=day)
    original_type = member.memberships.get()
    original_status = member.status_periods.get()
    grant = DirectPermissionGrant.objects.create(user=user, permission=PermissionCode.CONTENT_READ_INTERNAL)
    path = reverse("member_admin:lifecycle", kwargs={"key": member.pk})
    assert manager.post(path, payload(member, kind="death", effective_date=day.isoformat())).status_code == 302
    death = member.lifecycle_events.get(kind="death")
    page = manager.get(path, {"vorgang": "death"})
    assert b"Todesfall korrigieren" in page.content
    assert b'name="effective_date"' not in page.content
    assert b'name="membership_type"' not in page.content
    assert b'name="reactivate_account"' not in page.content
    _, reader = account("death-correction-reader", PermissionCode.MEMBERS_READ)
    assert reader.post(path, payload(member, kind="death_correct")).status_code == 403
    assert manager.post(path, payload(member, kind="death_correct", reactivate_account="on")).status_code == 403
    data = payload(member, kind="death_correct")
    assert manager.post(path, data).status_code == 302
    assert manager.post(path, data).status_code == 400
    correction = member.lifecycle_events.get(kind="death_correct")
    assert correction.related_event_id == death.pk and correction.effective_date == day
    snapshot = membership_snapshot(member, day)
    assert snapshot["membership"].pk == original_type.pk
    assert snapshot["status"].pk == original_status.pk and snapshot["status"].status == "active"
    assert member.status_periods.get(status="deceased").superseded
    assert member.memberships.count() == 1
    user.refresh_from_db()
    grant.refresh_from_db()
    assert not user.is_active and grant.revoked_at is not None
    assert manager.post(path, payload(member, kind="death_correct")).status_code == 400


def test_archived_death_cannot_be_silently_corrected(local_cms):
    actor, manager = account("archive-correction-manager", PermissionCode.MEMBERS_MANAGE,
                             PermissionCode.MEMBER_LIFECYCLE_MANAGE)
    member = create_member(actor)
    path = reverse("member_admin:lifecycle", kwargs={"key": member.pk})
    assert manager.post(path, payload(member, kind="death", effective_date=timezone.localdate().isoformat())).status_code == 302
    assert manager.post(path, payload(member, kind="archive")).status_code == 302
    assert manager.post(path, payload(member, kind="death_correct")).status_code == 400
    assert member.lifecycle_events.count() == 2


@pytest.mark.parametrize("legacy", [False, True])
def test_death_correction_explicit_recovery_unlock(local_cms, legacy):
    from accounts import invitations, role_admin
    from accounts.models import Role, RoleAssignment, RoleControl, RolePermission

    actor, manager = account("death-unlock-root", PermissionCode.MEMBERS_MANAGE,
                             PermissionCode.MEMBER_LIFECYCLE_MANAGE, PermissionCode.MEMBER_ACCOUNTS_READ)
    role_admin.bootstrap_local(actor.email)
    _, token = invitations.issue("death-unlock-target@example.invalid")
    password = "Synthetic death correction password 92!"
    user = invitations.accept(invitations.token_digest(token), password)
    member = create_member(actor, user=user)
    member.contact_email = user.email
    member.save(update_fields=["contact_email"])
    role = Role.objects.create(name="Sichere Test-Grundrolle")
    RolePermission.objects.create(role=role, permission=PermissionCode.CONTENT_READ_INTERNAL)
    RoleControl.objects.filter(pk=1).update(member_base_role=role)
    old_grant = RoleAssignment.objects.create(user=user, role=role)
    path = reverse("member_admin:lifecycle", kwargs={"key": member.pk})
    assert manager.post(path, payload(member, kind="death", effective_date=timezone.localdate().isoformat())).status_code == 302
    death = member.lifecycle_events.get(kind="death")
    if legacy:
        member.changes.filter(action="lifecycle_access_revoked").update(details={"event": death.pk})
    assert b'name="reactivate_account"' in manager.get(path, {"vorgang": "death"}).content
    assert manager.post(path, payload(member, kind="death_correct", reactivate_account="on")).status_code == 302
    user.refresh_from_db()
    old_grant.refresh_from_db()
    assert user.is_active and user.mfa_epoch == 2
    assert old_grant.revoked_at is not None
    assert RoleAssignment.objects.filter(user=user, automatic_member_role=True, revoked_at__isnull=True).count() == 1
    assert member.changes.get(action="lifecycle", details__kind="death_correct").details["account_reactivated"]
    assert Client().post(reverse("accounts:login"), {"username": user.email, "password": password}).status_code == 302


def test_death_correction_refuses_unlock_of_previously_disabled_account(local_cms):
    from accounts import role_admin

    actor, manager = account("death-disabled-root", PermissionCode.MEMBERS_MANAGE,
                             PermissionCode.MEMBER_LIFECYCLE_MANAGE, PermissionCode.MEMBER_ACCOUNTS_READ)
    role_admin.bootstrap_local(actor.email)
    user = User.objects.create_user("death-disabled-target@example.invalid", password="Synthetic correction 93!",
                                   is_active=False)
    member = create_member(actor, user=user)
    path = reverse("member_admin:lifecycle", kwargs={"key": member.pk})
    assert manager.post(path, payload(member, kind="death", effective_date=timezone.localdate().isoformat())).status_code == 302
    assert manager.post(path, payload(member, kind="death_correct", reactivate_account="on")).status_code == 400
    assert member.status_periods.get(status="deceased").superseded is False
    assert member.lifecycle_events.count() == 1
    assert manager.post(path, payload(member, kind="death_correct")).status_code == 302
    user.refresh_from_db()
    assert not user.is_active


def test_pending_erroneous_resignation_correction_keeps_access_and_history(local_cms):
    from members.selectors import membership_snapshot

    actor, manager = account("resign-correction-manager", PermissionCode.MEMBERS_MANAGE,
                             PermissionCode.MEMBER_LIFECYCLE_MANAGE)
    user = User.objects.create_user("resign-correction-target@example.invalid", password="Synthetic correction 93!")
    member = create_member(actor, user=user)
    grant = DirectPermissionGrant.objects.create(user=user, permission=PermissionCode.CONTENT_READ_INTERNAL)
    original_type = member.memberships.get()
    original_status = member.status_periods.get()
    today = timezone.localdate()
    path = reverse("member_admin:lifecycle", kwargs={"key": member.pk})
    assert manager.post(path, payload(member, kind="resign", notice_date=today.isoformat())).status_code == 302
    event = member.lifecycle_events.get(kind="resign")
    assert event.processed_at is None and event.effective_date > today
    page = manager.get(path, {"vorgang": "resign_correct"})
    assert page.status_code == 200 and b"Korrektur" in page.content
    assert b'name="notice_date"' not in page.content
    _, reader = account("resign-correction-reader", PermissionCode.MEMBERS_READ)
    data = payload(member, kind="resign_correct")
    assert reader.post(path, data).status_code == 403
    assert manager.post(path, {**data, "confirm": ""}).status_code == 400
    assert manager.post(path, data).status_code == 302
    event.refresh_from_db()
    assert event.processed_at is not None
    correction = member.lifecycle_events.get(kind="resign_correct")
    assert correction.related_event_id == event.pk
    snapshot = membership_snapshot(member, event.effective_date)
    assert snapshot["membership"].pk == original_type.pk
    assert snapshot["status"].pk == original_status.pk
    assert member.status_periods.get(status="ended").superseded
    assert not member.changes.filter(action="lifecycle_access_revoked").exists()
    assert lifecycle.process_due() == 0
    assert manager.post(path, data).status_code == 400
    user.refresh_from_db()
    grant.refresh_from_db()
    assert user.mfa_epoch == 0 and user.is_active and grant.revoked_at is None
    assert manager.post(path, payload(member, kind="resign", notice_date=today.isoformat())).status_code == 302


def test_effective_resignation_is_not_correctable_by_pending_workflow(local_cms):
    actor, manager = account("resign-effective-manager", PermissionCode.MEMBERS_MANAGE,
                             PermissionCode.MEMBER_LIFECYCLE_MANAGE)
    member = create_member(actor)
    notice = date(timezone.localdate().year - 1, 9, 30)
    member.memberships.update(valid_from=notice - timedelta(days=1))
    member.status_periods.update(valid_from=notice - timedelta(days=1))
    path = reverse("member_admin:lifecycle", kwargs={"key": member.pk})
    assert manager.post(path, payload(member, kind="resign", notice_date=notice.isoformat())).status_code == 302
    assert manager.post(path, payload(member, kind="resign_correct")).status_code == 400
    assert member.lifecycle_events.count() == 1


@pytest.mark.parametrize("kind", ["type_change", "exclude", "dissolve", "resign"])
def test_correct_effective_event_preserves_history_and_no_grant_resurrection(local_cms, kind):
    from members.selectors import membership_snapshot

    actor, manager = account("event-correction-manager", PermissionCode.MEMBERS_MANAGE,
                             PermissionCode.MEMBER_LIFECYCLE_MANAGE)
    user = User.objects.create_user("event-correction-target@example.invalid", password="Synthetic correction 93!")
    member = create_member(actor, user=user)
    day = timezone.localdate() - timedelta(days=5)
    data = {"kind": kind, "effective_date": day.isoformat()}
    if kind == "resign":
        day = date(timezone.localdate().year, 1, 1)
        notice = date(day.year - 1, 9, 30)
        member.memberships.update(valid_from=notice - timedelta(days=1))
        member.status_periods.update(valid_from=notice - timedelta(days=1))
        data = {"kind": kind, "notice_date": notice.isoformat()}
    elif kind == "type_change":
        data["membership_type"] = MembershipType.objects.get(key="PASSIVE").pk
    original = member.memberships.get()
    original_status = member.status_periods.get()
    grant = DirectPermissionGrant.objects.create(user=user, permission=PermissionCode.CONTENT_READ_INTERNAL)
    path = reverse("member_admin:lifecycle", kwargs={"key": member.pk})
    assert manager.post(path, payload(member, **data)).status_code == 302
    event = member.lifecycle_events.get(kind=kind)
    assert manager.get(path, {"vorgang": "event_correct"}).status_code == 200
    _, reader = account("event-correction-reader", PermissionCode.MEMBERS_READ)
    values = payload(member, kind="event_correct")
    assert reader.post(path, values).status_code == 403
    assert manager.post(path, values).status_code == 302
    assert manager.post(path, values).status_code == 400
    assert member.lifecycle_events.get(kind="event_correct").related_event_id == event.pk
    snapshot = membership_snapshot(member, day)
    assert snapshot["membership"].pk == original.pk
    assert snapshot["status"].pk == original_status.pk
    grant.refresh_from_db()
    user.refresh_from_db()
    assert (grant.revoked_at is None) == (kind == "type_change")
    assert user.is_active == (kind == "type_change")
    assert user.mfa_epoch == (0 if kind == "type_change" else 1)
    assert lifecycle.latest_uncorrected(member) is None


def test_correction_of_archive_rejoin_and_appeal_can_unwind_in_order(local_cms):
    from members.selectors import membership_snapshot

    actor, manager = account("unwind-manager", PermissionCode.MEMBERS_MANAGE,
                             PermissionCode.MEMBER_LIFECYCLE_MANAGE)
    user = User.objects.create_user("unwind-target@example.invalid", password="Synthetic correction 93!")
    member = create_member(actor, user=user)
    path = reverse("member_admin:lifecycle", kwargs={"key": member.pk})
    today = timezone.localdate()
    assert manager.post(path, payload(member, kind="exclude", effective_date=today.isoformat())).status_code == 302
    assert manager.post(path, payload(member, kind="appeal", effective_date=today.isoformat())).status_code == 302
    assert manager.post(path, payload(member, kind="archive")).status_code == 302
    member.refresh_from_db()
    archived = member.archived_at
    assert archived is not None
    assert manager.post(path, payload(member, kind="rejoin", effective_date=today.isoformat(),
                                     membership_type=MembershipType.objects.get(key="PASSIVE").pk,
                                     late_entry_exception=True,
                                     late_entry_reason="Synthetische Ausnahme")).status_code == 302
    member.refresh_from_db()
    grant = DirectPermissionGrant.objects.create(user=user, permission=PermissionCode.CONTENT_READ_INTERNAL,
                                                 valid_from=timezone.now() + timedelta(days=1))
    assert manager.post(path, payload(member, kind="event_correct")).status_code == 302
    member.refresh_from_db()
    grant.refresh_from_db()
    assert grant.revoked_at is not None and member.archived_at == archived
    assert membership_snapshot(member, today)["status"].status == "excluded"
    assert manager.post(path, payload(member, kind="event_correct")).status_code == 302
    member.refresh_from_db()
    assert member.archived_at is None
    assert manager.post(path, payload(member, kind="event_correct")).status_code == 302
    assert lifecycle.latest_uncorrected(member).kind == "exclude"
    assert manager.post(path, payload(member, kind="event_correct")).status_code == 302
    assert membership_snapshot(member, today)["status"].status == "active"
    grant.refresh_from_db()
    assert grant.revoked_at is not None
    assert member.lifecycle_events.filter(kind="event_correct").count() == 4


def test_legacy_typ_change_without_prior_end_evidence_fails_closed(local_cms):
    actor, manager = account("legacy-correction-manager", PermissionCode.MEMBERS_MANAGE,
                             PermissionCode.MEMBER_LIFECYCLE_MANAGE)
    member = create_member(actor)
    path = reverse("member_admin:lifecycle", kwargs={"key": member.pk})
    today = timezone.localdate()
    assert manager.post(path, payload(member, kind="type_change", effective_date=today.isoformat(),
                                     membership_type=MembershipType.objects.get(key="PASSIVE").pk)).status_code == 302
    audit = member.changes.get(action="lifecycle")
    audit.details.pop("prior_membership_end")
    audit.save(update_fields=["details"])
    page = manager.post(path, payload(member, kind="event_correct"))
    assert page.status_code == 400
    assert b"Altvorgang" in page.content
    assert member.lifecycle_events.count() == 1
    assert member.memberships.filter(superseded=False, valid_until__isnull=True).get().membership_type.key == "PASSIVE"


def test_archive_correction_allows_death_correction_without_unlock(local_cms):
    actor, manager = account("death-unarchive-manager", PermissionCode.MEMBERS_MANAGE,
                             PermissionCode.MEMBER_LIFECYCLE_MANAGE)
    user = User.objects.create_user("death-unarchive-target@example.invalid", password="Synthetic correction 93!")
    member = create_member(actor, user=user)
    path = reverse("member_admin:lifecycle", kwargs={"key": member.pk})
    assert manager.post(path, payload(member, kind="death", effective_date=timezone.localdate().isoformat())).status_code == 302
    assert manager.post(path, payload(member, kind="archive")).status_code == 302
    member.refresh_from_db()
    assert manager.post(path, payload(member, kind="event_correct")).status_code == 302
    member.refresh_from_db()
    assert manager.post(path, payload(member, kind="death_correct")).status_code == 302
    user.refresh_from_db()
    assert not user.is_active


@pytest.mark.parametrize("days_ago", [0, 10])
def test_correct_same_day_type_change_restores_original_finite_end(local_cms, days_ago):
    from members.selectors import membership_snapshot

    actor, manager = account("same-day-type-correction", PermissionCode.MEMBERS_MANAGE,
                             PermissionCode.MEMBER_LIFECYCLE_MANAGE)
    member = create_member(actor)
    day = timezone.localdate() - timedelta(days=days_ago)
    original_end = timezone.localdate() + timedelta(days=30)
    member.memberships.update(valid_from=day, valid_until=original_end)
    member.status_periods.update(valid_from=day)
    original = member.memberships.get()
    path = reverse("member_admin:lifecycle", kwargs={"key": member.pk})
    assert manager.post(path, payload(member, kind="type_change", effective_date=day.isoformat(),
                                     membership_type=MembershipType.objects.get(key="PASSIVE").pk)).status_code == 302
    assert manager.post(path, payload(member, kind="event_correct")).status_code == 302
    original.refresh_from_db()
    assert original.valid_until == original_end and not original.superseded
    assert membership_snapshot(member, day)["membership"].pk == original.pk
    assert membership_snapshot(member, original_end)["membership"] is None
    assert member.memberships.filter(superseded=True).count() == 1


def test_rejoin_correction_protects_technical_authority(local_cms):
    from accounts.models import RoleAdministration
    from members.selectors import membership_snapshot

    actor, manager = account("rejoin-protection-manager", PermissionCode.MEMBERS_MANAGE,
                             PermissionCode.MEMBER_LIFECYCLE_MANAGE)
    user = User.objects.create_user("rejoin-protection-target@example.invalid", password="Synthetic correction 93!")
    member = create_member(actor, user=user)
    path = reverse("member_admin:lifecycle", kwargs={"key": member.pk})
    today = timezone.localdate()
    assert manager.post(path, payload(member, kind="exclude", effective_date=today.isoformat())).status_code == 302
    assert manager.post(path, payload(member, kind="rejoin", effective_date=today.isoformat(),
                                     membership_type=MembershipType.objects.get(key="ORDINARY").pk,
                                     late_entry_exception=True,
                                     late_entry_reason="Synthetische Ausnahme")).status_code == 302
    authority = RoleAdministration.objects.create(user=user, recovery=True, can_manage=True, can_assign=True)
    future = DirectPermissionGrant.objects.create(user=user, permission=PermissionCode.CONTENT_READ_INTERNAL,
                                                  valid_from=timezone.now() + timedelta(days=1))
    assert manager.post(path, payload(member, kind="event_correct")).status_code == 403
    authority.refresh_from_db()
    future.refresh_from_db()
    assert authority.revoked_at is None and future.revoked_at is None
    assert membership_snapshot(member, today)["status"].status == "active"
    assert not member.lifecycle_events.filter(kind="event_correct").exists()


@pytest.mark.parametrize("kind", ["exclude", "dissolve", "resign"])
@pytest.mark.parametrize("previously_locked", [False, True])
def test_termination_correction_recovery_unlock(local_cms, kind, previously_locked):
    from accounts import invitations, role_admin
    from accounts.reset_tokens import token_generator

    actor, manager = account("termination-recovery", PermissionCode.MEMBERS_MANAGE,
                             PermissionCode.MEMBER_LIFECYCLE_MANAGE, PermissionCode.MEMBER_ACCOUNTS_READ)
    role_admin.bootstrap_local(actor.email)
    _, token = invitations.issue("termination-correction@example.invalid")
    password = "Synthetic termination correction 92!"
    user = invitations.accept(invitations.token_digest(token), password)
    member = create_member(actor, user=user)
    member.contact_email = user.email
    member.save(update_fields=["contact_email"])
    if previously_locked:
        user.is_active = False
        user.save(update_fields=["is_active"])
    reset = token_generator.make_token(user)
    grant = DirectPermissionGrant.objects.create(user=user, permission=PermissionCode.CONTENT_READ_INTERNAL)
    path = reverse("member_admin:lifecycle", kwargs={"key": member.pk})
    data = {"kind": kind, "effective_date": timezone.localdate().isoformat()}
    if kind == "resign":
        notice = date(timezone.localdate().year - 1, 9, 30)
        member.memberships.update(valid_from=notice - timedelta(days=1))
        member.status_periods.update(valid_from=notice - timedelta(days=1))
        data = {"kind": kind, "notice_date": notice.isoformat()}
    assert manager.post(path, payload(member, **data)).status_code == 302
    user.refresh_from_db()
    assert not user.is_active and not token_generator.check_token(user, reset)
    assert b'name="reactivate_account"' in manager.get(path, {"vorgang": "event_correct"}).content
    values = payload(member, kind="event_correct", reactivate_account="on")
    _, ordinary = account("termination-no-recovery", PermissionCode.MEMBERS_MANAGE,
                          PermissionCode.MEMBER_LIFECYCLE_MANAGE, PermissionCode.MEMBER_ACCOUNTS_READ)
    assert ordinary.post(path, values).status_code == 403
    response = manager.post(path, values)
    if previously_locked:
        assert response.status_code == 400
        assert manager.post(path, payload(member, kind="event_correct")).status_code == 302
    else:
        assert response.status_code == 302
    user.refresh_from_db()
    grant.refresh_from_db()
    assert user.is_active == (not previously_locked)
    assert grant.revoked_at is not None
    assert Client().post(reverse("accounts:login"), {"username": user.email, "password": password}).status_code == (
        200 if previously_locked else 302
    )


def test_due_resignation_blocks_login_before_scheduler(local_cms):
    from unittest.mock import patch

    from accounts.reset_tokens import token_generator

    actor, manager = account("due-termination-manager", PermissionCode.MEMBERS_MANAGE,
                             PermissionCode.MEMBER_LIFECYCLE_MANAGE)
    password = "Synthetic due termination test 42!"
    user = User.objects.create_user("due-termination@example.invalid", password=password)
    member = create_member(actor, user=user)
    path = reverse("member_admin:lifecycle", kwargs={"key": member.pk})
    assert manager.post(path, payload(member, kind="resign", notice_date=timezone.localdate().isoformat())).status_code == 302
    event = member.lifecycle_events.get(kind="resign")
    old_session = Client()
    old_session.force_login(user)
    reset = token_generator.make_token(user)
    assert Client().post(reverse("accounts:login"), {"username": user.email, "password": password}).status_code == 302
    with patch("django.utils.timezone.localdate", return_value=event.effective_date):
        assert Client().post(reverse("accounts:login"), {"username": user.email, "password": password}).status_code == 200
        assert old_session.get(reverse("accounts:home")).status_code == 302
        assert lifecycle.process_due() == 1
        assert lifecycle.process_due() == 0
    user.refresh_from_db()
    assert not user.is_active and not token_generator.check_token(user, reset)


def test_termination_rolls_back_periods_account_grants_and_audit(local_cms, monkeypatch):
    from accounts.models import RoleAuditEvent
    from members.models import MemberChange

    actor, manager = account("lifecycle-rollback", PermissionCode.MEMBERS_MANAGE,
                             PermissionCode.MEMBER_LIFECYCLE_MANAGE)
    user = User.objects.create_user("rollback-target@example.invalid", password="Synthetic life test 44!")
    member = create_member(actor, user=user)
    grant = DirectPermissionGrant.objects.create(user=user, permission=PermissionCode.CONTENT_READ_INTERNAL)
    before = lifecycle.revision(member)
    before_audit = set(MemberChange.objects.filter(member=member).values_list("pk", flat=True))
    before_roles = set(RoleAuditEvent.objects.filter(target_user=user).values_list("pk", flat=True))
    epoch = user.mfa_epoch
    original = lifecycle.end_access

    def fail_after_revocation(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("synthetic transaction failure")

    monkeypatch.setattr(lifecycle, "end_access", fail_after_revocation)
    path = reverse("member_admin:lifecycle", kwargs={"key": member.pk})
    with pytest.raises(RuntimeError, match="synthetic transaction failure"):
        manager.post(path, payload(member, kind="exclude", effective_date=timezone.localdate().isoformat()))

    member.refresh_from_db()
    user.refresh_from_db()
    grant.refresh_from_db()
    assert lifecycle.revision(member) == before
    assert user.is_active and user.mfa_epoch == epoch
    assert grant.revoked_at is None
    assert not member.lifecycle_events.exists()
    assert set(MemberChange.objects.filter(member=member).values_list("pk", flat=True)) == before_audit
    assert set(RoleAuditEvent.objects.filter(target_user=user).values_list("pk", flat=True)) == before_roles


def test_failed_type_correction_preserves_original_event_and_periods(local_cms, monkeypatch):
    from members.models import MemberChange

    actor, manager = account("correction-rollback", PermissionCode.MEMBERS_MANAGE,
                             PermissionCode.MEMBER_LIFECYCLE_MANAGE)
    member = create_member(actor)
    path = reverse("member_admin:lifecycle", kwargs={"key": member.pk})
    manager.post(path, payload(member, kind="type_change", effective_date=timezone.localdate().isoformat(),
                               membership_type=MembershipType.objects.get(key="PASSIVE").pk))
    event = member.lifecycle_events.get(kind="type_change")
    before = lifecycle.revision(member)
    before_audit = set(MemberChange.objects.filter(member=member).values_list("pk", flat=True))
    original = lifecycle.record

    def fail_after_record(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("synthetic correction failure")

    monkeypatch.setattr(lifecycle, "record", fail_after_record)
    with pytest.raises(RuntimeError, match="synthetic correction failure"):
        manager.post(path, payload(member, kind="event_correct"))

    member.refresh_from_db()
    assert lifecycle.revision(member) == before
    assert lifecycle.latest_uncorrected(member).pk == event.pk
    assert not member.lifecycle_events.filter(kind="event_correct").exists()
    assert set(MemberChange.objects.filter(member=member).values_list("pk", flat=True)) == before_audit
