from datetime import timedelta

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from accounts import invitations, mfa, role_admin
from accounts.models import DirectPermissionGrant, RoleAdministration
from accounts.permissions import PermissionCode
from accounts.reset_tokens import token_generator
from members import member_accounts
from members.models import Member, Membership, MembershipStatusPeriod, MembershipType

from .helpers import account

pytestmark = pytest.mark.django_db

PASSWORD = "Synthetic account access test password 42!"
CODES = (PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBER_ACCOUNTS_READ,
         PermissionCode.MEMBER_ACCOUNTS_MANAGE)


def target(actor, status="active"):
    _, token = invitations.issue("account-control-target@example.invalid")
    user = invitations.accept(invitations.token_digest(token), PASSWORD)
    member = Member.objects.create(member_number="IV-account-control", given_names="Demo",
                                   family_name="Biene", user=user, contact_email=user.email)
    day = timezone.localdate()
    if status == "active":
        Membership.objects.create(member=member, membership_type=MembershipType.objects.get(key="ORDINARY"),
                                  valid_from=day, recorded_by=actor)
    MembershipStatusPeriod.objects.create(member=member, status=status, valid_from=day, recorded_by=actor)
    return member, user


def path(member):
    return reverse("member_admin:account_access", kwargs={"key": member.pk})


def detail(member):
    return reverse("member_admin:detail", kwargs={"key": member.pk})


def payload(member, user, action, **changes):
    return {"action": action, "expected": member_accounts.revision(member, user),
            "reason": "Synthetische Prüfung", "confirm": "on", **changes}


def test_manual_lock_unlock_keeps_membership_and_revokes_sessions_and_reset_tokens(local_cms):
    actor, manager = account("account-control-manager", *CODES)
    member, user = target(actor)
    original = member.memberships.get().pk
    live = DirectPermissionGrant.objects.create(user=user, permission=PermissionCode.CONTENT_READ_INTERNAL)
    revoked = DirectPermissionGrant.objects.create(user=user, permission=PermissionCode.DOWNLOADS_READ_INTERNAL,
                                                  revoked_at=timezone.now())
    old_session = Client()
    old_session.force_login(user)
    token = token_generator.make_token(user)
    assert b'data-action="lock"' in manager.get(detail(member)).content
    assert b"account-access-button" in manager.get(detail(member)).content
    assert b"Konto sperren" in manager.get(detail(member)).content
    assert manager.get(path(member)).status_code == 405
    data = payload(member, user, "lock")
    assert manager.post(path(member), {**data, "confirm": ""}).status_code == 302
    user.refresh_from_db()
    assert user.is_active
    assert manager.post(path(member), data).url == detail(member) + "#member-online-account"
    user.refresh_from_db()
    assert not user.is_active and user.mfa_epoch == 1
    assert b'data-action="unlock"' in manager.get(detail(member)).content
    assert b"Konto entsperren" in manager.get(detail(member)).content
    assert Client().post(reverse("accounts:login"), {"username": user.email, "password": PASSWORD}).status_code == 200
    assert manager.post(path(member), data).status_code == 302
    assert member.changes.filter(action="account_locked").count() == 1
    assert manager.post(path(member), payload(member, user, "unlock")).status_code == 302
    user.refresh_from_db()
    live.refresh_from_db()
    revoked.refresh_from_db()
    assert user.is_active and user.mfa_epoch == 2
    assert member.memberships.get().pk == original
    assert member.status_periods.get().status == "active"
    assert live.revoked_at is None and revoked.revoked_at is not None
    assert not token_generator.check_token(user, token)
    assert old_session.get(reverse("accounts:home")).status_code == 302
    assert Client().post(reverse("accounts:login"), {"username": user.email, "password": PASSWORD}).status_code == 302
    assert member.changes.get(action="account_unlocked").details["reason"] == "Synthetische Prüfung"


