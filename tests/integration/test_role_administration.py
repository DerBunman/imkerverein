from datetime import timedelta
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import patch

import pyotp
import pytest
from django.apps import apps
from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from accounts import mfa, role_admin
from accounts.models import (
    DirectPermissionGrant,
    MFADevice,
    Role,
    RoleAdministration,
    RoleAssignment,
    RoleAuditEvent,
    RoleControl,
    RolePermission,
    User,
)
from accounts.permissions import PermissionCode
from accounts.policy import AccessContext, allows

pytestmark = pytest.mark.django_db

PASSWORD = "Synthetic role administration passphrase 39!"
READ = PermissionCode.MEMBERS_READ
MANAGE = PermissionCode.MEMBERS_MANAGE
CONTENT = PermissionCode.CONTENT_EDIT


def url(name, **kwargs):
    return reverse(f"accounts:{name}", kwargs=kwargs)


def account(name, *, device=False):
    user = User.objects.create_user(f"{name}@example.invalid", password=PASSWORD)
    if device:
        MFADevice.objects.create(user=user, encrypted_seed=mfa.encrypt_seed(user, pyotp.random_base32()))
    return user


def verified_client(user):
    client = Client()
    client.force_login(user)
    session = client.session
    session[mfa.MARKER] = {
        "user": user.pk, "epoch": user.mfa_epoch, "at": int(timezone.now().timestamp()),
    }
    session.save()
    return client


@pytest.fixture
def local():
    # Transactional tests can flush migration data; explicitly restore the lock
    # row in this test fixture, never in the runtime mutation services.
    RoleControl.objects.get_or_create(pk=1)
    with patch("accounts.role_admin.local_enabled", return_value=True):
        yield


@pytest.fixture
def root(local):
    user = account("recovery", device=True)
    role_admin.bootstrap_local(user.email)
    return user, verified_client(user)


def new_role(client, name="Testrolle", codes=(READ,), **kwargs):
    data = {"name": name, "description": "Test", "office_hint": "Amt", "active": "on", "codes": list(codes)}
    data.update(kwargs)
    return client.post(url("role_create"), data)


def delegate(root_client, user, *, codes=(READ,), manage=True, assign=True, recovery=False):
    data = {"user": user.pk, "codes": list(codes)}
    if manage:
        data["can_manage"] = "on"
    if assign:
        data["can_assign"] = "on"
    if recovery:
        data["recovery"] = "on"
    return root_client.post(url("role_authority"), data)


def test_role_form_choices_omit_removed_legacy_membership_approval(root):
    _, client = root
    response = client.get(url("role_create"))
    assert response.status_code == 200
    choices = dict(response.context["form"].fields["codes"].choices)
    assert "membership_types.approve" not in choices
    assert choices["membership_types.manage"] == "Mitgliedschaftstypen pflegen"
    html = response.content.decode()
    assert "Mitgliedschaftstypen freigeben" not in html
    assert "Mitgliedschaftstypen pflegen" in html
    assert "Eigenes Konto und Profil" in html
    assert "Mitglieder und Mitgliedschaften" in html
    assert "Mitgliedschaftstypen und Vereinsregeln" in html
    assert "Das eigene Profil und die eigenen Kontaktdaten anzeigen." in html
    assert "Mitgliederliste und Mitgliedsstammdaten im erlaubten Bereich lesen." in html
    assert "Privilegiert (MFA)" in html
    assert "Nicht privilegiert" in html
    assert html.count('class="permission-choice"') == len(choices)
    assert html.index("Eigenes Konto und Profil") < html.index("Mitglieder und Mitgliedschaften") < html.index("Mitgliedschaftstypen und Vereinsregeln")


