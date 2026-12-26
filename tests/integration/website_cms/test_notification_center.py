"""PostgreSQL integration tests for the in-app notification center (#125)."""
import re
from datetime import date, timedelta
from http import HTTPStatus
from uuid import uuid4

import pytest
from django.db import IntegrityError, connection, transaction
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import DirectPermissionGrant, User
from accounts.permissions import PermissionCode
from equipment.models import EquipmentAsset, EquipmentType, Loan, Reservation
from events.models import Event
from fees.models import AnnualAssessment, FeeSchedule
from members.models import (
    ColonyReportingYear,
    Member,
    Membership,
    MembershipStatusPeriod,
    MembershipType,
    MembershipTypeVersion,
)
from notifications import inbox
from notifications.models import InAppNotification, InAppNotificationAudit
from notifications.views import CENTER_PAGE_SIZE

from .helpers import account
from .test_own_profile import create_profile

# MFA redirects and CSRF enforcement are tested here with the real hasher.
pytestmark = pytest.mark.django_db

CENTER_URL = reverse("accounts:notification_center")
PREFERENCES_URL = reverse("accounts:notifications")
TOTAL_ROWS = 30
SECOND_PAGE_ROWS = 5
UNREAD_AFTER_ONE = 29
RETAINED_EXTRA = 5
SERVICE_ROWS = 3
CENTER_QUERY_BUDGET = 100
QUERY_ROWS_SMALL = 5
QUERY_ROWS_TOTAL = 30
UNREAD_AFTER_AUDIENCE_REVOKE = 3
UNREAD_AFTER_UNPUBLISH = 2
POST_VISIBLE_REMINDERS = 2


def member_profile(name, *codes):
    return create_profile(
        name, PermissionCode.PROFILE_READ_OWN, PermissionCode.PROFILE_EDIT_OWN, *codes,
    )


def csrf_token(response):
    match = re.search(rb'name="csrfmiddlewaretoken" value="([^"]+)"', response.content)
    assert match is not None
    return match.group(1).decode()


def html_urls(response):
    return set(re.findall(r'href="([^"]+)"', response.content.decode()))


def make_event(title="Sichtbarer Termin", **changes):
    start = timezone.now() + timedelta(days=5)
    values = {
        "title": title, "starts_at": start, "ends_at": start + timedelta(hours=1),
        "audience": "public", "published": True, "capacity": 5,
        **changes,
    }
    return Event.objects.create(**values)


def center_rows():
    alice, _alice_member, alice_client = member_profile("inbox-center-alice")
    bob, _bob_member, bob_client = member_profile("inbox-center-bob")
    alice_rows = [
        inbox.record(alice, "circular_notice", event_key=f"alice-{index:02d}")
        for index in range(TOTAL_ROWS)
    ]
    bob_row = inbox.record(bob, "profile_request_approved", event_key="bob-1")
    return alice, alice_client, alice_rows, bob, bob_client, bob_row


