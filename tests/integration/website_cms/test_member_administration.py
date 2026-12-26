from datetime import timedelta

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from accounts import mfa
from accounts.models import DirectPermissionGrant, User
from accounts.permissions import PermissionCode
from members import member_admin
from members.models import (
    ApplicationDecision,
    Member,
    MemberChange,
    MembershipApplication,
    MembershipStatusPeriod,
    MembershipType,
)

from .helpers import account

# Fixture accounts use force_login; real authentication tests retain Argon2.
pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]


def create_member(number, name):
    return Member.objects.create(member_number=number, given_names=name, family_name="Biene")


def test_member_scope_and_contact(local_cms):
    first = create_member("IV-1", "Erste")
    second = create_member("IV-2", "Zweite")
    actor, manager = account("member-scoped", PermissionCode.MEMBERS_MANAGE, scope=("members", str(first.pk)))
    index = reverse("member_admin:index")
    detail = reverse("member_admin:detail", kwargs={"key": first.pk})
    assert b"Erste" in manager.get(index).content
    assert b"Zweite" not in manager.get(index).content
    assert manager.get(reverse("member_admin:detail", kwargs={"key": second.pk})).status_code == 404
    assert Client().get(index).status_code == 403
    _, reader = account("member-reader", PermissionCode.MEMBERS_READ)
    assert reader.get(detail).status_code == 200
    assert reader.post(detail, {}).status_code == 403
    data = {"expected": member_admin.revision(first), "given_names": "Neu", "family_name": "Biene"}
    assert manager.post(detail, data).status_code == 302
    first.refresh_from_db()
    assert first.given_names == "Neu"
    event = MemberChange.objects.get(member=first, action="contact")
    assert event.actor_id == actor.pk
    assert event.details["changes"]["given_names"] == {"before": "Erste", "after": "Neu"}
    page = manager.get(detail)
    assert page.context["audit"][0]["changes"][0]["before"] == "Erste"
    assert actor.email.encode() in page.content
    reader_page = reader.get(detail)
    assert reader_page.context["audit"][0]["changes"] == []
    assert b"Vorher:" not in reader_page.content
    assert manager.post(detail, data).status_code == 400
    assert MemberChange.objects.filter(member=first).count() == 1


def test_members_read_without_mfa_can_list_and_view_detail(local_cms):
    first = create_member("IV-no-mfa-1", "Sichtbar")
    create_member("IV-no-mfa-2", "Zweite")
    user = User.objects.create_user("member-reader-no-mfa@example.invalid",
                                    password="Synthetic read-only passphrase 39!")
    DirectPermissionGrant.objects.create(user=user, permission=PermissionCode.MEMBERS_READ)
    assert not mfa.requires_mfa(user)
    client = Client()
    client.force_login(user)
    index = client.get(reverse("member_admin:index"))
    assert index.status_code == 200
    assert b"Sichtbar" in index.content and b"Zweite" in index.content
    detail = client.get(reverse("member_admin:detail", kwargs={"key": first.pk}))
    assert detail.status_code == 200
    assert b"Sichtbar" in detail.content
    assert client.post(reverse("member_admin:detail", kwargs={"key": first.pk}), {}).status_code == 403
    assert client.get(reverse("member_admin:export")).status_code == 403


def application(email, *, verified=True):
    now = timezone.now()
    return MembershipApplication.objects.create(
        given_names="Demo", family_name="Antrag", email=email, notice_version="local-v2",
        created_at=now - timedelta(minutes=5), expires_at=now + timedelta(hours=1),
        verified_at=now if verified else None, token_digest=None if verified else "a" * 64,
    )


