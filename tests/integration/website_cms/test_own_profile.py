import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from accounts.models import DirectPermissionGrant, User
from accounts.permissions import PermissionCode
from members import member_admin
from members.models import Member, MemberChange, Membership, MembershipStatusPeriod, MembershipType

pytestmark = pytest.mark.django_db

READ = PermissionCode.PROFILE_READ_OWN
EDIT = PermissionCode.PROFILE_EDIT_OWN


def create_profile(name, *codes):
    user = User.objects.create_user(f"{name}@example.invalid", password="Synthetic profile passphrase 39!")
    member = Member.objects.create(
        member_number=f"IV-{name}", given_names="Demo", family_name=name, user=user,
        contact_email=user.email, street="Alte Straße 1",
    )
    day = timezone.localdate()
    Membership.objects.create(
        member=member, membership_type=MembershipType.objects.get(key="ORDINARY"), valid_from=day, recorded_by=user,
    )
    MembershipStatusPeriod.objects.create(member=member, status="active", valid_from=day, recorded_by=user)
    for code in codes:
        DirectPermissionGrant.objects.create(user=user, permission=code)
    client = Client()
    client.force_login(user)
    return user, member, client


def contact_data(obj, **extra):
    return {
        "expected": member_admin.revision(obj), "street": "Neue Straße 2", "postal_code": "01234",
        "locality": "Musterort", "phone": "+49 1234", "mobile": "", **extra,
    }


def test_own_profile_contact_changes_are_audited_and_allowlisted(local_cms):
    user, member, client = create_profile("own-profile", READ, EDIT)
    _, other, _ = create_profile("other-secret-profile")
    path = reverse("accounts:profile")
    action = reverse("accounts:profile_contact")
    page = client.get(path, {"member": other.pk})
    assert page.status_code == 200
    assert b"IV-own-profile" in page.content
    assert b"IV-other-secret-profile" not in page.content
    assert b"Kontaktdaten speichern" in page.content
    assert "no-store" in page["Cache-Control"]
    data = contact_data(
        member, member=other.pk, given_names="Manipuliert", member_number="Falsch",
        contact_email="falsch@example.invalid", membership_type="HONORARY",
    )
    assert client.post(action, data).status_code == 302
    member.refresh_from_db()
    other.refresh_from_db()
    assert member.street == "Neue Straße 2"
    assert member.postal_code == "01234"
    assert member.given_names == "Demo"
    assert member.member_number == "IV-own-profile"
    assert member.contact_email == user.email
    assert other.street == "Alte Straße 1"
    event = MemberChange.objects.get(member=member, action="contact")
    assert event.actor_id == user.pk
    assert event.details["source"] == "self_service"
    assert event.details["changes"]["street"] == {"before": "Alte Straße 1", "after": "Neue Straße 2"}
    assert client.post(action, data).status_code == 400
    assert MemberChange.objects.filter(member=member).count() == 1
    assert client.post(action, contact_data(member)).status_code == 302
    assert MemberChange.objects.filter(member=member).count() == 1


def test_profile_permissions_revocation_and_csrf(local_cms):
    user, member, client = create_profile("readonly-profile", READ)
    action = reverse("accounts:profile_contact")
    path = reverse("accounts:profile")
    assert b"IV-readonly-profile" in client.get(path).content
    assert b"Kontaktdaten speichern" not in client.get(path).content
    assert client.post(action, contact_data(member)).status_code == 403
    edit = DirectPermissionGrant.objects.create(user=user, permission=EDIT)
    assert b"Kontaktdaten speichern" in client.get(path).content
    protected = Client(enforce_csrf_checks=True)
    protected.force_login(user)
    assert protected.post(action, contact_data(member)).status_code == 403
    edit.revoked_at = timezone.now()
    edit.save(update_fields=["revoked_at"])
    assert client.post(action, contact_data(member)).status_code == 403
    DirectPermissionGrant.objects.filter(user=user, permission=READ).update(revoked_at=timezone.now())
    page = client.get(path)
    assert b"IV-readonly-profile" not in page.content
    assert "Eigenes Profil lesen".encode() in page.content
    assert client.post(action, contact_data(member)).status_code == 403
    assert Client().post(action, contact_data(member)).status_code == 403
    assert client.get(action).status_code == 405
    assert not MemberChange.objects.filter(member=member).exists()


def test_profile_object_scope_is_bound_to_the_actual_member(local_cms):
    user, member, client = create_profile("scoped-profile")
    _, other, _ = create_profile("scoped-other")
    for code in (READ, EDIT):
        DirectPermissionGrant.objects.create(
            user=user, permission=code, scope_resource="profile", scope_id=str(other.pk),
        )
    path = reverse("accounts:profile")
    action = reverse("accounts:profile_contact")
    assert b"IV-scoped-profile" not in client.get(path).content
    assert client.post(action, contact_data(member, member=other.pk)).status_code == 403
    DirectPermissionGrant.objects.filter(user=user).update(scope_id=str(member.pk))
    assert b"IV-scoped-profile" in client.get(path).content
    assert client.post(action, contact_data(member)).status_code == 302
    other.refresh_from_db()
    assert other.street == "Alte Straße 1"


def test_profile_unavailability_explains_own_binding_without_member_data(local_cms):
    _, member, client = create_profile("inactive-profile", READ, EDIT)
    path = reverse("accounts:profile")
    # Use suspended membership to retain an authenticated session while
    # denying the member profile under the active-membership policy.
    member.status_periods.update(status="suspended")
    page = client.get(path)
    assert page.status_code == 200
    assert b"keine aktive Mitgliedschaft" in page.content
    assert b"IV-inactive-profile" not in page.content
    member.user = None
    member.save(update_fields=["user"])
    page = client.get(path)
    assert page.status_code == 200
    assert b"noch keinem Mitglied zugeordnet" in page.content
    assert b"IV-inactive-profile" not in page.content
