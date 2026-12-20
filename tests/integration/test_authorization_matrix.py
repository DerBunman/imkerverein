"""EPIC-02 policy contract; domain/object adapters are intentionally synthetic."""
from dataclasses import replace
from datetime import timedelta

import pyotp
import pytest
from django.contrib.auth.models import AnonymousUser
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from accounts import mfa
from accounts.models import (
    DirectPermissionGrant,
    MFADevice,
    Role,
    RoleAssignment,
    RolePermission,
    User,
)
from accounts.permissions import CATALOG, PermissionCode
from accounts.policy import AccessContext, allows, allows_request

pytestmark = pytest.mark.django_db

# Independent contract: not generated from the implementation under test.
EXPECTED = {
    "profile.read_own": ("profile", False, True, True),
    "profile.edit_own": ("profile", False, True, True),
    "members.read": ("members", True, True, False),
    "members.manage": ("members", True, True, False),
    "members.accounts.read": ("members", True, True, False),
    "members.accounts.manage": ("members", True, True, False),
    "members.invitations.send": ("members", True, True, False),
    "members.lifecycle.manage": ("members", True, True, False),
    "members.circulars.send": ("members", True, False, False),
    "members.export": ("members", True, False, False),
    "members.applications": ("members", True, False, False),
    "members.import": ("members", True, False, False),
    "membership_types.manage": ("membership_types", True, True, False),
    "membership_types.approve": ("membership_types", True, True, False),
    "roles.manage": ("roles", True, True, False),
    "roles.assign": ("roles", True, True, False),
    "website.manage_contact": ("website", True, False, False),
    "website.manage_theme": ("website", True, True, False),
    "website.publish_theme": ("website", True, True, False),
    "content.read_internal": ("content", False, True, False),
    "content.read_board": ("content", True, True, False),
    "content.edit": ("content", True, True, False),
    "content.publish": ("content", True, True, False),
    "documents.read_own": ("documents", True, True, False),
    "documents.read_shared": ("documents", True, True, False),
    "documents.manage": ("documents", True, True, False),
    "documents.approve": ("documents", True, True, False),
    "events.manage": ("events", True, True, False),
    "events.read_member": ("events", False, True, False),
    "events.read_board": ("events", True, True, False),
    "orders.manage": ("orders", True, True, False),
    "payments.read": ("payments", True, True, False),
    "payments.manage": ("payments", True, True, False),
    "payments.export": ("payments", True, False, False),
    "fees.catalog.manage": ("fees", True, True, False),
    "fees.schedule.approve": ("fees", True, True, False),
    "fees.assessments.generate": ("fees", True, True, False),
    "fees.assessments.adjust": ("fees", True, True, False),
    "equipment.inventory.manage": ("equipment", True, True, False),
    "equipment.reservation.manage": ("equipment", True, True, False),
    "equipment.loan.issue": ("equipment", True, True, False),
    "equipment.loan.return": ("equipment", True, True, False),
}


def context_for(user, code):
    resource, privileged, object_required, owner_only = EXPECTED[code]
    return AccessContext(
        user_id=user.pk, active_membership=True, mfa_verified=privileged,
        resource=resource if object_required else "",
        object_id="42" if object_required else "",
        object_allowed=object_required, is_owner=owner_only,
    )


def test_permission_catalog_contract():
    assert set(EXPECTED) == set(PermissionCode.values) == set(CATALOG)
    for code, expected in EXPECTED.items():
        rule = CATALOG[code]
        assert (rule.resource, rule.privileged, rule.object_required, rule.owner_only) == expected


@pytest.mark.parametrize("code", EXPECTED)
@pytest.mark.parametrize("via", ["direct", "role"])
def test_every_permission_is_explicit_and_context_bound(code, via):
    user = User.objects.create_user("matrix@example.invalid")
    ctx = context_for(user, code)
    assert not allows(user, code, context=ctx)
    if via == "direct":
        grant = DirectPermissionGrant.objects.create(user=user, permission=code)
    else:
        role = Role.objects.create(name="Matrix role")
        RolePermission.objects.create(role=role, permission=code)
        grant = RoleAssignment.objects.create(user=user, role=role)

    assert allows(user, code, context=ctx)
    assert not allows(AnonymousUser(), code, context=ctx)
    assert not allows(user, code)
    assert not allows(user, code, context=replace(ctx, user_id=user.pk + 1))
    assert not allows(user, code, context=replace(ctx, active_membership=False))
    assert not allows(user, code, context=replace(ctx, active_membership=1))
    assert not allows(user, "unknown.permission", context=ctx)
    for other in EXPECTED:
        if other != code:
            assert not allows(user, other, context=context_for(user, other))

    resource, privileged, object_required, owner_only = EXPECTED[code]
    if privileged:
        assert not allows(user, code, context=replace(ctx, mfa_verified=False))
        assert not allows(user, code, context=replace(ctx, mfa_verified=1))
    if object_required:
        for invalid in (
            replace(ctx, object_allowed=False), replace(ctx, object_allowed=1),
            replace(ctx, object_id=""), replace(ctx, object_id=42),
            replace(ctx, resource="wrong"),
        ):
            assert not allows(user, code, context=invalid)
    else:
        assert not allows(user, code, context=replace(ctx, resource=resource, object_id="42"))
    if owner_only:
        assert not allows(user, code, context=replace(ctx, is_owner=False))
        assert not allows(user, code, context=replace(ctx, is_owner=1))

    now = timezone.now()
    grant.valid_from = now + timedelta(hours=1)
    grant.save(update_fields=["valid_from"])
    assert not allows(user, code, context=ctx)
    grant.valid_from = now - timedelta(hours=1)
    grant.valid_until = now
    grant.save(update_fields=["valid_from", "valid_until"])
    assert not allows(user, code, context=ctx)
    grant.valid_until = None
    grant.revoked_at = now
    grant.save(update_fields=["valid_until", "revoked_at"])
    assert not allows(user, code, context=ctx)