def test_role_form_groups_permissions_and_marks_privilege(root):
    _, client = root
    html = client.get(url("role_create")).content.decode()
    profile = html.index("Eigenes Konto und Profil")
    members = html.index("Mitglieder und Mitgliedschaften")
    profile_block = html[profile:members]
    assert 'value="profile.read_own"' in profile_block
    assert "Nicht privilegiert" in profile_block
    assert "Privilegiert (MFA)" not in profile_block
    member_block = html[members:html.index("Mitgliedschaftstypen und Vereinsregeln")]
    assert 'value="members.read"' in member_block
    assert 'value="members.manage"' in member_block
    assert "Privilegiert (MFA)" in member_block
    assert "Nicht privilegiert" in member_block


def test_seed_templates_do_not_overwrite():
    migration = import_module("accounts.migrations.0006_role_administration")
    migration.seed_templates(apps, SimpleNamespace(connection=connection))
    seeded = Role.objects.get(template_key="CHAIR")
    assert not seeded.permissions.exists()
    seeded.name = "Eigener Vorsitz"
    seeded.description = "Nicht überschreiben"
    seeded.save()
    migration.seed_templates(apps, SimpleNamespace(connection=connection))
    seeded.refresh_from_db()
    assert seeded.name == "Eigener Vorsitz"
    assert seeded.description == "Nicht überschreiben"
    assert Role.objects.filter(template_key__in={
        "CHAIR", "DEPUTY_CHAIR", "SECRETARY", "TREASURER", "EQUIPMENT_STEWARD",
    }).count() == 5


def test_member_role_template_preserves_configuration_and_has_no_implicit_rights():
    migration = import_module("accounts.migrations.0011_member_role_template")
    editor = SimpleNamespace(connection=connection)
    migration.seed_member_template(apps, editor)
    member = Role.objects.get(template_key="MEMBER")
    assert member.name == "Mitglied"
    assert member.is_active and not member.office_hint
    assert not member.permissions.exists()
    assert not member.assignments.exists()
    member.name = "Eigene Mitgliederrolle"
    member.description = "Nicht überschreiben"
    member.save()
    RolePermission.objects.create(role=member, permission=PermissionCode.CONTENT_READ_INTERNAL)
    user = account("ordinary-member")
    RoleAssignment.objects.create(role=member, user=user)
    migration.seed_member_template(apps, editor)
    member.refresh_from_db()
    assert member.name == "Eigene Mitgliederrolle"
    assert member.description == "Nicht überschreiben"
    assert member.permissions.get().permission == PermissionCode.CONTENT_READ_INTERNAL
    assert member.assignments.get().user == user
    assert not mfa.requires_mfa(user)


def test_member_template_does_not_replace_existing_case_insensitive_name():
    migration = import_module("accounts.migrations.0011_member_role_template")
    # Isolated test data only: simulate an installation with a custom role.
    Role.objects.filter(template_key="MEMBER").update(template_key=None, name="MITGLIED")
    custom, _ = Role.objects.get_or_create(name="MITGLIED", defaults={"description": "Eigene Rolle"})
    migration.seed_member_template(apps, SimpleNamespace(connection=connection))
    assert not Role.objects.filter(template_key="MEMBER").exists()
    assert Role.objects.get(name__iexact="Mitglied").pk == custom.pk


def test_local_bootstrap_and_no_implicit_authority(local):
    user = account("initial", device=True)
    with patch("accounts.role_admin.local_enabled", return_value=False), pytest.raises(CommandError):
        call_command("demo_role_admin", user.email)
    normal = account("no-device")
    with pytest.raises(PermissionDenied):
        role_admin.bootstrap_local(normal.email)
    call_command("demo_role_admin", user.email)
    with pytest.raises(PermissionDenied):
        role_admin.bootstrap_local(user.email)
    assert RoleAdministration.objects.get(user=user).recovery
    assert RoleAuditEvent.objects.filter(action="recovery.bootstrap").count() == 1
    assert Client().get(url("role_admin")).status_code == 403
    plain = Client()
    plain.force_login(user)
    assert plain.get(url("role_admin")).status_code == 403
    assert verified_client(user).get(url("role_admin")).status_code == 200
    other = account("ordinary", device=True)
    DirectPermissionGrant.objects.create(user=other, permission=PermissionCode.ROLES_MANAGE)
    assert verified_client(other).get(url("role_admin")).status_code == 403
    with patch("accounts.role_admin.local_enabled", return_value=False):
        assert verified_client(user).get(url("role_admin")).status_code == 403


