from datetime import date
from importlib import import_module
from types import SimpleNamespace

import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction
from django.db.models.deletion import ProtectedError
from django.utils import timezone

from members.models import (
    HonoraryAward,
    Member,
    Membership,
    MembershipPolicyVersion,
    MembershipStatusPeriod,
    MembershipType,
    MembershipTypeVersion,
)
from members.selectors import approved_type_version, honorary_policy, membership_snapshot

pytestmark = pytest.mark.django_db

JAN = date(2026, 1, 1)
JUL = date(2026, 7, 1)
DEC = date(2026, 12, 1)


def seed():
    from django.apps import apps

    migration = import_module("members.migrations.0002_seed_types")
    migration.seed_types(apps, SimpleNamespace(connection=connection))


@pytest.fixture
def kinds():
    seed()
    return {kind.key: kind for kind in MembershipType.objects.all()}


@pytest.fixture
def actor():
    return get_user_model().objects.create_user("member-test-actor@example.invalid")


def member(number, **kwargs):
    return Member.objects.create(member_number=number, given_names="Demo", family_name="Biene", **kwargs)


def test_seeds_are_draft_and_preserve_admin_configuration(kinds):
    assert set(kinds) == {"ORDINARY", "PASSIVE", "HONORARY", "HONORARY_NO_BEES"}
    assert kinds["HONORARY"].name == "Ehrenmitglied mit Bienen"
    without = kinds["HONORARY_NO_BEES"]
    assert without.statutory_class == "honorary" and without.colony_reporting_default is False
    assert without.versions.get().local_fee_exempt is True
    assert without.versions.get().approved_at is None
    kind = kinds["HONORARY"]
    version = kind.versions.get()
    assert version.local_fee_exempt is True
    assert version.voting_eligible is None and version.approved_at is None
    assert approved_type_version(kind, JAN) is None
    assert honorary_policy(JAN) == "unconfirmed"
    kind.name = "Ehrenmitglied (Teständerung)"
    kind.save(update_fields=["name"])
    version.local_fee_exempt = None
    version.save(update_fields=["local_fee_exempt"])
    seed()
    kind.refresh_from_db()
    version.refresh_from_db()
    assert kind.name == "Ehrenmitglied (Teständerung)"
    assert version.local_fee_exempt is None
    assert kind.versions.count() == 1


def test_independent_offline_members_shared_contacts_and_unique_account(actor):
    first = member("TEST-001", contact_email="household@example.invalid", postal_code="01234",
                   phone="012345", first_entry_year=1998, legacy_reference="1")
    second = member("TEST-002", contact_email=first.contact_email, legacy_reference="1")
    assert first.pk != second.pk and first.user_id is None and second.user_id is None
    first.refresh_from_db()
    assert first.postal_code == "01234" and first.phone == "012345"
    assert first.first_entry_date is None and first.first_entry_year == 1998
    assert membership_snapshot(first, JAN) == {"membership": None, "status": None, "honorary_award": None}
    first.user = actor
    first.save(update_fields=["user"])
    with pytest.raises(IntegrityError), transaction.atomic():
        member("TEST-003", user=actor)
    with pytest.raises(IntegrityError), transaction.atomic():
        member("TEST-001")
    with pytest.raises(ProtectedError), transaction.atomic():
        actor.delete()


@pytest.mark.parametrize("kwargs", [
    {"first_entry_date": date(2000, 5, 1)},
    {"first_entry_date": date(2000, 5, 1), "first_entry_year": 2001},
    {"first_entry_year": 0},
])
def test_invalid_entry_precision_rejected(kwargs):
    with pytest.raises(IntegrityError), transaction.atomic():
        member("INVALID", **kwargs)


def test_exact_entry_date_preserved():
    person = member("EXACT", first_entry_year=2000, first_entry_date=date(2000, 5, 1))
    person.refresh_from_db()
    assert person.first_entry_date == date(2000, 5, 1)


def test_separate_membership_status_and_honorary_history(kinds, actor):
    person = member("HISTORY")
    membership = Membership.objects.create(member=person, membership_type=kinds["ORDINARY"],
                                           valid_from=JAN, valid_until=JUL, recorded_by=actor)
    successor = Membership.objects.create(member=person, membership_type=kinds["PASSIVE"],
                                          valid_from=JUL, recorded_by=actor)
    status = MembershipStatusPeriod.objects.create(member=person, status="active", valid_from=JAN,
                                                    valid_until=DEC, recorded_by=actor)
    ended = MembershipStatusPeriod.objects.create(member=person, status="ended", valid_from=DEC,
                                                   recorded_by=actor)
    award = HonoraryAward.objects.create(member=person, valid_from=JUL, recorded_by=actor)
    assert membership_snapshot(person, JAN) == {"membership": membership, "status": status, "honorary_award": None}
    assert membership_snapshot(person, JUL) == {"membership": successor, "status": status, "honorary_award": award}
    assert membership_snapshot(person, DEC)["status"] == ended
    assert honorary_policy(JUL) == "unconfirmed"
    assert person.user_id is None
    for model, extra in (
        (Membership, {"membership_type": kinds["HONORARY"]}),
        (MembershipStatusPeriod, {"status": "active"}),
        (HonoraryAward, {}),
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            model.objects.create(member=person, valid_from=JUL, recorded_by=actor, **extra)
        with pytest.raises(IntegrityError), transaction.atomic():
            model.objects.create(member=person, valid_from=JAN, valid_until=JAN, recorded_by=actor, **extra)
    with pytest.raises(ProtectedError):
        person.delete()


def test_exclusive_honorary_type_and_versioned_approved_policy(kinds, actor):
    person = member("EXCLUSIVE")
    honorary = kinds["HONORARY"]
    period = Membership.objects.create(member=person, membership_type=honorary,
                                        valid_from=JAN, recorded_by=actor)
    assert membership_snapshot(person, JAN)["membership"] == period
    assert membership_snapshot(person, JAN)["honorary_award"] is None
    MembershipPolicyVersion.objects.create(mode="exclusive", valid_from=JAN)
    MembershipPolicyVersion.objects.create(mode="additive", valid_from=JAN)
    assert honorary_policy(JAN) == "unconfirmed"
    approval = {"approved_at": timezone.now(), "approved_by": actor, "resolution_reference": "SYNTHETIC"}
    with pytest.raises(IntegrityError), transaction.atomic():
        MembershipPolicyVersion.objects.create(mode="unconfirmed", valid_from=JAN, **approval)
    MembershipPolicyVersion.objects.create(mode="exclusive", valid_from=JAN, valid_until=JUL, **approval)
    MembershipPolicyVersion.objects.create(mode="additive", valid_from=JUL, **approval)
    assert honorary_policy(JAN) == "exclusive"
    assert honorary_policy(JUL) == "additive"
    with pytest.raises(IntegrityError), transaction.atomic():
        MembershipPolicyVersion.objects.create(mode="exclusive", valid_from=DEC, **approval)
    version = MembershipTypeVersion.objects.create(
        membership_type=honorary, valid_from=JAN, valid_until=JUL, local_fee_exempt=True,
        approved_at=timezone.now(), approved_by=actor,
    )
    assert approved_type_version(honorary, JAN) == version
    assert approved_type_version(honorary, JUL) is None
    with pytest.raises(IntegrityError), transaction.atomic():
        MembershipTypeVersion.objects.create(membership_type=honorary, valid_from=JAN,
                                             approved_at=timezone.now(), approved_by=actor)
    with pytest.raises(IntegrityError), transaction.atomic():
        MembershipTypeVersion.objects.create(membership_type=honorary, approved_by=actor)
