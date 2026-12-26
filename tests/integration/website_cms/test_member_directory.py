from datetime import date, timedelta

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from members.models import Member, Membership, MembershipStatusPeriod, MembershipType

from .helpers import account
from .test_own_profile import create_profile

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]


def add_member(actor, number, *, status="active", archived=False, membership_start=None,
               with_membership=True, with_status=True, suspended=False, **fields):
    member = Member.objects.create(
        member_number=number, given_names=fields.pop("given_names", "Demo"),
        family_name=fields.pop("family_name", number), archived_at=timezone.now() if archived else None,
        rights_suspended=suspended, **fields,
    )
    day = membership_start or timezone.localdate()
    if with_membership:
        Membership.objects.create(
            member=member, membership_type=MembershipType.objects.get(key="ORDINARY"),
            valid_from=day, recorded_by=actor,
        )
    if with_status:
        MembershipStatusPeriod.objects.create(
            member=member, status=status, valid_from=day, recorded_by=actor,
        )
    return member


def directory_url():
    return reverse("accounts:member_directory")


def test_directory_shows_active_allowlisted_contacts_only(local_cms):
    actor, _ = account("directory-actor")
    _, viewer, client = create_profile("directory-viewer")
    visible = add_member(
        actor, "IV-SECRET-77", given_names="Sichtbar", family_name="Kontakt",
        birth_date=date(1990, 1, 1), street="Honigweg 7", postal_code="12345",
        locality="Brohltal", phone="0123 456", mobile="0170 999",
        contact_email="sichtbar@example.invalid", suspended=True,
    )
    legal = add_member(
        actor, "IV-LEGAL-1", person_kind="legal", organization_name="Imkerverein Test GmbH",
        given_names="Vertretung", family_name="Person", street="Vereinsweg 1",
        postal_code="54321", locality="Testort", contact_email="verein@example.invalid",
    )
    page = client.get(directory_url())
    assert page.status_code == 200
    html = page.content.decode()
    assert "Mitgliederübersicht" in html
    assert "Sichtbar Kontakt" in html and "0123 456" in html and "0170 999" in html
    assert "Honigweg 7" in html and "12345 Brohltal" in html and "sichtbar@example.invalid" in html
    assert "Imkerverein Test GmbH" in html and "Vereinsweg 1" in html
    # Allowlist: no member number, birth date, membership type, account or login metadata.
    assert "IV-SECRET-77" not in html and "IV-LEGAL-1" not in html
    assert "1990" not in html and "01.01.1990" not in html
    assert "Mitgliedsnummer" not in html
    assert "Ordentliche Mitglieder" not in html
    # rights_suspended does not remove an otherwise active member from the directory.
    assert visible.pk in {member.pk for member in page.context["page_obj"]}
    assert legal.pk in {member.pk for member in page.context["page_obj"]}
    assert viewer.pk in {member.pk for member in page.context["page_obj"]}


def test_directory_excludes_inactive_archived_and_future_memberships(local_cms):
    actor, _ = account("directory-filter-actor")
    _, _, client = create_profile("directory-filter-viewer")
    ended = add_member(actor, "IV-ended", family_name="Beendet", status="ended")
    suspended_status = add_member(actor, "IV-suspended-status", family_name="Gesperrt", status="suspended")
    archived = add_member(actor, "IV-archived", family_name="Archiviert", archived=True)
    future = add_member(
        actor, "IV-future", family_name="Zukunft",
        membership_start=timezone.localdate() + timedelta(days=1),
    )
    no_membership = add_member(
        actor, "IV-no-membership", family_name="OhneTyp", with_membership=False,
    )
    no_status = add_member(
        actor, "IV-no-status", family_name="OhneStatus", with_status=False,
    )
    active = add_member(actor, "IV-active", family_name="SichtbarAktiv")
    page = client.get(directory_url())
    assert page.status_code == 200
    html = page.content.decode()
    for excluded in (ended, suspended_status, archived, future, no_membership, no_status):
        assert excluded.family_name not in html
    assert active.family_name in html


def test_directory_rejects_anonymous_unbound_inactive_and_uneligible_accounts(local_cms):
    url = directory_url()
    assert Client().get(url).status_code == 403
    _, unbound = account("directory-unbound")
    assert unbound.get(url).status_code == 403
    _, ended_member, ended_viewer = create_profile("directory-ended-viewer")
    ended_member.status_periods.update(status="ended")
    assert ended_viewer.get(url).status_code == 403
    _, archived_member, archived_viewer = create_profile("directory-archived-viewer")
    archived_member.archived_at = timezone.now()
    archived_member.save(update_fields=["archived_at"])
    assert archived_viewer.get(url).status_code == 403
    inactive_user, inactive_member, inactive_viewer = create_profile("directory-inactive-user")
    inactive_user.is_active = False
    inactive_user.save(update_fields=["is_active"])
    assert inactive_viewer.get(url).status_code == 403
    # A non-synthetic local account fails the eligible-account check.
    real = User.objects.create_user("real-contact@example.com", password="Synthetic local pass 42!")
    member = Member.objects.create(
        member_number="IV-real", given_names="Demo", family_name="Real", user=real,
        contact_email="real-contact@example.com",
    )
    day = timezone.localdate()
    Membership.objects.create(
        member=member, membership_type=MembershipType.objects.get(key="ORDINARY"),
        valid_from=day, recorded_by=real,
    )
    MembershipStatusPeriod.objects.create(member=member, status="active", valid_from=day, recorded_by=real)
    real_client = Client()
    real_client.force_login(real)
    assert real_client.get(url).status_code == 403


def test_directory_navigation_visible_only_for_active_bound_members(local_cms):
    _, viewer, client = create_profile("directory-nav-viewer")
    home = client.get(reverse("accounts:home"))
    assert home.status_code == 200
    assert directory_url().encode() in home.content
    _, unbound = account("directory-nav-unbound")
    assert directory_url().encode() not in unbound.get(reverse("accounts:home")).content
    _, ended, ended_client = create_profile("directory-nav-ended")
    ended.status_periods.update(status="ended")
    ended_page = ended_client.get(reverse("accounts:home"))
    assert directory_url().encode() not in ended_page.content


def test_directory_pagination_and_constant_query_count(local_cms):
    actor, _ = account("directory-query-actor")
    _, _, client = create_profile("directory-query-viewer")
    for index in range(24):
        add_member(actor, f"IV-query-{index:02}", family_name=f"Query {index:02}")
    with CaptureQueriesContext(connection) as small:
        first = client.get(directory_url())
    assert first.status_code == 200
    assert first.context["page_obj"].paginator.count == 25
    assert len(first.context["page_obj"]) == 25
    assert b"portal-pagination" not in first.content
    for index in range(24, 32):
        add_member(actor, f"IV-query-{index:02}", family_name=f"Query {index:02}")
    with CaptureQueriesContext(connection) as large:
        second = client.get(directory_url())
    assert second.status_code == 200
    assert second.context["page_obj"].paginator.count == 33
    assert len(second.context["page_obj"]) == 25
    assert b'rel="next"' in second.content
    assert b"page=2" in second.content
    page_two = client.get(directory_url(), {"page": 2})
    assert page_two.status_code == 200
    assert len(page_two.context["page_obj"]) == 8
    assert len(large) <= len(small) + 1, (len(small), len(large))