def test_admission_once_and_rejection(local_cms):
    _, board = account("admission-board", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBERS_APPLICATIONS)
    _, review = account("admission-review", PermissionCode.MEMBERS_APPLICATIONS)
    app = application("admit@example.invalid")
    path = reverse("member_application_admin:decide", kwargs={"key": app.pk})
    kind = MembershipType.objects.get(key="ORDINARY")
    data = {"outcome": "approved", "person_kind": "adult", "membership_type": kind.pk, "entry_date": timezone.localdate().isoformat(),
            "confirm": "on", "decision_date": timezone.localdate().isoformat(),
            "late_entry_exception": "on",
            "late_entry_reason": "Synthetischer Ausnahmegrund",
            "resolution_reference": "Synthetischer Vorstandsbeschluss"}
    assert review.post(path, data).status_code == 403
    assert board.post(path, data).status_code == 302
    assert board.post(path, data).status_code == 302
    member = Member.objects.get()
    assert member.user_id is None and member.contact_email == app.email
    assert member.memberships.get().membership_type == kind
    assert member.status_periods.get().status == "active"
    assert ApplicationDecision.objects.get(application=app).member == member
    assert MemberChange.objects.filter(member=member, action="admission").count() == 1
    other = application("reject@example.invalid")
    reject = reverse("member_application_admin:decide", kwargs={"key": other.pk})
    assert board.post(reject, {"outcome": "rejected", "confirm": "on", "decision_date": timezone.localdate().isoformat(),
            "resolution_reference": "Synthetischer Vorstandsbeschluss"}).status_code == 302
    assert ApplicationDecision.objects.get(application=other).member_id is None
    assert Member.objects.count() == 1
    unverified = application("unverified@example.invalid", verified=False)
    assert board.post(reverse("member_application_admin:decide", kwargs={"key": unverified.pk}), data).status_code == 404


def test_admission_duplicate_and_mfa(local_cms):
    create_member("IV-existing", "Demo")
    Member.objects.filter(member_number="IV-existing").update(contact_email="existing@example.invalid")
    app = application("existing@example.invalid")
    url = reverse("member_application_admin:decide", kwargs={"key": app.pk})
    kind = MembershipType.objects.get(key="ORDINARY")
    data = {"outcome": "approved", "person_kind": "adult", "membership_type": kind.pk, "entry_date": timezone.localdate().isoformat(),
            "confirm": "on", "decision_date": timezone.localdate().isoformat(),
            "late_entry_exception": "on",
            "late_entry_reason": "Synthetischer Ausnahmegrund",
            "resolution_reference": "Synthetischer Vorstandsbeschluss"}
    _, no_mfa = account("admission-no-mfa", PermissionCode.MEMBERS_MANAGE,
                        PermissionCode.MEMBERS_APPLICATIONS, verified=False)
    assert no_mfa.post(url, data).status_code == 403
    _, board = account("admission-duplicate", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBERS_APPLICATIONS)
    assert board.post(url, data).status_code == 400
    assert Member.objects.count() == 1
    assert not ApplicationDecision.objects.exists()

def test_honorary_admission_rejected(local_cms):
    _, board = account("honorary-admission", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBERS_APPLICATIONS)
    app = application("honorary@example.invalid")
    path = reverse("member_application_admin:decide", kwargs={"key": app.pk})
    data = {"outcome": "approved", "person_kind": "adult", "membership_type": MembershipType.objects.get(key="HONORARY").pk,
            "entry_date": timezone.localdate().isoformat(), "confirm": "on", "decision_date": timezone.localdate().isoformat(),
            "late_entry_exception": "on",
            "late_entry_reason": "Synthetischer Ausnahmegrund",
            "resolution_reference": "Synthetischer Vorstandsbeschluss"}
    assert board.post(path, data).status_code == 400
    assert not ApplicationDecision.objects.exists()
    assert not Member.objects.exists()

def test_missing_resolution_rejected(local_cms):
    _, board = account("missing-resolution", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBERS_APPLICATIONS)
    app = application("resolution@example.invalid")
    path = reverse("member_application_admin:decide", kwargs={"key": app.pk})
    data = {"outcome": "approved", "person_kind": "adult", "membership_type": MembershipType.objects.get(key="ORDINARY").pk,
            "entry_date": timezone.localdate().isoformat(), "confirm": "on",
            "late_entry_exception": "on",
            "late_entry_reason": "Synthetischer Ausnahmegrund",
            "decision_date": timezone.localdate().isoformat(), "resolution_reference": ""}
    assert board.post(path, data).status_code == 400
    assert not ApplicationDecision.objects.exists()
    assert not Member.objects.exists()

