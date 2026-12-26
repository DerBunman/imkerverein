from unittest.mock import patch

import pyotp
import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from accounts import invitations, mfa, role_admin
from accounts.models import MFADevice, Role, RoleAssignment, RoleControl, RolePermission, User
from accounts.permissions import PermissionCode
from accounts.policy import AccessContext, allows
from members.models import Member, Membership, MembershipStatusPeriod, MembershipType

pytestmark = pytest.mark.django_db


def test_configure_and_revoke_only_automatic(local_member_control):
    root, client = local_member_control
    role = Role.objects.create(name="Normaler Zugang")
    RolePermission.objects.create(role=role, permission=PermissionCode.CONTENT_READ_INTERNAL)
    unsafe = Role.objects.create(name="Kassenrolle")
    RolePermission.objects.create(role=unsafe, permission=PermissionCode.PAYMENTS_MANAGE)
    _, token = invitations.issue("base-member@example.invalid")
    user = invitations.accept(invitations.token_digest(token), "Synthetic base role password 91!")
    member = Member.objects.create(member_number="IV-base", given_names="Demo", family_name="Biene",
                                   user=user, contact_email=user.email)
    kind = MembershipType.objects.filter(is_active=True).first()
    Membership.objects.create(member=member, membership_type=kind, valid_from=timezone.localdate(), recorded_by=root)
    MembershipStatusPeriod.objects.create(member=member, status="active", valid_from=timezone.localdate(), recorded_by=root)
    url = reverse("accounts:role_base")
    assert client.post(url, {"role": unsafe.pk, "confirm": "on"}).status_code == 200
    assert RoleControl.objects.get(pk=1).member_base_role_id is None
    data = {"role": role.pk, "confirm": "on", "sync_existing": "on", "expected": ""}
    assert client.post(url, data).status_code == 302
    auto = RoleAssignment.objects.get(user=user, automatic_member_role=True)
    assert client.post(url, {**data, "expected": role.pk}).status_code == 302
    assert RoleAssignment.objects.filter(user=user).count() == 1
    edit = reverse("accounts:role_edit", kwargs={"role_id": role.pk})
    assert client.post(edit, {"name": role.name, "active": "on", "codes": [PermissionCode.PAYMENTS_MANAGE]}).status_code == 200
    assert set(role.permissions.values_list("permission", flat=True)) == {PermissionCode.CONTENT_READ_INTERNAL}
    assert client.post(reverse("accounts:role_archive", kwargs={"role_id": role.pk})).status_code == 409
    ctx = AccessContext(user_id=user.pk, active_membership=True, resource="content",
                        object_id="news-test", object_allowed=True)
    assert allows(user, PermissionCode.CONTENT_READ_INTERNAL, context=ctx)
    member.status_periods.update(status="ended")
    assert not allows(user, PermissionCode.CONTENT_READ_INTERNAL, context=ctx)
    manual = RoleAssignment.objects.create(user=user, role=role)
    assert client.post(url, {"role": "", "expected": role.pk, "confirm": "on"}).status_code == 302
    auto.refresh_from_db()
    manual.refresh_from_db()
    assert auto.revoked_at is not None and manual.revoked_at is None


@pytest.fixture
def local_member_control():
    RoleControl.objects.get_or_create(pk=1)
    with patch("accounts.role_admin.local_enabled", return_value=True):
        user = User.objects.create_user("base-root@example.invalid", password="Synthetic root password 91!")
        MFADevice.objects.create(user=user, encrypted_seed=mfa.encrypt_seed(user, pyotp.random_base32()))
        role_admin.bootstrap_local(user.email)
        client = Client()
        client.force_login(user)
        session = client.session
        session[mfa.MARKER] = {"user": user.pk, "epoch": user.mfa_epoch, "at": int(timezone.now().timestamp())}
        session.save()
        yield user, client


def test_base_role_exclusion_is_explained(local_member_control):
    _, client = local_member_control
    eligible = Role.objects.create(name="Geeignete Testrolle")
    RolePermission.objects.create(role=eligible, permission=PermissionCode.CONTENT_READ_INTERNAL)
    role = Role.objects.create(name="Gemischte Testrolle")
    RolePermission.objects.create(role=role, permission=PermissionCode.CONTENT_READ_INTERNAL)
    RolePermission.objects.create(role=role, permission=PermissionCode.MEMBERS_MANAGE)
    response = client.get(reverse("accounts:role_base"))
    assert response.status_code == 200
    html = response.content.decode()
    assert "Gemischte Testrolle" in html
    assert "Privilegierte Rechte: Mitglieder verwalten" in html
    assert "Nicht privilegiert und damit für eine Grundrolle zulässig" in html
    for label in (
        "Eigenes Profil lesen", "Eigenes Profil bearbeiten", "Interne Nachrichten lesen",
        "Mitgliedertermine lesen", "Mitglieder lesen", "Eigene geschützte Dokumente lesen",
        "Gemeinschaftliche geschützte Dokumente lesen",
    ):
        assert label in html
    assert "Mitgliedschaftstypen pflegen" not in html
    assert 'data-tone="success"' in html and 'data-portal-icon="check-circle"' in html
    assert 'data-tone="error"' in html and 'data-portal-icon="x-circle"' in html
    assert "Als Grundrolle auswählbar" in html
    assert str(role.pk) not in dict(response.context["form"].fields["role"].choices)
    assert str(eligible.pk) in dict(response.context["form"].fields["role"].choices)