def test_role_and_direct_assignment_revocation_and_membership(root):
    actor, client = root
    target = account("target")
    assert new_role(client).url == url("role_admin")
    role = Role.objects.get(name="Testrolle")
    assert role.office_hint == "Amt"
    assert new_role(client, name="Andere Rolle", codes=(MANAGE,)).status_code == 302
    other = Role.objects.get(name="Andere Rolle")
    for item in (role, other):
        assert client.post(url("role_grant"), {"user": target.pk, "role": item.pk}).url == url("role_admin")
    assert client.post(url("role_grant"), {
        "user": target.pk, "permissions": [CONTENT],
    }).url == url("role_admin")
    ctx = AccessContext(
        user_id=target.pk, active_membership=True, mfa_verified=True,
        resource="members", object_id="42", object_allowed=True,
    )
    assert allows(target, READ, context=ctx)
    assert allows(target, MANAGE, context=ctx)
    assert not allows(target, READ, context=AccessContext(
        user_id=target.pk, mfa_verified=True, resource="members", object_id="42", object_allowed=True,
    ))
    grant = RoleAssignment.objects.get(user=target, role=role)
    assert client.post(url("role_revoke", kind="role", grant_id=grant.pk)).url == url("role_admin")
    assert not allows(target, READ, context=ctx)
    assert allows(target, MANAGE, context=ctx)
    assert RoleAuditEvent.objects.filter(actor=actor, target_user=target, action="role.revoke").exists()
    assert RoleAuditEvent.objects.filter(action="permission.assign", target_user=target).exists()


def test_delegation_envelope_and_no_transitive_authority(root):
    _, client = root
    manager = account("delegate", device=True)
    target = account("ordinary")
    assert delegate(client, manager).url == url("role_admin")
    delegated = verified_client(manager)
    assert new_role(delegated, name="Allowed").url == url("role_admin")
    assert new_role(delegated, name="Outside", codes=(MANAGE,)).status_code == 200
    assert not Role.objects.filter(name="Outside").exists()
    assert new_role(delegated, name="Admin", codes=(PermissionCode.ROLES_ASSIGN,)).status_code == 200
    assert delegated.get(url("role_authority")).status_code == 403
    assert delegated.post(url("role_authority"), {"user": target.pk, "recovery": "on"}).status_code == 403
    assert delegated.post(url("role_grant"), {"user": target.pk, "permissions": [READ]}).status_code == 302
    assert delegated.post(url("role_grant"), {"user": target.pk, "permissions": [MANAGE]}).status_code == 200
    assert delegated.post(url("role_grant"), {"user": manager.pk, "permissions": [READ]}).status_code == 200
    assert not DirectPermissionGrant.objects.filter(user=manager).exists()
    assert client.post(url("role_authority_revoke", user_id=manager.pk)).status_code == 302
    assert delegated.get(url("role_admin")).status_code == 403


def test_no_indirect_self_elevation_and_scoped_edit(root):
    _, client = root
    manager = account("self-edit-delegate", device=True)
    assert delegate(client, manager, codes=(READ, MANAGE)).status_code == 302
    delegated = verified_client(manager)
    role = Role.objects.create(name="Existing assignment")
    RolePermission.objects.create(role=role, permission=READ)
    RoleAssignment.objects.create(user=manager, role=role)
    data = {"name": role.name, "active": "on", "codes": [READ, MANAGE]}
    assert delegated.post(url("role_edit", role_id=role.pk), data).status_code == 403
    assert set(role.permissions.values_list("permission", flat=True)) == {READ}
    other = Role.objects.create(name="Scoped")
    target = account("scoped")
    RoleAssignment.objects.create(user=target, role=other, scope_resource="members", scope_id="42")
    assert client.post(url("role_edit", role_id=other.pk), {
        "name": other.name, "active": "on", "codes": [READ],
    }).status_code == 403
    assert not other.permissions.exists()


