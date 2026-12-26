from dataclasses import replace
from datetime import timedelta

import pytest
from django.contrib.auth.models import AnonymousUser
from django.db import IntegrityError, transaction
from django.utils import timezone

from accounts.models import DirectPermissionGrant, Role, RoleAssignment, RolePermission, User
from accounts.permissions import CATALOG, PermissionCode
from accounts.policy import AccessContext, allows

pytestmark = pytest.mark.django_db


@pytest.fixture
def member():
    return User.objects.create_user("role-test@example.invalid")


@pytest.fixture
def context(member):
    return AccessContext(
        user_id=member.pk,
        active_membership=True,
        mfa_verified=True,
        resource="members",
        object_id="42",
        object_allowed=True,
    )


def role_with(name, *permissions):
    role = Role.objects.create(name=name)
    for permission in permissions:
        RolePermission.objects.create(role=role, permission=permission)
    return role


def test_catalog_is_complete():
    assert set(CATALOG) == set(PermissionCode.values)


def test_deny_default_and_role_name_not_privilege(member, context):
    role, _ = Role.objects.get_or_create(name="Vorsitzender")
    RoleAssignment.objects.create(user=member, role=role)
    assert not allows(member, PermissionCode.MEMBERS_READ, context=context)
    assert not allows(member, "unknown.permission", context=context)
    assert not allows(AnonymousUser(), PermissionCode.MEMBERS_READ, context=context)


def test_multiple_roles_and_direct_grant(member, context):
    read = role_with("Lesen", PermissionCode.MEMBERS_READ)
    manage = role_with("Pflegen", PermissionCode.MEMBERS_MANAGE)
    RoleAssignment.objects.create(user=member, role=read)
    RoleAssignment.objects.create(user=member, role=manage)
    DirectPermissionGrant.objects.create(user=member, permission=PermissionCode.MEMBERS_EXPORT)
    assert allows(member, PermissionCode.MEMBERS_READ, context=context)
    assert allows(member, PermissionCode.MEMBERS_MANAGE, context=context)
    collection = replace(context, resource="", object_id="", object_allowed=False)
    assert allows(member, PermissionCode.MEMBERS_EXPORT, context=collection)
    assert not allows(member, PermissionCode.MEMBERS_EXPORT, context=context)


@pytest.mark.parametrize("changes", [
    {"active_membership": False},
    {"mfa_verified": False},
    {"object_allowed": False},
    {"object_id": ""},
    {"resource": "payments"},
    {"user_id": -1},
])
def test_untrusted_or_missing_context_denied(member, context, changes):
    DirectPermissionGrant.objects.create(user=member, permission=PermissionCode.MEMBERS_MANAGE)
    assert not allows(member, PermissionCode.MEMBERS_MANAGE)
    assert not allows(member, PermissionCode.MEMBERS_MANAGE, context=replace(context, **changes))


def test_scoped_roles_and_direct_grants(member, context):
    role = role_with("Teilbereich", PermissionCode.MEMBERS_READ, PermissionCode.MEMBERS_EXPORT)
    RoleAssignment.objects.create(user=member, role=role, scope_resource="members", scope_id="42")
    DirectPermissionGrant.objects.create(
        user=member, permission=PermissionCode.MEMBERS_MANAGE,
        scope_resource="members", scope_id="42",
    )
    for code in (PermissionCode.MEMBERS_READ, PermissionCode.MEMBERS_MANAGE):
        assert allows(member, code, context=context)
        assert not allows(member, code, context=replace(context, object_id="43"))
    assert not allows(
        member, PermissionCode.MEMBERS_EXPORT,
        context=replace(context, resource="", object_id="", object_allowed=False),
    )


def test_revocation_deactivation_and_expiry(member, context):
    role = role_with("Lesen", PermissionCode.MEMBERS_READ)
    assignment = RoleAssignment.objects.create(user=member, role=role)
    assert allows(member, PermissionCode.MEMBERS_READ, context=context)
    role.is_active = False
    role.save(update_fields=["is_active"])
    assert not allows(member, PermissionCode.MEMBERS_READ, context=context)
    role.is_active = True
    role.save(update_fields=["is_active"])
    RoleAssignment.objects.filter(pk=assignment.pk).update(revoked_at=timezone.now())
    assert not allows(member, PermissionCode.MEMBERS_READ, context=context)
    now = timezone.now()
    for start, end in (
        (now - timedelta(days=2), now - timedelta(days=1)),
        (now + timedelta(days=1), None),
    ):
        DirectPermissionGrant.objects.create(
            user=member, permission=PermissionCode.MEMBERS_READ,
            valid_from=start, valid_until=end,
        )
    assert not allows(member, PermissionCode.MEMBERS_READ, context=context)
    direct = DirectPermissionGrant.objects.create(user=member, permission=PermissionCode.MEMBERS_READ)
    assert allows(member, PermissionCode.MEMBERS_READ, context=context)
    DirectPermissionGrant.objects.filter(pk=direct.pk).update(revoked_at=now)
    assert not allows(member, PermissionCode.MEMBERS_READ, context=context)
    DirectPermissionGrant.objects.create(user=member, permission=PermissionCode.MEMBERS_READ)
    User.objects.filter(pk=member.pk).update(is_active=False)
    assert not allows(member, PermissionCode.MEMBERS_READ, context=context)


def test_technical_superuser_is_not_business_admin(context):
    admin = User.objects.create_superuser("technical@example.invalid")
    assert not allows(admin, PermissionCode.MEMBERS_READ, context=replace(context, user_id=admin.pk))


def test_own_profile_needs_ownership_but_not_mfa(member, context):
    DirectPermissionGrant.objects.create(user=member, permission=PermissionCode.PROFILE_READ_OWN)
    own = replace(context, resource="profile", is_owner=True, mfa_verified=False)
    assert allows(member, PermissionCode.PROFILE_READ_OWN, context=own)
    assert not allows(member, PermissionCode.PROFILE_READ_OWN, context=replace(own, is_owner=False))


@pytest.mark.parametrize("code,resource", [
    (PermissionCode.MEMBERS_READ, "members"),
    (PermissionCode.DOCUMENTS_READ_OWN, "documents"),
    (PermissionCode.DOCUMENTS_READ_SHARED, "documents"),
])
def test_read_only_member_and_document_access_without_mfa(member, context, code, resource):
    DirectPermissionGrant.objects.create(user=member, permission=code)
    plain = replace(context, resource=resource, mfa_verified=False)
    assert allows(member, code, context=plain)
    assert not allows(member, code, context=replace(plain, object_allowed=False))


def test_database_constraints(member):
    role = role_with("Kassenwart Testrolle", PermissionCode.MEMBERS_READ)
    for create in (
        lambda: Role.objects.create(name="kassenwart testrolle"),
        lambda: RolePermission.objects.create(role=role, permission="invented.permission"),
        lambda: RolePermission.objects.create(role=role, permission=PermissionCode.MEMBERS_READ),
        lambda: DirectPermissionGrant.objects.create(user=member, permission="invented.permission"),
        lambda: RoleAssignment.objects.create(user=member, role=role, scope_id="42"),
        lambda: RoleAssignment.objects.create(
            user=member, role=role, valid_from=timezone.now(), valid_until=timezone.now()-timedelta(days=1),
        ),
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            create()