def test_minor_and_legal_admission_require_representation(local_cms):
    _, board = account("representation-board", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBERS_APPLICATIONS)
    app = application("minor@example.invalid")
    path = reverse("member_application_admin:decide", kwargs={"key": app.pk})
    data = {"outcome": "approved", "person_kind": "minor", "membership_type": MembershipType.objects.get(key="ORDINARY").pk,
            "entry_date": timezone.localdate().isoformat(), "decision_date": timezone.localdate().isoformat(),
            "late_entry_exception": "on",
            "late_entry_reason": "Synthetischer Ausnahmegrund",
            "resolution_reference": "Vorstand Test", "confirm": "on"}
    assert board.post(path, data).status_code == 400
    assert not Member.objects.exists()
    data["representation_reference"] = "Zustimmungsnachweis Test"
    assert board.post(path, data).status_code == 302
    assert Member.objects.get().person_kind == "minor"
    assert ApplicationDecision.objects.get().representation_reference == data["representation_reference"]

def test_configured_custom_ordinary_type_is_admissible(local_cms):
    _, board = account("custom-type-board", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBERS_APPLICATIONS)
    app = application("custom-type@example.invalid")
    path = reverse("member_application_admin:decide", kwargs={"key": app.pk})
    kind = MembershipType.objects.create(key="CUSTOM-ADMISSION", name="Ordentlicher Sondertyp",
                                         statutory_class="ordinary")
    data = {"outcome": "approved", "person_kind": "adult", "membership_type": kind.pk,
            "entry_date": timezone.localdate().isoformat(), "decision_date": timezone.localdate().isoformat(),
            "late_entry_exception": "on",
            "late_entry_reason": "Synthetischer Ausnahmegrund",
            "resolution_reference": "Vorstand Test", "confirm": "on"}
    assert board.post(path, data).status_code == 302
    assert Member.objects.get().memberships.get().membership_type == kind


def test_member_pagination_keeps_search_and_page_boundaries(local_cms):
    for index in range(26):
        create_member(f"IV-page-{index}", f"Treffer {index:02}")
    create_member("IV-other", "Andere")
    _, reader = account("pagination-reader", PermissionCode.MEMBERS_READ)
    index_url = reverse("member_admin:index")
    first = reader.get(index_url, {"q": "Treffer"})
    assert first.context["page_obj"].paginator.count == 26
    assert b'class="portal-pagination"' in first.content
    assert "1–25 von 26".encode() in first.content
    assert b"Seite 1 von 2" in first.content
    assert b'rel="prev"' not in first.content
    assert b'href="?q=Treffer&amp;page=2"' in first.content
    last = reader.get(index_url, {"q": "Treffer", "page": 2})
    assert "26–26 von 26".encode() in last.content
    assert b"Seite 2 von 2" in last.content
    assert b'rel="next"' not in last.content
    assert b'href="?q=Treffer&amp;page=1"' in last.content


@pytest.mark.parametrize("outcome", ["approved", "rejected"])
def test_decision_ignores_irrelevant_fields(local_cms, outcome):
    _, board = account("conditional-decision", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBERS_APPLICATIONS)
    app = application("conditional@example.invalid")
    path = reverse("member_application_admin:decide", kwargs={"key": app.pk})
    page = board.get(path)
    assert b'data-person-kinds="legal"' in page.content
    assert b'data-person-kinds="minor legal"' in page.content
    assert b"data-admission-fields" in page.content
    assert b"membership-fields.js" in page.content
    assert b'class="form-choice"' in page.content
    data = {"outcome": outcome, "person_kind": "adult", "organization_name": "Irrelevant",
            "representation_reference": "Irrelevant", "confirm": "on",
            "decision_date": timezone.localdate().isoformat(), "resolution_reference": "Vorstand Test",
            "late_entry_exception": "on",
            "late_entry_reason": "Synthetischer Ausnahmegrund",
            "membership_type": MembershipType.objects.get(key="ORDINARY").pk,
            "entry_date": timezone.localdate().isoformat()}
    if outcome == "rejected":
        data.update({"membership_type": "invalid", "entry_date": "invalid", "person_kind": "invalid"})
    assert board.post(path, data).status_code == 302
    decision = ApplicationDecision.objects.get(application=app)
    assert decision.representation_reference == ""
    if outcome == "approved":
        assert decision.member.person_kind == "adult"
        assert decision.member.organization_name == ""
    else:
        assert decision.member_id is None