def test_inbox_service_dedup_recipients_and_validation(local_cms):
    user, member, _client = member_profile("inbox-service")
    other_user, other_member, _ = create_profile("inbox-service-other")
    first = inbox.record(user, "circular_notice", event_key="event-1")
    assert first.kind == "circular_notice"
    assert (first.target_kind, first.target_id) == ("notification_center", "")
    assert first.read_at is None
    assert InAppNotificationAudit.objects.filter(
        notification_id=first.pk, action=InAppNotificationAudit.Action.CREATE,
    ).count() == 1
    repeated = inbox.record(user, "circular_notice", event_key="event-1")
    assert repeated.pk == first.pk
    assert InAppNotification.objects.filter(user=user).count() == 1
    assert InAppNotificationAudit.objects.filter(
        notification_id=first.pk, action=InAppNotificationAudit.Action.CREATE,
    ).count() == 1
    second = inbox.record(user, "circular_notice", event_key="event-2")
    assert second.pk != first.pk
    assert InAppNotification.objects.filter(user=other_user).count() == 0
    other = inbox.record(other_user, "circular_notice", event_key="event-1")
    assert other.pk != first.pk
    assert InAppNotificationAudit.objects.filter(
        user=other_user, notification_id=other.pk, action=InAppNotificationAudit.Action.CREATE,
    ).exists()
    # Typed catalog and target validation fail closed.
    for kwargs in (
        {"kind": "unknown-kind", "event_key": "bad-1"},
        {"kind": "circular_notice", "target_id": "fremd", "event_key": "bad-2"},
        {"kind": "fee_assessment_issued", "target_id": "20", "event_key": "bad-3"},
        {"kind": "event_reminder", "target_id": "keine-uuid", "event_key": "bad-4"},
        {"kind": "circular_notice", "event_key": ""},
    ):
        with pytest.raises(ValueError):
            inbox.record(other_user, event_key=kwargs.pop("event_key"), **kwargs)
    # Only active, usable online accounts are notified.
    inactive = User.objects.create_user("inbox-inactive@example.invalid", password="Synthetic pass 125!")
    inactive.is_active = False
    inactive.save(update_fields=["is_active"])
    inactive.refresh_from_db()
    assert not InAppNotification.objects.filter(user=inactive).exists()
    unusable = User.objects.create_user("inbox-unusable@example.invalid", password="Synthetic pass 125!")
    unusable.set_unusable_password()
    unusable.save(update_fields=["password"])
    unusable.refresh_from_db()
    assert inbox.record(inactive, "circular_notice", event_key="inactive") is None
    assert inbox.record(unusable, "circular_notice", event_key="unusable") is None
    offline = Member.objects.create(member_number="IV-inbox-offline", given_names="Demo", family_name="Offline")
    assert inbox.notify_member(offline, "circular_notice", event_key="offline") is None
    _ended_user, ended_member, _ = create_profile("inbox-ended")
    MembershipStatusPeriod.objects.filter(member=ended_member, status="active").update(status="ended")
    assert inbox.notify_member(ended_member, "circular_notice", event_key="ended") is None
    assert inbox.record(user, "circular_notice", event_key="still-active") is not None
    assert InAppNotification.objects.filter(user=user).count() == SERVICE_ROWS
    field_names = {field.name for field in InAppNotification._meta.get_fields()}
    assert field_names == {
        "id", "user", "kind", "dedup_key", "target_kind", "target_id",
        "created_at", "read_at", "hidden_at",
    }
    audit_field_names = {field.name for field in InAppNotificationAudit._meta.get_fields()}
    assert audit_field_names == {"id", "user", "notification_id", "action", "created_at"}
    del member, other_member


def test_inbox_service_retention_prune_and_constraints(local_cms):
    user, _member, _client = member_profile("inbox-retention")
    row = inbox.record(user, "circular_notice", event_key="retention-first")
    create_audit = InAppNotificationAudit.objects.get(
        notification_id=row.pk, action=InAppNotificationAudit.Action.CREATE,
    )
    with pytest.raises(ValueError, match="unveränderlich"):
        create_audit.save()
    with pytest.raises(ValueError, match="unveränderlich"):
        create_audit.delete()
    with pytest.raises(ValueError, match="unveränderlich"):
        InAppNotificationAudit.objects.filter(pk=create_audit.pk).update(
            action=InAppNotificationAudit.Action.READ,
        )
    with pytest.raises(ValueError, match="unveränderlich"):
        InAppNotificationAudit.objects.filter(pk=create_audit.pk).delete()
    with pytest.raises(ValueError, match="unveränderlich"):
        InAppNotificationAudit.objects.bulk_update([create_audit], ["action"])
    with pytest.raises(ValueError, match="unveränderlich"):
        InAppNotificationAudit.objects.bulk_create(
            [create_audit], update_conflicts=True, update_fields=["action"],
        )
    with pytest.raises(ValueError, match="unveränderlich"):
        InAppNotificationAudit.objects.bulk_create([create_audit], None, False, True)
    retained_users = []
    for marker in ("retain-a", "retain-b"):
        retained = User.objects.create_user(f"inbox-{marker}@example.invalid", password="Synthetic pass 125!")
        retained_users.append(retained)
        InAppNotification.objects.bulk_create([
            InAppNotification(
                user=retained, kind="circular_notice", dedup_key=f"{marker}-{index:03d}",
                target_kind="notification_center", target_id="",
            ) for index in range(inbox.MAX_PER_USER + RETAINED_EXTRA)
        ])
    inbox.prune_users([item.pk for item in retained_users])
    for retained in retained_users:
        assert InAppNotification.objects.filter(
            user=retained, hidden_at__isnull=True,
        ).count() == inbox.MAX_PER_USER
        assert InAppNotification.objects.filter(
            user=retained, hidden_at__isnull=False,
        ).count() == RETAINED_EXTRA
        assert InAppNotificationAudit.objects.filter(
            user=retained, action=InAppNotificationAudit.Action.PRUNE,
        ).count() == RETAINED_EXTRA
    for retained in retained_users:
        InAppNotification.objects.filter(user=retained).delete()
    inbox.prune_user(user.pk)
    assert InAppNotification.objects.filter(user=user).count() == 1
    # DB constraints protect dedup, catalog and target pairing.
    invalid_rows = (
        {"kind": "circular_notice", "dedup_key": row.dedup_key,
         "target_kind": "notification_center", "target_id": ""},
        {"kind": "unknown-kind", "dedup_key": "bad-kind",
         "target_kind": "notification_center", "target_id": ""},
        {"kind": "circular_notice", "dedup_key": "bad-pair",
         "target_kind": "notification_center", "target_id": "fremd"},
        {"kind": "event_reminder", "dedup_key": "missing-id",
         "target_kind": "event", "target_id": ""},
        {"kind": "circular_notice", "dedup_key": "",
         "target_kind": "notification_center", "target_id": ""},
    )
    for invalid in invalid_rows:
        with pytest.raises(IntegrityError), transaction.atomic():
            InAppNotification.objects.create(user=user, **invalid)