@pytest.mark.parametrize("code", EXPECTED)
def test_scoped_grants_never_expand_to_other_objects_or_exports(code):
    user = User.objects.create_user("scoped-matrix@example.invalid")
    ctx = context_for(user, code)
    resource, _, object_required, _ = EXPECTED[code]
    direct = DirectPermissionGrant.objects.create(
        user=user, permission=code, scope_resource=resource, scope_id="42",
    )
    role = Role.objects.create(name="Scoped matrix")
    RolePermission.objects.create(role=role, permission=code)
    assignment = RoleAssignment.objects.create(
        user=user, role=role, scope_resource=resource, scope_id="42",
    )
    assert allows(user, code, context=ctx) is object_required
    assert not allows(user, code, context=replace(ctx, object_id="43"))
    assert not allows(user, code, context=replace(ctx, resource="different"))
    direct.revoked_at = timezone.now()
    direct.save(update_fields=["revoked_at"])
    assert allows(user, code, context=ctx) is object_required
    role.is_active = False
    role.save(update_fields=["is_active"])
    assert not allows(user, code, context=ctx)
    role.is_active = True
    role.save(update_fields=["is_active"])
    assignment.revoked_at = timezone.now()
    assignment.save(update_fields=["revoked_at"])
    assert not allows(user, code, context=ctx)


def test_office_names_and_framework_admin_do_not_grant_business_permissions():
    ordinary = User.objects.create_user("office-matrix@example.invalid")
    admin = User.objects.create_superuser("framework-admin@example.invalid")
    for title in ("Mitglied", "Vorsitzender", "2. Vorsitzender", "Schriftführer", "Kassenwart", "Gerätewart"):
        role, _ = Role.objects.get_or_create(name=title)
        assert not role.permissions.exists()
        RoleAssignment.objects.create(user=ordinary, role=role)
    for user in (ordinary, admin):
        for code in EXPECTED:
            assert not allows(user, code, context=context_for(user, code))


def test_http_policy_derives_mfa_and_rechecks_revoked_grants_and_session():
    user = User.objects.create_user("http-matrix@example.invalid")
    code = PermissionCode.MEMBERS_READ
    grant = DirectPermissionGrant.objects.create(user=user, permission=code)
    MFADevice.objects.create(user=user, encrypted_seed=mfa.encrypt_seed(user, pyotp.random_base32()))
    client = Client()
    client.force_login(user)
    path = reverse("accounts:home")
    request = client.get(path).wsgi_request
    ctx = context_for(user, code)  # intentionally claims MFA, despite password-only session
    assert not allows_request(request, code, context=ctx)
    session = client.session
    session[mfa.MARKER] = {
        "user": user.pk, "epoch": user.mfa_epoch, "at": int(timezone.now().timestamp()),
    }
    session.save()
    request = client.get(path).wsgi_request
    assert allows_request(request, code, context=ctx)
    assert not allows_request(request, code, context=replace(ctx, active_membership=False))
    assert not allows_request(request, code, context=replace(ctx, object_allowed=False))
    assert not allows_request(request, code, context={"mfa_verified": True})
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    assert not allows_request(request, code, context=ctx)
    grant.revoked_at = None
    grant.save(update_fields=["revoked_at"])
    assert allows_request(request, code, context=ctx)
    # Even a previously resolved request cannot reuse a stale password-bound session.
    User.objects.filter(pk=user.pk).update(mfa_epoch=user.mfa_epoch + 1)
    assert not allows_request(request, code, context=ctx)

def test_bound_member_requires_both_current_intervals_for_http_policy():
    from members.models import Member, Membership, MembershipStatusPeriod, MembershipType

    user = User.objects.create_user("bound-matrix@example.invalid")
    code = PermissionCode.CONTENT_READ_INTERNAL
    DirectPermissionGrant.objects.create(user=user, permission=code)
    member = Member.objects.create(member_number="BOUND-MATRIX", given_names="Demo",
                                   family_name="Matrix", user=user)
    client = Client()
    client.force_login(user)
    request = client.get(reverse("accounts:home")).wsgi_request
    ctx = context_for(user, code)
    assert not allows_request(request, code, context=ctx)
    today = timezone.localdate()
    status = MembershipStatusPeriod.objects.create(member=member, status="active",
                                                    valid_from=today, recorded_by=user)
    assert not allows_request(request, code, context=ctx)
    Membership.objects.create(member=member, membership_type=MembershipType.objects.get(key="ORDINARY"),
                              valid_from=today, recorded_by=user)
    assert allows_request(request, code, context=ctx)
    status.status = "ended"
    status.save(update_fields=["status"])
    assert not allows_request(request, code, context=ctx)