def test_manage_only_cannot_effectively_assign(root):
    _, client = root
    manager = account("editor", device=True)
    target = account("ordinary")
    assert delegate(client, manager, codes=(READ, MANAGE), assign=False).status_code == 302
    new_role(client, name="Assigned")
    role = Role.objects.get(name="Assigned")
    assert client.post(url("role_grant"), {"user": target.pk, "role": role.pk}).status_code == 302
    delegated = verified_client(manager)
    assert delegated.post(url("role_edit", role_id=role.pk), {
        "name": role.name, "active": "on", "codes": [READ, MANAGE],
    }).status_code == 403
    assert delegated.get(url("role_grant")).status_code == 403
    assert set(role.permissions.values_list("permission", flat=True)) == {READ}


def test_last_recovery_and_session_mfa(root):
    actor, client = root
    second = account("second", device=True)
    assert client.post(url("role_authority_revoke", user_id=actor.pk)).status_code == 403
    assert delegate(client, second, recovery=True).status_code == 302
    second_client = verified_client(second)
    assert second_client.post(url("role_authority_revoke", user_id=actor.pk)).status_code == 302
    assert client.get(url("role_admin")).status_code == 403
    assert second_client.post(url("role_authority_revoke", user_id=second.pk)).status_code == 403
    session = second_client.session
    marker = session[mfa.MARKER]
    marker["at"] -= mfa.RECENT_SECONDS + 1
    session[mfa.MARKER] = marker
    session.save()
    assert second_client.get(url("role_admin")).status_code == 200
    assert new_role(second_client).status_code == 302
    assert Role.objects.filter(name="Testrolle").exists()
    third = account("third", device=True)
    response = delegate(second_client, third, recovery=True)
    assert response.status_code == 403
    assert "2 Stunden" in response.content.decode()
    assert not RoleAdministration.objects.filter(user=third).exists()