def test_inbox_retention_tombstone_replay_window_and_cap(local_cms):
    user, _member, _client = member_profile("inbox-retention-replay")
    # A pruned display row stays as a compact tombstone: replaying its event
    # neither recreates visibility/unread state nor a second create audit.
    old = inbox.record(user, "profile_request_rejected", event_key="retention-replay")
    old_created = old.created_at
    InAppNotification.objects.filter(pk=old.pk).update(
        created_at=old_created - timedelta(days=30),
    )
    InAppNotification.objects.bulk_create([
        InAppNotification(
            user=user, kind="circular_notice", dedup_key=f"replay-new-{index:03d}",
            target_kind="notification_center", target_id="",
        ) for index in range(inbox.MAX_PER_USER)
    ])
    inbox.prune_user(user.pk)
    old.refresh_from_db()
    assert old.hidden_at is not None
    assert InAppNotification.objects.filter(user=user, hidden_at__isnull=True).count() == inbox.MAX_PER_USER
    assert InAppNotificationAudit.objects.filter(
        notification_id=old.pk, action=InAppNotificationAudit.Action.CREATE,
    ).count() == 1
    assert InAppNotificationAudit.objects.filter(
        notification_id=old.pk, action=InAppNotificationAudit.Action.PRUNE,
    ).count() == 1
    replay = inbox.record(user, "profile_request_rejected", event_key="retention-replay")
    assert replay.pk == old.pk and replay.hidden_at is not None
    assert InAppNotification.objects.filter(user=user, hidden_at__isnull=True).count() == inbox.MAX_PER_USER
    assert InAppNotification.objects.filter(
        user=user, hidden_at__isnull=True, read_at__isnull=True,
    ).count() == inbox.MAX_PER_USER
    assert InAppNotification.objects.get(pk=old.pk).read_at is None
    assert InAppNotificationAudit.objects.filter(
        notification_id=old.pk, action=InAppNotificationAudit.Action.CREATE,
    ).count() == 1
    # Tombstones are themselves bounded to the newest 200 per account.
    cap_user = User.objects.create_user("inbox-tombstone-cap@example.invalid", password="Synthetic pass 125!")
    old_time = timezone.now() - timedelta(days=40)
    InAppNotification.objects.bulk_create([
        InAppNotification(
            user=cap_user, kind="circular_notice", dedup_key=f"tombstone-{index:03d}",
            target_kind="notification_center", target_id="", hidden_at=old_time + timedelta(seconds=index),
        ) for index in range(inbox.MAX_TOMBSTONES_PER_USER + RETAINED_EXTRA)
    ])
    inbox._prune_tombstones([cap_user.pk])
    assert InAppNotification.objects.filter(
        user=cap_user, hidden_at__isnull=False,
    ).count() == inbox.MAX_TOMBSTONES_PER_USER
    InAppNotification.objects.filter(user=cap_user).delete()


