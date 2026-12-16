import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import DirectPermissionGrant, User
from accounts.permissions import PermissionCode
from members import member_admin
from members.models import (
    Member,
    MemberChange,
    Membership,
    MembershipStatusPeriod,
    MembershipType,
    ProfileChangeRequest,
)

from .helpers import account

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


def request_data(obj, field="family_name", value="Neuer Name", **extra):
    return {"expected": member_admin.revision(obj), "field": field, "new_value": value,
            "reason": "Synthetische Korrektur", **extra}


def test_protected_profile_change_requires_review_and_object_scope(local_cms):
    user, member, client = create_profile("request-owner", READ, EDIT)
    _, other, _ = create_profile("request-other", READ, EDIT)
    path = reverse("accounts:profile_change_request")
    queue = reverse("member_admin:profile_requests")
    assert client.post(path, request_data(member, member=other.pk)).status_code == 302
    proposal = ProfileChangeRequest.objects.get()
    assert proposal.member_id == member.pk and proposal.requester_id == user.pk
    member.refresh_from_db()
    assert member.family_name == "request-owner"
    assert client.post(path, request_data(member)).status_code == 400
    assert client.get(queue).status_code == 403
    decision = reverse("member_admin:profile_request_decide", args=[proposal.pk])
    data = {"outcome": "approved", "reason": "Identität geprüft"}
    _, reader = account("request-reader", PermissionCode.MEMBERS_READ)
    assert reader.get(queue).status_code == 403
    assert reader.post(decision, data).status_code == 403
    _, wrong = account("request-wrong", PermissionCode.MEMBERS_MANAGE, scope=("members", str(other.pk)))
    assert b"Neuer Name" not in wrong.get(queue).content
    assert wrong.post(decision, data).status_code == 403
    manager, reviewer = account("request-manager", PermissionCode.MEMBERS_MANAGE, scope=("members", str(member.pk)))
    assert b"Neuer Name" in reviewer.get(queue).content
    assert reviewer.post(decision, data).status_code == 302
    member.refresh_from_db()
    other.refresh_from_db()
    proposal.refresh_from_db()
    assert member.family_name == "Neuer Name" and other.family_name == "request-other"
    assert proposal.outcome == "approved" and proposal.decided_by_id == manager.pk
    event = MemberChange.objects.get(member=member, action="profile_request_approved")
    assert event.details["changes"]["family_name"] == {"before": "request-owner", "after": "Neuer Name"}
    assert event.details["reason"] == data["reason"]
    assert reviewer.post(decision, data).status_code == 302
    assert MemberChange.objects.filter(member=member, action="profile_request_approved").count() == 1
    assert b"Genehmigt" in client.get(reverse("accounts:profile")).content


def test_stale_protected_change_can_only_be_rejected(local_cms):
    _, member, client = create_profile("stale-request", READ, EDIT)
    path = reverse("accounts:profile_change_request")
    assert client.post(path, request_data(member)).status_code == 302
    proposal = ProfileChangeRequest.objects.get()
    _, reviewer = account("stale-reviewer", PermissionCode.MEMBERS_MANAGE)
    member.family_name = "Zwischenzeitlich geändert"
    member.save(update_fields=["family_name"])
    decision = reverse("member_admin:profile_request_decide", args=[proposal.pk])
    assert reviewer.post(decision, {"outcome": "approved", "reason": "Prüfung"}).status_code == 302
    proposal.refresh_from_db()
    member.refresh_from_db()
    assert proposal.outcome == "pending" and member.family_name == "Zwischenzeitlich geändert"
    assert reviewer.post(decision, {"outcome": "rejected", "reason": "Veralteter Antrag"}).status_code == 302
    proposal.refresh_from_db()
    assert proposal.outcome == "rejected"
    assert b"Abgelehnt" in client.get(reverse("accounts:profile")).content
    assert client.post(path, request_data(member, "member_number", "FALSCH")).status_code == 400
    assert client.post(path, request_data(member, "birth_date", "2999-01-01")).status_code == 400
    assert ProfileChangeRequest.objects.count() == 1


def test_own_request_can_be_approved_with_member_management_scope(local_cms):
    actor, client = account("self-review", READ, EDIT)
    member = Member.objects.create(
        member_number="IV-self-review", given_names="Demo", family_name="Biene",
        user=actor, contact_email=actor.email,
    )
    day = timezone.localdate()
    Membership.objects.create(
        member=member, membership_type=MembershipType.objects.get(key="ORDINARY"), valid_from=day, recorded_by=actor,
    )
    MembershipStatusPeriod.objects.create(member=member, status="active", valid_from=day, recorded_by=actor)
    path = reverse("accounts:profile_change_request")
    assert client.post(path, request_data(member, "birth_date", "1980-01-02")).status_code == 302
    proposal = ProfileChangeRequest.objects.get(member=member)
    decision = reverse("member_admin:profile_request_decide", args=[proposal.pk])
    data = {"outcome": "approved", "reason": "Eigene Stammdaten geprüft"}
    assert client.post(decision, data).status_code == 403
    grant = DirectPermissionGrant.objects.create(
        user=actor, permission=PermissionCode.MEMBERS_MANAGE,
        scope_resource="members", scope_id=str(member.pk),
    )
    queue = client.get(reverse("member_admin:profile_requests"))
    assert queue.status_code == 200
    assert decision.encode() in queue.content
    assert queue.context["profile_task_count"] == 1
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    assert client.post(decision, data).status_code == 403
    grant.revoked_at = None
    grant.save(update_fields=["revoked_at"])
    assert client.post(decision, data).status_code == 302
    proposal.refresh_from_db()
    member.refresh_from_db()
    assert proposal.outcome == "approved"
    assert proposal.requester_id == proposal.decided_by_id == actor.pk
    assert member.birth_date.isoformat() == "1980-01-02"
    event = MemberChange.objects.get(member=member, action="profile_request_approved")
    assert event.actor_id == actor.pk
    assert event.details["reason"] == data["reason"]
    assert client.get(reverse("accounts:home")).context["profile_task_count"] == 0