def test_account_access_permissions_and_csrf(local_cms):
    actor, manager = account("account-control-owner", *CODES)
    member, user = target(actor)
    data = payload(member, user, "lock")
    for index, missing in enumerate(CODES):
        _, client = account(f"account-control-missing-{index}", *(code for code in CODES if code != missing))
        assert client.post(path(member), data).status_code == 403
    _, wrong = account("account-control-wrong", *CODES, scope=("members", "other"))
    _, no_mfa = account("account-control-no-mfa", *CODES, verified=False)
    assert wrong.post(path(member), data).status_code == 403
    assert no_mfa.post(path(member), data).status_code == 403
    assert Client().post(path(member), data).status_code == 403
    strict = Client(enforce_csrf_checks=True)
    strict.force_login(actor)
    session = strict.session
    session[mfa.MARKER] = manager.session[mfa.MARKER]
    session.save()
    assert strict.post(path(member), data).status_code == 403
    user.refresh_from_db()
    assert user.is_active and not member.changes.exists()


def test_legacy_lock_requires_recovery_and_terminal_status_blocks_unlock(local_cms):
    actor, manager = account("account-control-recovery", *CODES)
    member, user = target(actor)
    user.is_active = False
    user.save(update_fields=["is_active"])
    data = payload(member, user, "unlock")
    assert manager.post(path(member), data).status_code == 403
    role_admin.bootstrap_local(actor.email)
    session = manager.session
    session[mfa.MARKER] = {**session[mfa.MARKER], "at": int((timezone.now() - timedelta(hours=1)).timestamp())}
    session.save()
    assert manager.post(path(member), data).status_code == 403
    session = manager.session
    session[mfa.MARKER] = {**session[mfa.MARKER], "at": int(timezone.now().timestamp())}
    session.save()
    for state in ("deceased", "dissolved"):
        member.status_periods.update(status=state)
        assert manager.post(path(member), data).status_code == 302
        user.refresh_from_db()
        assert not user.is_active and not member.changes.exists()
    member.status_periods.update(status="ended")
    member.memberships.update(valid_until=timezone.localdate() + timedelta(days=1))
    assert manager.post(path(member), data).status_code == 302
    user.refresh_from_db()
    assert user.is_active
    assert member.status_periods.get().status == "ended"


def test_privileged_and_technical_targets_protected(local_cms):
    actor, manager = account("account-control-protected", *CODES)
    member, user = target(actor)
    DirectPermissionGrant.objects.create(user=user, permission=PermissionCode.MEMBERS_MANAGE)
    data = payload(member, user, "lock")
    assert manager.post(path(member), data).status_code == 403
    role_admin.bootstrap_local(actor.email)
    assert manager.post(path(member), data).status_code == 302
    user.refresh_from_db()
    assert not user.is_active
    # A technical delegation may not be disabled or reactivated here.
    RoleAdministration.objects.create(user=user, recovery=True)
    assert manager.post(path(member), payload(member, user, "unlock")).status_code == 403
    user.refresh_from_db()
    assert not user.is_active


def test_account_step_up_returns_to_member_without_replaying_change(local_cms):
    from accounts.models import MFADevice

    actor, manager = account("account-control-step-up", *CODES)
    member, user = target(actor)
    user.is_active = False
    user.save(update_fields=["is_active"])
    role_admin.bootstrap_local(actor.email)
    session = manager.session
    session[mfa.MARKER] = {**session[mfa.MARKER], "at": int((timezone.now() - timedelta(hours=1)).timestamp())}
    session.save()
    destination = detail(member) + "#member-online-account"
    challenge = reverse("accounts:mfa_challenge")
    page = manager.get(detail(member))
    assert (challenge + "?next=" + detail(member) + "%23member-online-account").encode() in page.content
    denied = manager.post(path(member), payload(member, user, "unlock"))
    assert denied.status_code == 403
    assert denied.context["mfa_return_to"] == destination
    assert manager.get(challenge, {"next": destination}).status_code == 200
    codes = mfa.new_recovery_codes(MFADevice.objects.get(user=actor))
    response = manager.post(challenge, {"code": codes[0]})
    assert response.url == destination
    user.refresh_from_db()
    assert not user.is_active
    assert not member.changes.exists()
    assert b' data-action="unlock"' in manager.get(detail(member)).content