def test_center_page_own_rows_pagination_filter_and_get_is_readonly(local_cms):
    alice, alice_client, alice_rows, _bob, bob_client, bob_row = center_rows()
    assert Client().get(CENTER_URL).status_code == HTTPStatus.FOUND
    assert Client().post(CENTER_URL, {"action": "mark_all_read"}).status_code == HTTPStatus.FOUND
    _mfa_user, mfa_client = account("inbox-center-mfa", PermissionCode.MEMBERS_MANAGE, verified=False)
    challenge = mfa_client.get(CENTER_URL)
    assert challenge.status_code == HTTPStatus.FOUND and "mfa" in challenge.url

    page = alice_client.get(CENTER_URL)
    assert page.status_code == HTTPStatus.OK
    assert "no-store" in page["Cache-Control"]
    assert page.context["unread_count"] == TOTAL_ROWS
    assert len(page.context["items"]) == CENTER_PAGE_SIZE
    assert page.context["page_obj"].paginator.count == TOTAL_ROWS
    html = page.content.decode()
    assert "Benachrichtigungen" in html and "Als gelesen" in html and "Alle als gelesen" in html
    assert str(bob_row.pk) not in html
    assert "Änderungswunsch genehmigt" not in html
    ids = re.findall(r'\bid="([^"]+)"', html)
    assert len(ids) == len(set(ids))
    second_page = alice_client.get(CENTER_URL, {"page": 2})
    assert second_page.status_code == HTTPStatus.OK
    assert len(second_page.context["items"]) == SECOND_PAGE_ROWS
    unread_filter = alice_client.get(CENTER_URL, {"status": "unread"})
    assert unread_filter.context["page_obj"].paginator.count == TOTAL_ROWS
    assert "status=unread" in alice_client.get(CENTER_URL, {"status": "unread", "page": 2}).content.decode()
    # GET never mutates read state.
    row_ids = [row.pk for row in alice_rows]
    assert not InAppNotification.objects.filter(pk__in=row_ids, read_at__isnull=False).exists()
    bob_page = bob_client.get(CENTER_URL)
    assert bob_page.context["unread_count"] == 1
    assert "Änderungswunsch genehmigt" in bob_page.content.decode()
    assert str(alice_rows[0].pk) not in bob_page.content.decode()
    assert "Neues Rundschreiben des Vereins" not in bob_page.content.decode()
    prefs = alice_client.get(PREFERENCES_URL)
    assert prefs.status_code == HTTPStatus.OK and CENTER_URL.encode() in prefs.content
    del alice


def test_center_mark_read_csrf_idempotent_and_mark_all(local_cms):
    alice, alice_client, alice_rows, bob, _bob_client, bob_row = center_rows()
    first_row = alice_rows[0]
    foreign = alice_client.post(CENTER_URL, {
        "action": "mark_read", "notification_id": str(bob_row.pk), "page": "1",
    })
    assert foreign.status_code == HTTPStatus.NOT_FOUND
    bob_row.refresh_from_db()
    assert bob_row.read_at is None
    strict = Client(enforce_csrf_checks=True)
    strict.force_login(alice)
    no_csrf = strict.post(CENTER_URL, {"action": "mark_read", "notification_id": str(first_row.pk)})
    assert no_csrf.status_code == HTTPStatus.FORBIDDEN
    assert InAppNotification.objects.get(pk=first_row.pk).read_at is None
    token = csrf_token(alice_client.get(CENTER_URL))
    marked = alice_client.post(CENTER_URL, {
        "action": "mark_read", "notification_id": str(first_row.pk),
        "page": "1", "csrfmiddlewaretoken": token,
    })
    assert marked.status_code == HTTPStatus.FOUND
    first_read = InAppNotification.objects.get(pk=first_row.pk).read_at
    assert first_read is not None
    assert InAppNotificationAudit.objects.filter(
        notification_id=first_row.pk, action=InAppNotificationAudit.Action.READ,
    ).count() == 1
    again = alice_client.post(CENTER_URL, {
        "action": "mark_read", "notification_id": str(first_row.pk),
        "csrfmiddlewaretoken": token,
    })
    assert again.status_code == HTTPStatus.FOUND
    assert InAppNotification.objects.get(pk=first_row.pk).read_at == first_read
    assert InAppNotificationAudit.objects.filter(
        notification_id=first_row.pk, action=InAppNotificationAudit.Action.READ,
    ).count() == 1
    assert alice_client.get(CENTER_URL).context["unread_count"] == UNREAD_AFTER_ONE
    missing = alice_client.post(CENTER_URL, {
        "action": "mark_read", "notification_id": str(uuid4()),
        "csrfmiddlewaretoken": token,
    })
    assert missing.status_code == HTTPStatus.NOT_FOUND
    invalid = alice_client.post(CENTER_URL, {
        "action": "delete_all", "csrfmiddlewaretoken": token,
    })
    assert invalid.status_code == HTTPStatus.BAD_REQUEST
    # "Alle gelesen" is idempotent and never touches another account.
    all_read = alice_client.post(CENTER_URL, {
        "action": "mark_all_read", "csrfmiddlewaretoken": token,
    })
    assert all_read.status_code == HTTPStatus.FOUND
    assert InAppNotification.objects.filter(user=alice, read_at__isnull=True).count() == 0
    assert InAppNotificationAudit.objects.filter(
        user=alice, action=InAppNotificationAudit.Action.READ_ALL,
    ).count() == TOTAL_ROWS - 1
    bob_row.refresh_from_db()
    assert bob_row.read_at is None
    all_again = alice_client.post(CENTER_URL, {
        "action": "mark_all_read", "csrfmiddlewaretoken": token,
    })
    assert all_again.status_code == HTTPStatus.FOUND
    assert InAppNotificationAudit.objects.filter(
        user=alice, action=InAppNotificationAudit.Action.READ_ALL,
    ).count() == TOTAL_ROWS - 1
    assert alice_client.get(CENTER_URL).context["unread_count"] == 0
    del bob, bob_row