def test_decision_legal_application_preserves_identity_and_requires_proof(local_cms):
    _, board = account("legal-conditional", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBERS_APPLICATIONS)
    app = application("legal-conditional@example.invalid")
    app.person_kind = "legal"
    app.organization_name = "Demo Verein"
    app.save(update_fields=["person_kind", "organization_name"])
    path = reverse("member_application_admin:decide", kwargs={"key": app.pk})
    form = board.get(path).context["form"]
    assert form.fields["person_kind"].disabled
    assert form.fields["organization_name"].disabled
    data = {"outcome": "approved", "person_kind": "adult", "organization_name": "Manipuliert",
            "confirm": "on", "decision_date": timezone.localdate().isoformat(),
            "late_entry_exception": "on",
            "late_entry_reason": "Synthetischer Ausnahmegrund",
            "resolution_reference": "Vorstand Test", "membership_type": MembershipType.objects.get(key="ORDINARY").pk,
            "entry_date": timezone.localdate().isoformat()}
    response = board.post(path, data)
    assert response.status_code == 400
    assert "representation_reference" in response.context["form"].errors
    data["representation_reference"] = "Vertretungsnachweis Test"
    assert board.post(path, data).status_code == 302
    member = Member.objects.get()
    assert member.person_kind == "legal" and member.organization_name == "Demo Verein"


@pytest.mark.parametrize(("state", "symbol", "label"), [
    ("active", "check-circle", "Aktiv"),
    ("deceased", "skull", "Verstorben"),
    ("excluded", "ban", "Ausgeschlossen"),
    ("ended", "logout", "Ausgetreten"),
    ("dissolved", "building-off", "Aufgelöst"),
    ("suspended", "lock", "Gesperrt"),
    ("pending", "clock", "Offen"),
])
def test_member_status_pictograms(local_cms, state, symbol, label):
    actor, reader = account("pictogram-reader", PermissionCode.MEMBERS_READ)
    member = create_member("IV-icons", "Demo")
    member.contact_email = "icons@example.invalid"
    member.save(update_fields=["contact_email"])
    MembershipStatusPeriod.objects.create(member=member, status=state, valid_from=timezone.localdate(),
                                          recorded_by=actor)
    for url in (reverse("member_admin:index"), reverse("member_admin:detail", kwargs={"key": member.pk})):
        response = reader.get(url)
        assert response.status_code == 200
        assert f'data-portal-icon="{symbol}"'.encode() in response.content
        assert label.encode() in response.content
        assert b'data-portal-icon="mail"' in response.content
        assert b"icons@example.invalid" in response.content
        assert b"aria-hidden=\"true\"" in response.content


