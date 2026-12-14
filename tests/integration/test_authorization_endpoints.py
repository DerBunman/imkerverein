"""Real HTTP entry points and mutation rollback, not invented business routes."""
from datetime import timedelta
from unittest.mock import patch

import pyotp
import pytest
from django.core.exceptions import PermissionDenied
from django.test import Client, RequestFactory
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

pytestmark = pytest.mark.django_db
PASSWORD = "Synthetic authorization matrix passphrase 39!"
READ = PermissionCode.MEMBERS_READ
PAYMENTS = PermissionCode.PAYMENTS_MANAGE


def url(name, **kwargs):
    return reverse(f"accounts:{name}", kwargs=kwargs)


def account(name, *, device=True, technical=False):
    creator = User.objects.create_superuser if technical else User.objects.create_user
    user = creator(f"{name}@example.invalid", password=PASSWORD)
    if device:
        MFADevice.objects.create(user=user, encrypted_seed=mfa.encrypt_seed(user, pyotp.random_base32()))
    return user


def session_client(user=None, *, verified=False, csrf=False):
    client = Client(enforce_csrf_checks=csrf)
    if user:
        client.force_login(user)
        if verified:
            session = client.session
            session[mfa.MARKER] = {
                "user": user.pk, "epoch": user.mfa_epoch, "at": int(timezone.now().timestamp()),
            }
            session.save()
    return client


@pytest.fixture
def local():
    RoleControl.objects.get_or_create(pk=1)
    with patch("accounts.role_admin.local_enabled", return_value=True):
        yield


@pytest.fixture
def scenario(local):
    root = account("matrix-root")
    role_admin.bootstrap_local(root.email)
    delegate = account("matrix-delegate")
    RoleAdministration.objects.create(
        user=delegate, can_manage=True, can_assign=True, delegable_codes=[READ],
    )
    target = account("matrix-target", device=False)
    role = Role.objects.create(name="Secret payments role")
    RolePermission.objects.create(role=role, permission=PAYMENTS)
    grant = RoleAssignment.objects.create(user=target, role=role)
    direct = DirectPermissionGrant.objects.create(user=target, permission=PAYMENTS)
    return root, delegate, target, role, grant, direct


def snapshot():
    return (
        list(Role.objects.order_by("pk").values()),
        list(RolePermission.objects.order_by("pk").values()),
        list(RoleAssignment.objects.order_by("pk").values()),
        list(DirectPermissionGrant.objects.order_by("pk").values()),
        list(RoleAdministration.objects.order_by("pk").values()),
        list(RoleAuditEvent.objects.order_by("pk").values()),
    )


def requests_for(scenario):
    root, delegate, target, role, grant, direct = scenario
    return [
        ("get", url("role_admin"), {}),
        ("get", url("role_create"), {}),
        ("get", url("role_edit", role_id=role.pk), {}),
        ("get", url("role_grant"), {}),
        ("get", url("role_authority"), {}),
        ("post", url("role_create"), {"name": "Forged role", "codes": [PAYMENTS], "active": "on"}),
        ("post", url("role_edit", role_id=role.pk), {"name": "Forged name", "codes": [READ], "active": "on"}),
        ("post", url("role_grant"), {"user": target.pk, "permissions": [PAYMENTS]}),
        ("post", url("role_revoke", kind="role", grant_id=grant.pk), {}),
        ("post", url("role_revoke", kind="permission", grant_id=direct.pk), {}),
        ("post", url("role_archive", role_id=role.pk), {}),
        ("post", url("role_authority"), {"user": delegate.pk, "recovery": "on"}),
        ("post", url("role_authority_revoke", user_id=root.pk), {}),
    ]


def assert_denied(client, scenario):
    before = snapshot()
    for method, path, data in requests_for(scenario):
        response = getattr(client, method)(path, data)
        assert response.status_code == 403, (method, path)
        assert "no-store" in response["Cache-Control"]
        assert b"Secret payments role" not in response.content
    assert snapshot() == before


def test_every_management_endpoint_denies_anonymous_password_only_and_ungranted_users(scenario):
    root, delegate, target, *_ = scenario
    framework_admin = account("matrix-framework-admin", technical=True)
    # Native superuser, raw catalog grants and client-supplied flags are not delegation.
    ordinary = account("matrix-ordinary")
    DirectPermissionGrant.objects.create(user=ordinary, permission=PermissionCode.ROLES_ASSIGN)
    for client in (
        Client(),
        session_client(root),
        session_client(delegate),
        session_client(target),
        session_client(ordinary, verified=True),
        session_client(framework_admin, verified=True),
    ):
        assert_denied(client, scenario)


def test_production_guard_denies_even_verified_recovery(scenario):
    root, *_ = scenario
    with patch("accounts.role_admin.local_enabled", return_value=False):
        assert_denied(session_client(root, verified=True), scenario)