def test_center_unread_filter_survives_post_redirect_and_empty_state(local_cms):
    alice, alice_client, alice_rows, bob, _bob_client, bob_row = center_rows()
    unread_page = alice_client.get(CENTER_URL, {"status": "unread", "page": 2})
    assert unread_page.status_code == HTTPStatus.OK
    assert 'name="status" value="unread"' in unread_page.content.decode()
    token = csrf_token(unread_page)
    filtered = alice_client.post(CENTER_URL, {
        "action": "mark_read", "notification_id": str(alice_rows[0].pk),
        "status": "unread", "page": "2", "csrfmiddlewaretoken": token,
    })
    assert filtered.status_code == HTTPStatus.FOUND
    assert filtered.url.endswith("?status=unread&page=2")
    all_read = alice_client.post(CENTER_URL, {
        "action": "mark_all_read", "status": "unread",
        "csrfmiddlewaretoken": token,
    })
    assert all_read.status_code == HTTPStatus.FOUND
    assert all_read.url.endswith("?status=unread")
    assert InAppNotificationAudit.objects.filter(
        user=alice, action=InAppNotificationAudit.Action.READ_ALL,
    ).count() == TOTAL_ROWS - 1
    empty = alice_client.get(CENTER_URL, {"status": "unread"})
    assert empty.context["items"] == []
    html = empty.content.decode()
    assert "Keine ungelesenen Benachrichtigungen." in html
    assert reverse("accounts:notification_center") in html
    full = alice_client.get(CENTER_URL)
    assert full.context["page_obj"].paginator.count == TOTAL_ROWS
    bob_row.refresh_from_db()
    assert bob_row.read_at is None
    del bob, bob_row