def test_withdraw_own_pending_request_clears_work_without_changing_member(local_cms):
    user, member, client = create_profile("withdraw-owner", READ, EDIT)
    _, other, stranger = create_profile("withdraw-stranger", READ, EDIT)
    _, reviewer = account("withdraw-reviewer", PermissionCode.MEMBERS_MANAGE)
    path = reverse("accounts:profile_change_request")
    assert client.post(path, request_data(member)).status_code == 302
    proposal = ProfileChangeRequest.objects.get(member=member)
    action = reverse("accounts:profile_request_withdraw", args=[proposal.pk])
    home = reverse("accounts:home")
    assert reviewer.get(home).context["profile_task_count"] == 1
    assert action.encode() in client.get(reverse("accounts:profile")).content
    assert stranger.post(action).status_code == 403
    assert reviewer.post(action).status_code == 403
    assert Client().post(action).status_code == 403
    assert client.get(action).status_code == 405
    strict = Client(enforce_csrf_checks=True)
    strict.force_login(user)
    assert strict.post(action).status_code == 403
    assert client.post(action).status_code == 302
    proposal.refresh_from_db()
    member.refresh_from_db()
    other.refresh_from_db()
    assert proposal.outcome == "withdrawn"
    assert proposal.decided_by_id == user.pk
    assert member.family_name == "withdraw-owner"
    assert other.family_name == "withdraw-stranger"
    assert MemberChange.objects.filter(member=member, action="profile_request_withdrawn", actor=user).count() == 1
    assert reviewer.get(home).context["profile_task_count"] == 0
    assert "Zurückgezogen".encode() in client.get(reverse("accounts:profile")).content
    assert client.post(action).status_code == 302
    assert MemberChange.objects.filter(member=member, action="profile_request_withdrawn").count() == 1
    decision = reverse("member_admin:profile_request_decide", args=[proposal.pk])
    assert reviewer.post(decision, {"outcome": "approved", "reason": "Veraltete Seite"}).status_code == 302
    proposal.refresh_from_db()
    assert proposal.outcome == "withdrawn"
    assert client.post(path, request_data(member)).status_code == 302
    assert ProfileChangeRequest.objects.filter(member=member, outcome="pending").count() == 1


def test_decision_feedback_is_own_bounded_and_not_a_task(local_cms):
    user, member, client = create_profile("feedback-owner", READ, EDIT)
    other_user, other, stranger = create_profile("feedback-stranger", READ, EDIT)
    _, reviewer = account("feedback-reviewer", PermissionCode.MEMBERS_MANAGE)
    path = reverse("accounts:profile_change_request")
    assert client.post(path, request_data(member)).status_code == 302
    proposal = ProfileChangeRequest.objects.get(member=member)
    decision = reverse("member_admin:profile_request_decide", args=[proposal.pk])
    assert reviewer.post(decision, {"outcome": "approved", "reason": "Prüfung"}).status_code == 302
    home = reverse("accounts:home")

    def get():
        with CaptureQueriesContext(connection) as captured:
            response = client.get(home)
        assert response.status_code == 200
        return response, len(captured)

    def feedback(response):
        return [section for section in response.context["dashboard_sections"]
                if section.title == "Rückmeldungen zu deinen Änderungswünschen"]

    first, baseline = get()
    assert [item.status for item in feedback(first)[0].items] == ["Genehmigt"]
    assert first.context["portal_task_total"] == 0
    assert not feedback(stranger.get(home))
    for obj, actor in ((member, user), (other, other_user)):
        ProfileChangeRequest.objects.bulk_create([
            ProfileChangeRequest(
                member=obj, requester=actor, field="family_name", old_value="Alt", new_value="Neu",
                reason="Test", outcome="rejected", decided_by=actor, decided_at=timezone.now(),
                decision_reason="Test",
            )
            for _ in range(25)
        ])
    grown, queries = get()
    assert len(feedback(grown)[0].items) == 5
    assert queries <= baseline + 1
    assert queries <= 75, (baseline, queries)
    DirectPermissionGrant.objects.filter(user=user, permission=READ).update(revoked_at=timezone.now())
    assert not feedback(client.get(home))


def test_rendered_own_profile_permissions_match_fresh_guards(local_cms):
    from members import profile

    user, member, client = create_profile("profile-render-batch", READ, EDIT)
    response = client.get(reverse("accounts:home"))
    request = response.wsgi_request
    assert profile.render_authorized_member(request).pk == member.pk
    assert profile.render_editable_member(request).pk == member.pk
    with CaptureQueriesContext(connection) as captured:
        profile.render_authorized_member(request)
        profile.render_editable_member(request)
    assert len(captured) == 0
    DirectPermissionGrant.objects.filter(user=user, permission=EDIT).update(revoked_at=timezone.now())
    fresh = client.get(reverse("accounts:home")).wsgi_request
    assert profile.render_authorized_member(fresh).pk == member.pk
    assert profile.render_editable_member(fresh) is None
    request.method = "POST"
    assert profile.render_editable_member(request) is None