def test_manual_admission_without_email(local_cms):
    _, board = account("manual-admit", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBERS_APPLICATIONS)
    _, reader = account("manual-reader", PermissionCode.MEMBERS_READ)
    path = reverse("member_admin:manual_admission")
    assert reader.get(path).status_code == 403
    assert reader.post(path).status_code == 403
    assert path.encode() in board.get(reverse("member_admin:index")).content
    data = {"person_kind": "adult", "given_names": "Papier", "family_name": "Biene",
            "street": "Teststraße 1", "postal_code": "01234", "locality": "Testort",
            "birth_date": "", "membership_type": MembershipType.objects.get(key="ORDINARY").pk,
            "entry_date": timezone.localdate().isoformat(), "decision_date": timezone.localdate().isoformat(),
            "late_entry_exception": "on",
            "late_entry_reason": "Synthetischer Ausnahmegrund",
            "resolution_reference": "Vorstand Test", "paper_reference": "Papierantrag Test", "confirm": "on"}
    assert board.post(path, {**data, "paper_reference": ""}).status_code == 400
    assert board.post(path, data).status_code == 302
    member = Member.objects.get()
    assert member.contact_email == "" and member.user_id is None and member.birth_date is None
    assert member.member_number == "1"
    assert not MembershipApplication.objects.exists() and not ApplicationDecision.objects.exists()
    assert member.changes.get(action="manual_admission").details["paper_reference"] == "Papierantrag Test"
    assert board.post(path, data).status_code == 400
    assert Member.objects.count() == 1



def test_generated_member_numbers_are_sequential_after_existing_numeric_numbers(local_cms):
    create_member("41", "Bestand")
    create_member("IV-legacy", "Altbestand")
    _, board = account("number-board", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBERS_APPLICATIONS)
    path = reverse("member_admin:manual_admission")
    base = {
        "person_kind": "adult", "street": "Teststraße 1", "postal_code": "01234",
        "locality": "Testort", "birth_date": "",
        "membership_type": MembershipType.objects.get(key="ORDINARY").pk,
        "entry_date": timezone.localdate().isoformat(), "decision_date": timezone.localdate().isoformat(),
        "late_entry_exception": "on",
        "late_entry_reason": "Synthetischer Ausnahmegrund",
        "resolution_reference": "Vorstand Test", "confirm": "on",
    }
    assert board.post(path, {
        **base, "given_names": "Erste", "family_name": "Neu", "paper_reference": "Antrag 1",
    }).status_code == 302
    assert board.post(path, {
        **base, "given_names": "Zweite", "family_name": "Neu", "paper_reference": "Antrag 2",
    }).status_code == 302
    generated = set(Member.objects.filter(given_names__in=["Erste", "Zweite"]).values_list(
        "member_number", flat=True,
    ))
    assert generated == {"42", "43"}
    assert set(Member.objects.values_list("member_number", flat=True)) == {"41", "42", "43", "IV-legacy"}


def test_member_detail_overview_keeps_intake_separate(local_cms):
    member = create_member("IV-overview", "Übersicht")
    _, reader = account("overview-reader", PermissionCode.MEMBERS_READ)
    url = reverse("member_admin:detail", kwargs={"key": member.pk})
    page = reader.get(url)
    assert page.status_code == 200
    assert b'id="member-overview"' in page.content
    assert b'id="member-membership"' in page.content
    assert b'id="member-online-account"' in page.content
    assert b'id="member-intake"' not in page.content
    assert b"portal-detail-grid--history" in page.content
    member.initial_beekeeping = "keeping"
    member.initial_colony_count = 12
    member.initial_reported_on = timezone.localdate()
    member.save(update_fields=["initial_beekeeping", "initial_colony_count", "initial_reported_on"])
    content = reader.get(url).content
    assert content.index(b'id="member-membership"') < content.index(b'id="member-online-account"')
    assert content.index(b'id="member-online-account"') < content.index(b'id="member-intake"')
    assert b"<dd>12</dd>" in content
    assert b"Keine verbindliche Jahresmeldung oder Beitragsgrundlage." in content