def test_center_targets_are_freshly_authorized_typed_and_without_pii(local_cms):
    user, member, client = member_profile("inbox-targets-owner")
    other_user, other_member, other_client = member_profile("inbox-targets-foreign")
    manager, manager_client = account(
        "inbox-targets-manager", PermissionCode.MEMBERS_READ,
        PermissionCode.MEMBERS_MANAGE, PermissionCode.EVENTS_MANAGE,
    )
    event = make_event(title="Geheimer Terminname")
    inbox.record(user, "event_registration_confirmed", target_id=str(event.pk), event_key="target-event")
    # Foreign equipment reservation target must not render a CTA.
    type_ = EquipmentType.objects.create(name="Zielgerätetyp")
    asset = EquipmentAsset.objects.create(
        equipment_type=type_, inventory_number="TARGET-1",
    )
    start = timezone.now() + timedelta(days=2)
    foreign_reservation = Reservation.objects.create(
        asset=asset, member=other_member, starts_at=start, ends_at=start + timedelta(hours=1),
        source="member", requested_by=other_user, status="requested",
    )
    own_reservation = Reservation.objects.create(
        asset=asset, member=member, starts_at=start + timedelta(days=3),
        ends_at=start + timedelta(days=3, hours=1),
        source="member", requested_by=user, status="requested",
    )
    inbox.record(
        user, "equipment_reservation_confirmed", target_id=str(own_reservation.pk),
        event_key="target-own-reservation",
    )
    inbox.record(
        user, "equipment_reservation_confirmed", target_id=str(foreign_reservation.pk),
        event_key="target-foreign-reservation",
    )
    # Fee assessment and colony year targets require an existing authorized row.
    schedule = FeeSchedule.objects.create(year=2093, version=1, created_by=manager)
    campaign = ColonyReportingYear.objects.create(
        year=2093, reference_date=date(2093, 1, 1), opens_on=date(2092, 12, 1),
        closes_on=date(2093, 2, 1), recorded_by=manager,
    )
    version = MembershipTypeVersion.objects.create(
        membership_type=MembershipType.objects.get(key="ORDINARY"), valid_from=date(2093, 1, 1),
        approved_at=timezone.now(), approved_by=manager,
    )
    assessment = AnnualAssessment.objects.create(
        member=member, campaign=campaign, schedule=schedule, type_version=version,
        lines=[], amount_cents=0, due_on=date(2093, 2, 1), actor=manager,
    )
    inbox.record(
        user, "fee_assessment_issued", target_id=str(campaign.pk), event_key="target-fee",
    )
    inbox.record(
        user, "profile_request_rejected", event_key="target-profile-request",
    )
    inbox.record(
        user, "circular_notice", event_key="target-circular",
    )
    page = client.get(CENTER_URL)
    assert page.status_code == HTTPStatus.OK
    urls = html_urls(page)
    assert reverse("events:detail", kwargs={"event_id": event.pk}) in urls
    assert reverse("equipment:reservation_detail", kwargs={"reservation_id": own_reservation.pk}) in urls
    assert reverse("equipment:reservation_detail", kwargs={"reservation_id": foreign_reservation.pk}) not in urls
    assert reverse("accounts:fees_own_detail", args=[campaign.pk]) in urls
    assert reverse("accounts:profile") + "#profile-requests" in urls
    assert CENTER_URL in urls
    html = page.content.decode()
    for secret in (
        "Geheimer Terminname", "Demo inbox-targets-foreign",
        "inbox-targets-foreign@example.invalid", "TARGET-1",
    ):
        assert secret not in html
    assert "persönliches Dokument" not in html
    # Fresh target authorization: revoked profile read hides fee/profile CTAs.
    DirectPermissionGrant.objects.filter(
        user=user, permission=PermissionCode.PROFILE_READ_OWN,
    ).update(revoked_at=timezone.now())
    urls = html_urls(client.get(CENTER_URL))
    assert reverse("accounts:profile") + "#profile-requests" not in urls
    assert reverse("accounts:fees_own_detail", args=[campaign.pk]) not in urls
    assert reverse("events:detail", kwargs={"event_id": event.pk}) in urls
    # Unpublished event and deleted assessment disappear; direct click rechecks.
    Event.objects.filter(pk=event.pk).update(published=False)
    assessment.delete()
    urls = html_urls(client.get(CENTER_URL))
    assert reverse("events:detail", kwargs={"event_id": event.pk}) not in urls
    assert reverse("accounts:fees_own_detail", args=[campaign.pk]) not in urls
    forbidden = {HTTPStatus.FORBIDDEN, HTTPStatus.NOT_FOUND}
    assert client.get(reverse("events:detail", kwargs={"event_id": event.pk})).status_code in forbidden
    assert client.get(reverse("accounts:fees_own_detail", args=[campaign.pk])).status_code in forbidden
    # Foreign owner cannot see the first user's notifications or CTAs.
    foreign_page = other_client.get(CENTER_URL)
    assert foreign_page.context["items"] == []
    assert "Geheimer Terminname" not in foreign_page.content.decode()
    del manager_client, version, schedule, manager


def test_center_equipment_loan_and_colony_year_ctas_are_isolated(local_cms):
    loan_user, loan_member, loan_client = member_profile("inbox-target-loan")
    _other_user, other_member, _ = member_profile("inbox-target-loan-other")
    type_ = EquipmentType.objects.create(name="Zielausleihe")
    own_asset = EquipmentAsset.objects.create(
        equipment_type=type_, inventory_number="LOAN-TARGET-OWN",
    )
    other_asset = EquipmentAsset.objects.create(
        equipment_type=type_, inventory_number="LOAN-TARGET-OTHER",
    )
    now = timezone.now()
    own_loan = Loan.objects.create(
        asset=own_asset, member=loan_member, issued_at=now,
        due_at=now + timedelta(days=3), issued_by=loan_user,
    )
    foreign_loan = Loan.objects.create(
        asset=other_asset, member=other_member, issued_at=now,
        due_at=now + timedelta(days=3), issued_by=loan_user,
    )
    inbox.record(
        loan_user, "equipment_loan_issued", target_id=str(own_loan.pk),
        event_key="target-own-loan",
    )
    inbox.record(
        loan_user, "equipment_loan_issued", target_id=str(foreign_loan.pk),
        event_key="target-foreign-loan",
    )
    expected_loan = reverse("equipment:member_loan_detail", kwargs={"loan_id": own_loan.pk})
    foreign_loan_url = reverse("equipment:member_loan_detail", kwargs={"loan_id": foreign_loan.pk})
    urls = html_urls(loan_client.get(CENTER_URL))
    assert expected_loan in urls
    assert foreign_loan_url not in urls
    Loan.objects.filter(pk=own_loan.pk).delete()
    assert expected_loan not in html_urls(loan_client.get(CENTER_URL))

    year_user, _year_member, year_client = member_profile("inbox-target-colony")
    manager, _ = account("inbox-target-colony-manager", PermissionCode.MEMBERS_READ)
    year = ColonyReportingYear.objects.create(
        year=2094, reference_date=date(2094, 1, 1), opens_on=date(2093, 12, 1),
        closes_on=date(2094, 2, 1), recorded_by=manager,
    )
    inbox.record(
        year_user, "fee_change_approved", target_id=str(year.pk),
        event_key="target-colony-year",
    )
    expected_year = reverse("accounts:colonies") + f"?jahr={year.pk}"
    assert expected_year in html_urls(year_client.get(CENTER_URL))
    DirectPermissionGrant.objects.filter(
        user=year_user, permission=PermissionCode.PROFILE_READ_OWN,
    ).update(revoked_at=timezone.now())
    assert expected_year not in html_urls(year_client.get(CENTER_URL))
    del manager