def test_csrf_and_expiry(root):
    actor, client = root
    target = account("expiring")
    strict = Client(enforce_csrf_checks=True)
    strict.cookies = client.cookies
    assert new_role(strict).status_code == 403
    assert client.post(url("role_grant"), {
        "user": target.pk, "permissions": [READ], "valid_until": "2000-01-01T10:00",
    }).status_code == 200
    assert not DirectPermissionGrant.objects.filter(user=target).exists()
    future = timezone.localtime(timezone.now() + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
    assert client.post(url("role_grant"), {
        "user": target.pk, "permissions": [READ], "valid_until": future,
    }).status_code == 302
    grant = DirectPermissionGrant.objects.get(user=target)
    assert grant.valid_until is not None
    target.is_active = False
    target.save(update_fields=["is_active"])
    assert client.post(url("role_grant"), {"user": target.pk, "permissions": [MANAGE]}).status_code == 200
    assert not DirectPermissionGrant.objects.filter(user=target, permission=MANAGE).exists()
    assert RoleAuditEvent.objects.filter(actor=actor, action="permission.assign").count() == 1


def test_multiple_rights_atomic_and_duplicate_rejected(root):
    actor, client = root
    target = account("batch")
    assert client.post(url("role_grant"), {
        "user": target.pk, "permissions": [READ, MANAGE],
    }).status_code == 302
    assert set(DirectPermissionGrant.objects.filter(user=target).values_list("permission", flat=True)) == {READ, MANAGE}
    assert RoleAuditEvent.objects.filter(actor=actor, target_user=target, action="permission.assign").count() == 2
    response = client.post(url("role_grant"), {
        "user": target.pk, "permissions": [READ, CONTENT],
    })
    assert response.status_code == 200
    assert not DirectPermissionGrant.objects.filter(user=target, permission=CONTENT).exists()


def test_normal_role_changes_use_login_mfa_until_session_expiry(root):
    _, client = root
    target = account("freshness")
    session = client.session
    marker = session[mfa.MARKER]
    marker["at"] -= 10 * 60
    session[mfa.MARKER] = marker
    session.save()
    assert client.post(url("role_grant"), {
        "user": target.pk, "permissions": [READ],
    }).status_code == 302
    session = client.session
    marker = session[mfa.MARKER]
    marker["at"] -= mfa.RECENT_SECONDS
    session[mfa.MARKER] = marker
    session.save()
    response = client.post(url("role_grant"), {
        "user": target.pk, "permissions": [MANAGE],
    })
    assert response.status_code == 302
    assert DirectPermissionGrant.objects.filter(user=target, permission=MANAGE).exists()
    session = client.session
    marker = session[mfa.MARKER]
    marker["at"] -= 8 * 60 * 60
    session[mfa.MARKER] = marker
    session.save()
    assert new_role(client, name="Expired session role").status_code == 403
    assert not Role.objects.filter(name="Expired session role").exists()


def test_target_filter_and_explanation(root):
    _, client = root
    no_password = User.objects.create_user("unused-demo@example.invalid")
    candidate = account("candidate")
    assert no_password.pk not in list(client.get(url("role_grant")).context["form"].fields["user"].queryset.values_list("pk", flat=True))
    response = client.get(url("role_authority"))
    assert response.context["no_targets"]
    assert "zweiten Konto" in response.content.decode()
    MFADevice.objects.create(user=candidate, encrypted_seed=mfa.encrypt_seed(candidate, pyotp.random_base32()))
    assert not client.get(url("role_authority")).context["no_targets"]


def test_archive_unused_role_preserves_history_and_rejects_assigned(root):
    actor, client = root
    assert new_role(client, name="Archive me").status_code == 302
    role = Role.objects.get(name="Archive me")
    target = account("archive-target")
    grant = RoleAssignment.objects.create(user=target, role=role)
    assert client.post(url("role_archive", role_id=role.pk)).status_code == 409
    assert client.post(url("role_revoke", kind="role", grant_id=grant.pk)).status_code == 302
    assert client.post(url("role_archive", role_id=role.pk)).status_code == 302
    role.refresh_from_db()
    assert role.archived_at is not None and not role.is_active
    assert RoleAssignment.objects.filter(pk=grant.pk).exists()
    assert RoleAuditEvent.objects.filter(actor=actor, role=role, action="role.archive").exists()
    assert role.pk not in [item.pk for item in client.get(url("role_admin")).context["roles"]]
    assert client.get(url("role_edit", role_id=role.pk)).status_code == 403


def test_responsive_management_sections_keep_authorized_post_actions(root):
    _, client = root
    role = Role.objects.create(name="Layout role")
    RolePermission.objects.create(role=role, permission=READ)
    response = client.get(url("role_admin"))
    assert response.status_code == 200
    html = response.content.decode()
    for marker in ('id="roles"', 'id="assignments"', 'id="delegation"', 'id="audit"'):
        assert marker in html
    assert 'class="role-grid"' in html
    assert "Berechtigungen anzeigen" in html
    assert '<details class="card audit-card" open>' in html
    assert "Protokoll anzeigen" in html
    assert f'action="{url("role_archive", role_id=role.pk)}"' in html
    assert "Archivieren bestätigen" in html
    assert 'name="csrfmiddlewaretoken"' in html
    assert client.get(url("role_archive", role_id=role.pk)).status_code == 405
    assert client.get(url("role_edit", role_id=role.pk)).status_code == 200
    assert client.post(url("role_archive", role_id=role.pk)).status_code == 302
    after = client.get(url("role_admin"))
    assert "Layout role" not in [item.name for item in after.context["roles"]]
    audit_html = after.content.decode().split('id="audit"', 1)[1]
    assert "Rolle archiviert" in audit_html
    assert "Layout role" in audit_html
    assert "recovery@example.invalid" in audit_html


def test_self_assigned_role_explains_denial(root):
    _, client = root
    manager = account("own-role-delegate", device=True)
    assert delegate(client, manager, codes=(READ, MANAGE)).status_code == 302
    role = Role.objects.create(name="Eigene Rolle")
    RolePermission.objects.create(role=role, permission=READ)
    RoleAssignment.objects.create(user=manager, role=role)
    response = verified_client(manager).post(url("role_edit", role_id=role.pk), {
        "name": role.name, "description": "", "office_hint": "", "active": "on", "codes": [READ, MANAGE],
    })
    assert response.status_code == 403
    assert "deinem eigenen Konto zugeordnet" in response.content.decode()
    assert set(role.permissions.values_list("permission", flat=True)) == {READ}


def test_recovery_can_manage_explicit_business_rights_of_admin_accounts(root):
    actor, client = root
    manager = account("business-admin", device=True)
    assert delegate(client, manager, codes=(READ, MANAGE)).status_code == 302
    permitted = client.get(url("role_grant")).context["form"].fields["user"].queryset
    assert {actor.pk, manager.pk} <= set(permitted.values_list("pk", flat=True))
    assert client.post(url("role_grant"), {
        "user": actor.pk, "permissions": [CONTENT, PermissionCode.CONTENT_READ_INTERNAL,
                                         PermissionCode.CONTENT_READ_BOARD],
    }).status_code == 302
    assert client.post(url("role_grant"), {
        "user": manager.pk, "permissions": [READ],
    }).status_code == 302
    assert new_role(client, name="Recovery business role").status_code == 302
    role = Role.objects.get(name="Recovery business role")
    assert client.post(url("role_grant"), {"user": actor.pk, "role": role.pk}).status_code == 302
    assert client.post(url("role_edit", role_id=role.pk), {
        "name": role.name, "active": "on", "codes": [READ, MANAGE],
    }).status_code == 302
    assert set(role.permissions.values_list("permission", flat=True)) == {READ, MANAGE}
    grant = DirectPermissionGrant.objects.get(user=actor, permission=CONTENT)
    assert grant.pk in [item.pk for item in client.get(url("role_admin")).context["permission_grants"]]
    assert client.post(url("role_revoke", kind="permission", grant_id=grant.pk)).status_code == 302
    grant.refresh_from_db()
    assert grant.revoked_at is not None
    own_role = RoleAssignment.objects.get(user=actor, role=role)
    assert client.post(url("role_revoke", kind="role", grant_id=own_role.pk)).status_code == 302
    assert RoleAuditEvent.objects.filter(actor=actor, target_user=actor, action="permission.assign").exists()
    assert RoleAuditEvent.objects.filter(actor=actor, target_user=actor, action="permission.revoke").exists()
    assert client.post(url("role_grant"), {
        "user": actor.pk, "permissions": [PermissionCode.ROLES_ASSIGN],
    }).status_code == 200
    assert not DirectPermissionGrant.objects.filter(user=actor, permission=PermissionCode.ROLES_ASSIGN).exists()
    assert client.post(url("role_authority"), {
        "user": actor.pk, "can_assign": "on", "codes": [READ],
    }).status_code == 200
    assert RoleAdministration.objects.get(user=actor).recovery
    assert client.post(url("role_authority_revoke", user_id=actor.pk)).status_code == 403

    delegated = verified_client(manager)
    permitted = delegated.get(url("role_grant")).context["form"].fields["user"].queryset
    assert not permitted.filter(pk__in=[actor.pk, manager.pk]).exists()
    request = delegated.get(url("role_admin")).wsgi_request
    for target in (actor, manager):
        with pytest.raises(PermissionDenied):
            role_admin.assign(request, user_id=target.pk, permissions=[MANAGE])
    assert not DirectPermissionGrant.objects.filter(user_id__in=[actor.pk, manager.pk], permission=MANAGE).exists()
    plain = Client()
    plain.force_login(actor)
    assert plain.post(url("role_grant"), {"user": actor.pk, "permissions": [READ]}).status_code == 403


def test_member_profile_role_assignment_and_grouped_people(root):
    from members.models import Member, Membership, MembershipStatusPeriod, MembershipType

    actor, client = root
    DirectPermissionGrant.objects.create(user=actor, permission=READ)
    target = account("named-role-target")
    member = Member.objects.create(member_number="IV-role-test", given_names="Erika",
                                   family_name="Testbiene", user=target, contact_email=target.email)
    kind = MembershipType.objects.filter(is_active=True).first()
    Membership.objects.create(member=member, membership_type=kind, valid_from=timezone.localdate(), recorded_by=actor)
    MembershipStatusPeriod.objects.create(member=member, status="active", valid_from=timezone.localdate(), recorded_by=actor)
    roles = [Role.objects.create(name=name) for name in ("Test Kasse", "Test Geräte")]
    for role in roles:
        RolePermission.objects.create(role=role, permission=READ)
    detail = reverse("member_admin:detail", kwargs={"key": member.pk})
    action = reverse("member_admin:rights", kwargs={"key": member.pk})
    assert b"Rollen und Rechte" in client.get(detail).content
    assert b"Zuordnungen speichern" not in client.get(detail).content
    assert client.post(action, {"action": "assign", "expected_user": target.pk,
                                "roles": [roles[0].pk]}).status_code == 403
    assert client.post(url("role_grant"), {"user": target.pk, "role": roles[0].pk}).status_code == 403
    account_url = url("role_account", user_id=target.pk)
    assert client.post(account_url, {"action": "assign", "expected_user": target.pk,
                                     "roles": [roles[0].pk]}).status_code == 403
    DirectPermissionGrant.objects.create(user=actor, permission=MANAGE, scope_resource="members", scope_id=str(member.pk))
    assert b"Zuordnungen speichern" in client.get(detail).content
    assert client.post(action, {"action": "assign", "expected_user": target.pk,
                                "roles": [role.pk for role in roles]}).url == detail + "#member-rights"
    assert RoleAssignment.objects.filter(user=target).count() == 2
    response = client.get(url("role_admin"), {"q": "Testbiene"})
    assert len(response.context["account_rows"]) == 1
    assert b"Erika Testbiene" in response.content
    assert b"Test Kasse" in response.content
    grant = RoleAssignment.objects.filter(user=target).first()
    other = RoleAssignment.objects.create(user=actor, role=roles[0])
    manage = DirectPermissionGrant.objects.get(user=actor, permission=MANAGE)
    manage.revoked_at = timezone.now()
    manage.save(update_fields=["revoked_at"])
    assert client.post(url("role_revoke", kind="role", grant_id=grant.pk)).status_code == 403
    assert client.post(action, {"action": "revoke", "expected_user": target.pk,
                                "kind": "role", "grant": grant.pk}).status_code == 403
    assert client.post(url("role_edit", role_id=roles[0].pk), {
        "name": roles[0].name, "active": "on", "codes": [READ, MANAGE],
    }).status_code == 403
    manage.revoked_at = None
    manage.save(update_fields=["revoked_at"])
    assert client.post(action, {"action": "revoke", "expected_user": target.pk,
                                "kind": "role", "grant": other.pk}).status_code == 403
    assert client.post(action, {"action": "revoke", "expected_user": target.pk,
                                "kind": "role", "grant": grant.pk}).status_code == 302
    grant.refresh_from_db()
    assert grant.revoked_at is not None
    assert Client().post(action, {"action": "assign", "expected_user": target.pk,
                                  "roles": [roles[0].pk]}).status_code == 403
    plain = verified_client(target)
    assert plain.post(action, {"action": "assign", "expected_user": target.pk,
                               "roles": [roles[0].pk]}).status_code == 403


def test_role_assignment_member_names_respect_scope(root):
    from members.models import Member

    actor, client = root
    first = account("identity-visible")
    second = account("identity-hidden")
    visible = Member.objects.create(member_number="IV-visible", given_names="Sichtbare",
                                    family_name="Biene", user=first, contact_email=first.email)
    Member.objects.create(member_number="IV-hidden", given_names="Verborgene",
                          family_name="Biene", user=second, contact_email=second.email)
    DirectPermissionGrant.objects.create(user=actor, permission=READ, scope_resource="members",
                                         scope_id=str(visible.pk))
    response = client.get(url("role_admin"))
    assert b"Sichtbare Biene" in response.content
    assert b"Verborgene Biene" not in response.content
    assert second.email.encode() in response.content
    assert not client.get(url("role_admin"), {"q": "Verborgene"}).context["account_rows"]
    form = client.get(url("role_grant")).content
    assert b"Sichtbare Biene" in form and b"Verborgene Biene" not in form


def test_central_grant_denies_inactive_member_even_with_management_scope(root):
    from datetime import timedelta

    from members.models import Member, Membership, MembershipStatusPeriod, MembershipType

    actor, client = root
    target = account("inactive-grant-target")
    member = Member.objects.create(member_number="IV-inactive-grant", given_names="Demo",
                                   family_name="Biene", user=target, contact_email=target.email)
    today = timezone.localdate()
    Membership.objects.create(member=member, membership_type=MembershipType.objects.get(key="ORDINARY"),
                              valid_from=today - timedelta(days=10), valid_until=today, recorded_by=actor)
    MembershipStatusPeriod.objects.create(member=member, status="ended", valid_from=today, recorded_by=actor)
    DirectPermissionGrant.objects.create(user=actor, permission=MANAGE, scope_resource="members",
                                         scope_id=str(member.pk))
    role = Role.objects.create(name="Inaktives Mitglied Testrolle")
    RolePermission.objects.create(role=role, permission=READ)
    assert client.post(url("role_grant"), {"user": target.pk, "role": role.pk}).status_code == 403
    assert client.post(url("role_grant"), {"user": target.pk, "permissions": [READ]}).status_code == 403
    assert not RoleAssignment.objects.filter(user=target).exists()
    assert not DirectPermissionGrant.objects.filter(user=target).exists()


def test_offline_member_has_no_additional_portal_grants(root):
    from members.models import Member, Membership, MembershipStatusPeriod, MembershipType

    actor, client = root
    member = Member.objects.create(member_number="IV-offline-role", given_names="Demo", family_name="Biene")
    day = timezone.localdate()
    membership = Membership.objects.create(
        member=member, membership_type=MembershipType.objects.get(key="PASSIVE"), valid_from=day, recorded_by=actor,
    )
    MembershipStatusPeriod.objects.create(member=member, status="active", valid_from=day, recorded_by=actor)
    DirectPermissionGrant.objects.create(user=actor, permission=READ)
    DirectPermissionGrant.objects.create(user=actor, permission=MANAGE)
    role = Role.objects.create(name="Test Gerätewart", office_hint="Gerätewart")
    RolePermission.objects.create(role=role, permission=READ)
    detail = reverse("member_admin:detail", kwargs={"key": member.pk})
    action = reverse("member_admin:rights", kwargs={"key": member.pk})
    page = client.get(detail)
    assert page.status_code == 200
    assert "Die Mitgliedschaft bleibt davon unberührt.".encode() in page.content
    assert b"Zuordnungen speichern" not in page.content
    unrelated = account("offline-role-unrelated")
    assert client.post(action, {"action": "assign", "expected_user": unrelated.pk,
                                "roles": [role.pk]}).status_code == 403
    assert not RoleAssignment.objects.filter(role=role).exists()
    member.refresh_from_db()
    membership.refresh_from_db()
    assert member.user_id is None
    assert membership.membership_type.key == "PASSIVE"