def test_classify_unknown_person_with_scope_and_audit(local_cms):
    first = create_member("IV-person-kind", "Bestand")
    second = create_member("IV-person-kind-other", "Andere")
    actor, manager = account("person-kind-manager", PermissionCode.MEMBERS_MANAGE,
                             scope=("members", str(first.pk)))
    _, reader = account("person-kind-reader", PermissionCode.MEMBERS_READ)
    url = reverse("member_admin:person_classification", kwargs={"key": first.pk})
    detail = reverse("member_admin:detail", kwargs={"key": first.pk})
    assert url.encode() in manager.get(detail).content
    assert url.encode() not in reader.get(detail).content
    assert reader.get(url).status_code == 403
    assert manager.get(reverse("member_admin:person_classification", kwargs={"key": second.pk})).status_code == 404
    data = {"expected": member_admin.revision(first), "person_kind": "adult",
            "reference": "Bestandsprüfung", "confirm": "on"}
    assert reader.post(url, data).status_code == 403
    assert manager.post(url, {**data, "reference": ""}).status_code == 400
    assert manager.post(url, data).status_code == 302
    first.refresh_from_db()
    assert first.person_kind == "adult" and first.user_id is None
    assert first.changes.get(action="person_classified").actor == actor
    assert manager.post(url, data).status_code == 400
    assert first.changes.count() == 1
    assert url.encode() not in manager.get(detail).content


def test_person_classification_representation_and_bound_account(local_cms):
    _, manager = account("person-kind-board", PermissionCode.MEMBERS_MANAGE)
    obj = create_member("IV-person-legal", "Vertretung")
    url = reverse("member_admin:person_classification", kwargs={"key": obj.pk})
    data = {"expected": member_admin.revision(obj), "person_kind": "legal",
            "organization_name": "Demo Organisation", "reference": "Bestandsprüfung", "confirm": "on"}
    assert manager.post(url, data).status_code == 400
    assert manager.post(url, {**data, "representation_reference": "Vertretungsnachweis"}).status_code == 302
    obj.refresh_from_db()
    assert obj.person_kind == "legal" and obj.organization_name == "Demo Organisation"
    other = create_member("IV-person-bound", "Konto")
    user, _ = account("person-kind-bound-user")
    other.user = user
    other.save(update_fields=["user"])
    other_url = reverse("member_admin:person_classification", kwargs={"key": other.pk})
    bound = {"expected": member_admin.revision(other), "person_kind": "minor", "reference": "Prüfung",
             "representation_reference": "Zustimmung", "confirm": "on"}
    assert manager.post(other_url, bound).status_code == 400
    other.refresh_from_db()
    assert other.person_kind == "unknown" and other.user_id == user.pk
    assert manager.post(other_url, {**bound, "person_kind": "adult"}).status_code == 302
    other.refresh_from_db()
    assert other.person_kind == "adult" and other.user_id == user.pk

def test_legacy_audit_without_values_is_explicit(local_cms):
    member = create_member("IV-audit-legacy", "Aktuell")
    actor, manager = account("legacy-audit-manager", PermissionCode.MEMBERS_MANAGE)
    MemberChange.objects.create(member=member, actor=actor, action="contact", details={"fields": ["locality"]})
    page = manager.get(reverse("member_admin:detail", kwargs={"key": member.pk}))
    assert page.status_code == 200
    assert "Vorher-/Nachher-Werte wurden damals nicht gespeichert." in page.content.decode()
    assert "Geändertes Feld" in page.content.decode()


def test_member_list_compact_values_keep_full_values(local_cms):
    actor, reader = account("compact-reader", PermissionCode.MEMBERS_READ)
    number = "IV-" + "a" * 32
    email = "very-long-synthetic-member-address@example.invalid"
    member = create_member(number, "Sehr langer synthetischer Vorname")
    member.contact_email = email
    member.save(update_fields=["contact_email"])
    MembershipStatusPeriod.objects.create(member=member, status="excluded", valid_from=timezone.localdate(),
                                          recorded_by=actor)
    response = reader.get(reverse("member_admin:index"))
    assert response.status_code == 200
    assert b"Ausgeschlossen" in response.content
    assert b'member-column-status' in response.content
    assert f'data-copy-text="{number}"'.encode() in response.content
    assert f'data-copy-text="{email}"'.encode() in response.content
    assert f'href="mailto:{email}"'.encode() in response.content
    assert b'E-Mail-Adresse kopieren' in response.content
    assert b'Mitgliedsnummer kopieren' in response.content
    assert b'compact-value-text' in response.content
    assert b'role="status" aria-live="polite" data-copy-feedback' in response.content