def test_center_query_growth_is_bounded_and_target_resolution_is_constant(local_cms):
    user, _member, client = member_profile("inbox-query")
    event = make_event(title="Abfragetermin")
    for index in range(QUERY_ROWS_SMALL):
        inbox.record(
            user, "event_registration_confirmed", target_id=str(event.pk),
            event_key=f"query-event-{index}",
        )

    def measured():
        with CaptureQueriesContext(connection) as captured:
            response = client.get(CENTER_URL)
            assert response.status_code == HTTPStatus.OK
        return len(captured), response

    small, page = measured()
    assert len(page.context["items"]) == QUERY_ROWS_SMALL
    for index in range(QUERY_ROWS_SMALL, QUERY_ROWS_TOTAL):
        inbox.record(
            user, "event_registration_confirmed", target_id=str(event.pk),
            event_key=f"query-event-{index}",
        )
    large, page = measured()
    assert len(page.context["items"]) == CENTER_PAGE_SIZE
    assert large == small, (small, large)
    assert large <= CENTER_QUERY_BUDGET, large
    urls = html_urls(page)
    assert reverse("events:detail", kwargs={"event_id": event.pk}) in urls


def test_center_hides_lost_audience_reminders_and_keeps_mandatory_decisions(local_cms):
    user, client = account(
        "inbox-audience-owner", PermissionCode.PROFILE_READ_OWN, PermissionCode.PROFILE_EDIT_OWN,
    )
    today = timezone.localdate()
    member = Member.objects.create(
        member_number="IV-inbox-audience-owner", given_names="Demo",
        family_name="inbox-audience-owner", user=user, contact_email=user.email,
    )
    Membership.objects.create(
        member=member, membership_type=MembershipType.objects.get(key="ORDINARY"),
        valid_from=today, recorded_by=user,
    )
    MembershipStatusPeriod.objects.create(
        member=member, status="active", valid_from=today, recorded_by=user,
    )
    board_event = make_event(title="Vorstandstermin", audience="board")
    public_event = make_event(title="Öffentlicher Termin")
    cancelled_event = make_event(title="Abgesagter Termin")
    grant = DirectPermissionGrant.objects.create(
        user=user, permission=PermissionCode.EVENTS_READ_BOARD,
        scope_resource="events", scope_id=str(board_event.pk),
    )
    reminders = {
        event.pk: inbox.record(
            user, "event_reminder", target_id=str(event.pk),
            event_key=f"audience-reminder-{event.pk}",
        )
        for event in (board_event, public_event, cancelled_event)
    }
    mandatory = inbox.record(
        user, "profile_request_rejected", event_key="audience-mandatory",
    )

    def visible():
        response = client.get(CENTER_URL)
        assert response.status_code == HTTPStatus.OK
        return {item.pk for item in response.context["items"]}, response.context["unread_count"]

    all_ids = {row.pk for row in reminders.values()} | {mandatory.pk}
    ids, unread = visible()
    assert ids == all_ids
    assert unread == len(all_ids)
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    ids, unread = visible()
    assert reminders[board_event.pk].pk not in ids
    assert reminders[public_event.pk].pk in ids and mandatory.pk in ids
    assert unread == UNREAD_AFTER_AUDIENCE_REVOKE
    Event.objects.filter(pk=public_event.pk).update(published=False)
    ids, unread = visible()
    assert reminders[public_event.pk].pk not in ids
    assert reminders[cancelled_event.pk].pk in ids and mandatory.pk in ids
    assert unread == UNREAD_AFTER_UNPUBLISH
    Event.objects.filter(pk=cancelled_event.pk).update(cancelled=True)
    ids, unread = visible()
    assert ids == {mandatory.pk} and unread == 1
    # Mandatory decisions stay visible even when their optional target CTA loses access.
    DirectPermissionGrant.objects.filter(
        user=user, permission=PermissionCode.PROFILE_READ_OWN,
    ).update(revoked_at=timezone.now())
    page = client.get(CENTER_URL)
    assert {item.pk for item in page.context["items"]} == {mandatory.pk}
    assert page.context["unread_count"] == 1
    assert "Änderungswunsch abgelehnt" in page.content.decode()
    # Hiding is display-only: rows and their append-only audit evidence remain.
    for row in reminders.values():
        assert InAppNotification.objects.filter(pk=row.pk, hidden_at__isnull=True).exists()
        assert InAppNotificationAudit.objects.filter(
            notification_id=row.pk, action=InAppNotificationAudit.Action.CREATE,
        ).exists()