def test_delegation_cannot_read_or_mutate_foreign_envelope(scenario):
    root, delegate, target, role, grant, direct = scenario
    client = session_client(delegate, verified=True)
    before = snapshot()
    response = client.get(url("role_admin"))
    assert response.status_code == 200
    assert b"Secret payments role" not in response.content
    assert b"Zahlungen verwalten" not in response.content
    assert client.get(url("role_edit", role_id=role.pk)).status_code == 403
    for kind, pk in (("role", grant.pk), ("permission", direct.pk)):
        assert client.post(url("role_revoke", kind=kind, grant_id=pk)).status_code == 403
    assert client.post(url("role_archive", role_id=role.pk)).status_code == 403
    assert client.post(url("role_authority_revoke", user_id=root.pk)).status_code == 403
    assert client.post(url("role_authority"), {"user": root.pk, "recovery": "on"}).status_code == 403
    response = client.post(url("role_grant"), {
        "user": target.pk, "permissions": [READ, PAYMENTS],
        "mfa_verified": "true", "active_membership": "true", "is_superuser": "true",
    })
    assert response.status_code == 200  # invalid form, no partial write
    assert snapshot() == before


def test_mutations_require_post_and_valid_csrf_even_for_recovery(scenario):
    root, _, _, role, grant, direct = scenario
    client = session_client(root, verified=True, csrf=True)
    before = snapshot()
    for method, path, data in requests_for(scenario):
        if method == "post":
            assert client.post(path, data).status_code == 403
    for path in (
        url("role_archive", role_id=role.pk),
        url("role_revoke", kind="role", grant_id=grant.pk),
        url("role_revoke", kind="permission", grant_id=direct.pk),
        url("role_authority_revoke", user_id=root.pk),
    ):
        assert client.get(path).status_code == 405
    assert snapshot() == before
    client.get(url("role_create"))
    token = client.cookies["csrftoken"].value
    data = {"name": "Valid new role", "codes": [READ], "active": "on", "csrfmiddlewaretoken": token}
    assert client.post(url("role_create"), data, HTTP_ORIGIN="https://attacker.invalid").status_code == 403
    assert client.post(url("role_create"), data, HTTP_ORIGIN="null").status_code == 403
    assert snapshot() == before
    assert client.post(url("role_create"), data, HTTP_ORIGIN="http://testserver").status_code == 302
    assert RoleAuditEvent.objects.filter(action="role.create", role__name="Valid new role").exists()


def test_audit_failure_rolls_back_whole_batch(scenario):
    root, _, target, *_ = scenario
    client = session_client(root, verified=True)
    request = client.get(url("role_admin")).wsgi_request
    before = snapshot()
    # Simulate failure after a first grant/audit has already been inserted.
    real_audit = role_admin.audit
    calls = []

    def fail_second(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("synthetic audit failure")
        return real_audit(*args, **kwargs)

    with patch("accounts.role_admin.audit", side_effect=fail_second), pytest.raises(RuntimeError):
        role_admin.assign(request, user_id=target.pk, permissions=[READ, PermissionCode.CONTENT_EDIT])
    assert len(calls) == 2
    assert snapshot() == before


def test_future_role_assignment_prevents_archive_and_indirect_escalation(scenario):
    root, delegate, _, _, _, _ = scenario
    client = session_client(root, verified=True)
    delegated = session_client(delegate, verified=True)
    # Both codes must be within the delegate's envelope so this tests the
    # future self-assignment guard, not merely the permission allowlist.
    RoleAdministration.objects.filter(user=delegate).update(delegable_codes=[READ, PAYMENTS])
    role = Role.objects.create(name="Future role")
    RolePermission.objects.create(role=role, permission=READ)
    assignment = RoleAssignment.objects.create(
        user=delegate, role=role, valid_from=timezone.now() + timedelta(days=1),
    )
    before = snapshot()
    assert client.post(url("role_archive", role_id=role.pk)).status_code == 409
    data = {"name": role.name, "active": "on", "codes": [READ, PAYMENTS]}
    denied = delegated.post(url("role_edit", role_id=role.pk), data)
    assert denied.status_code == 403
    assert "deinem eigenen Konto zugeordnet" in denied.content.decode()
    assert snapshot() == before

    # Recovery may intentionally manage business rights of administrator
    # accounts, including roles with future assignments.
    assert client.post(url("role_edit", role_id=role.pk), data).status_code == 302
    assert set(role.permissions.values_list("permission", flat=True)) == {READ, PAYMENTS}
    assignment.refresh_from_db()
    assert assignment.revoked_at is None
    assert assignment.valid_from > timezone.now()
    assert RoleAuditEvent.objects.filter(actor=root, role=role, action="role.update").exists()
    assert client.post(url("role_archive", role_id=role.pk)).status_code == 409


def test_actual_default_test_settings_do_not_enable_local_administration():
    # The unpatched test settings deliberately do not satisfy the production-safe guard.
    assert not role_admin.local_enabled()
    request = RequestFactory().get("/")
    with pytest.raises(PermissionDenied):
        role_admin.current_authority(request)


def test_no_native_admin_api_media_or_export_surface_yet():
    # These are absence checks, not authorization tests of future business endpoints.
    client = Client()
    for path in ("/admin/", "/api/", "/media/private/example.pdf", "/mitglieder/export/"):
        assert client.get(path).status_code == 404