def test_center_mark_all_read_marks_public_and_internal_reminders(local_cms):
    user, _member, client = member_profile("inbox-post-visibility")
    DirectPermissionGrant.objects.create(
        user=user, permission=PermissionCode.EVENTS_READ_MEMBER,
    )
    public_event = make_event(title="Öffentlicher Hinweis")
    internal_event = make_event(title="Interner Hinweis", audience="member")
    public_reminder = inbox.record(
        user, "event_reminder", target_id=str(public_event.pk),
        event_key="post-visible-public",
    )
    internal_reminder = inbox.record(
        user, "event_reminder", target_id=str(internal_event.pk),
        event_key="post-visible-internal",
    )
    page = client.get(CENTER_URL)
    assert page.context["unread_count"] == POST_VISIBLE_REMINDERS
    assert {item.pk for item in page.context["items"]} == {
        public_reminder.pk, internal_reminder.pk,
    }
    token = csrf_token(page)
    response = client.post(CENTER_URL, {
        "action": "mark_all_read", "csrfmiddlewaretoken": token,
    })
    assert response.status_code == HTTPStatus.FOUND
    public_reminder.refresh_from_db()
    internal_reminder.refresh_from_db()
    assert public_reminder.read_at is not None
    assert internal_reminder.read_at is not None
    assert InAppNotificationAudit.objects.filter(
        user=user, action=InAppNotificationAudit.Action.READ_ALL,
    ).count() == POST_VISIBLE_REMINDERS
    assert client.get(CENTER_URL).context["unread_count"] == 0


def test_center_mark_actions_do_not_touch_revoked_hidden_reminders(local_cms):
    user, _member, client = member_profile("inbox-post-revoked")
    grant = DirectPermissionGrant.objects.create(
        user=user, permission=PermissionCode.EVENTS_READ_MEMBER,
    )
    public_event = make_event(title="Öffentlicher Hinweis")
    internal_event = make_event(title="Interner Hinweis", audience="member")
    public_reminder = inbox.record(
        user, "event_reminder", target_id=str(public_event.pk),
        event_key="post-revoked-public",
    )
    internal_reminder = inbox.record(
        user, "event_reminder", target_id=str(internal_event.pk),
        event_key="post-revoked-internal",
    )
    page = client.get(CENTER_URL)
    assert page.context["unread_count"] == POST_VISIBLE_REMINDERS
    token = csrf_token(page)
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    page = client.get(CENTER_URL)
    assert page.context["unread_count"] == 1
    assert {item.pk for item in page.context["items"]} == {public_reminder.pk}
    rejected = client.post(CENTER_URL, {
        "action": "mark_read", "notification_id": str(internal_reminder.pk),
        "csrfmiddlewaretoken": token,
    })
    assert rejected.status_code == HTTPStatus.NOT_FOUND
    internal_reminder.refresh_from_db()
    assert internal_reminder.read_at is None
    assert not InAppNotificationAudit.objects.filter(
        notification_id=internal_reminder.pk,
        action=InAppNotificationAudit.Action.READ,
    ).exists()
    response = client.post(CENTER_URL, {
        "action": "mark_all_read", "csrfmiddlewaretoken": token,
    })
    assert response.status_code == HTTPStatus.FOUND
    public_reminder.refresh_from_db()
    internal_reminder.refresh_from_db()
    assert public_reminder.read_at is not None
    assert internal_reminder.read_at is None
    assert InAppNotificationAudit.objects.filter(
        notification_id=public_reminder.pk,
        action=InAppNotificationAudit.Action.READ_ALL,
    ).count() == 1
    assert not InAppNotificationAudit.objects.filter(
        notification_id=internal_reminder.pk,
        action=InAppNotificationAudit.Action.READ_ALL,
    ).exists()
    assert client.get(CENTER_URL).context["unread_count"] == 0
    grant.revoked_at = None
    grant.save(update_fields=["revoked_at"])
    restored = client.get(CENTER_URL)
    assert internal_reminder.pk in {item.pk for item in restored.context["items"]}
    assert restored.context["unread_count"] == 1
