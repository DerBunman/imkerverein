"""Integration tests for equipment inventory and reservations (#78)."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from http import HTTPStatus
from threading import Barrier
from uuid import uuid4

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import close_old_connections, connection
from django.test import Client, RequestFactory
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import DirectPermissionGrant, Invitation, User
from accounts.permissions import PermissionCode
from equipment import selectors, services
from equipment.audit_history import paginated_audit
from equipment.models import EquipmentAudit, EquipmentNotice, Reservation
from members.models import (
    Member,
    Membership,
    MembershipStatusPeriod,
    MembershipType,
    MembershipTypeVersion,
)
from notifications import outbox
from notifications.models import OutboxMessage

from .helpers import account

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]
MAX_CATALOG_QUERIES = 90

INVENTORY = PermissionCode.EQUIPMENT_INVENTORY_MANAGE
RESERVATION = PermissionCode.EQUIPMENT_RESERVATION_MANAGE
MEMBERS_READ = PermissionCode.MEMBERS_READ
MEMBERS_MANAGE = PermissionCode.MEMBERS_MANAGE


def request_for(user, client):
    request = RequestFactory().post("/")
    request.user = user
    request.session = client.session
    return request


def verify_email(user):
    now = timezone.now()
    Invitation.objects.create(
        email=user.email, token_digest=uuid4().hex + uuid4().hex,
        created_at=now - timedelta(minutes=1), expires_at=now + timedelta(days=1),
        accepted_at=now, accepted_user=user,
    )


def make_member(name, **options):
    allowed = {"codes", "scope", "online", "active", "kind_key", "rights_suspended"}
    if not set(options) <= allowed:
        raise TypeError("Unbekannte Mitgliedsoption.")
    codes = options.get("codes", ())
    scope = options.get("scope")
    online = options.get("online", True)
    active = options.get("active", True)
    kind_key = options.get("kind_key", "ORDINARY")
    rights_suspended = options.get("rights_suspended", False)
    user = User.objects.create_user(f"{name}@example.invalid", password="Synthetic equipment passphrase 39!")
    member = Member.objects.create(
        member_number=f"IV-{name}", given_names="Demo", family_name=name,
        user=user if online else None, contact_email=user.email if online else "",
        rights_suspended=rights_suspended,
    )
    day = timezone.localdate()
    kind = MembershipType.objects.get(key=kind_key)
    Membership.objects.create(member=member, membership_type=kind, valid_from=day, recorded_by=user)
    MembershipStatusPeriod.objects.create(
        member=member, status="active" if active else "ended", valid_from=day, recorded_by=user,
    )
    for code in codes:
        DirectPermissionGrant.objects.create(
            user=user, permission=code,
            **({"scope_resource": scope[0], "scope_id": scope[1]} if scope else {}),
        )
    client = Client()
    client.force_login(user)
    return user, member, client


def make_loans(eligible, *, actor, kind_key="ORDINARY"):
    """Create one approved membership-type version with the loan flag."""
    kind = MembershipType.objects.get(key=kind_key)
    return MembershipTypeVersion.objects.create(
        membership_type=kind, equipment_loans_eligible=eligible,
        valid_from=timezone.localdate(), approved_at=timezone.now(), approved_by=actor,
    )


def make_type(manager, client, name="Schleuder", max_loan_days=None):
    return services.create_type(
        request_for(manager, client), name=name, description="", max_loan_days=max_loan_days,
    )


def make_asset(manager, client, type_, number="INV-1"):
    return services.create_asset(
        request_for(manager, client), equipment_type_id=type_.pk, inventory_number=number,
        description="", condition="gut", accessories="", storage_location="", max_loan_days=None,
    )


def make_reservation(user, client, asset, *, days=1, start_in_days=10):
    start = timezone.now() + timedelta(days=start_in_days)
    return services.request_reservation(
        request_for(user, client), asset_id=asset.pk, starts_at=start, ends_at=start + timedelta(days=days),
    )


# --- Inventory CRUD and scope -------------------------------------------------


def test_inventory_scope_global_type_asset_foreign_and_mfa(local_cms):
    manager, manager_client = account("equip-inv-global", INVENTORY, MEMBERS_READ)
    request = request_for(manager, manager_client)
    type_ = make_type(manager, manager_client)
    asset = make_asset(manager, manager_client, type_)

    scoped, scoped_client = account("equip-inv-type", INVENTORY, scope=("equipment", str(type_.pk)))
    scoped_request = request_for(scoped, scoped_client)
    scoped_asset = services.create_asset(
        scoped_request, equipment_type_id=type_.pk, inventory_number="INV-S", description="",
        condition="", accessories="", storage_location="", max_loan_days=None,
    )
    other_type = make_type(manager, manager_client, "Anderer Typ")
    with pytest.raises(PermissionDenied):
        services.create_asset(scoped_request, equipment_type_id=other_type.pk, inventory_number="INV-X",
                              description="", condition="", accessories="", storage_location="",
                              max_loan_days=None)
    other_asset = make_asset(manager, manager_client, other_type, number="INV-O")
    with pytest.raises(PermissionDenied):
        services.update_asset(scoped_request, other_asset.pk, inventory_number="INV-O", description="",
                              condition="", accessories="", storage_location="", max_loan_days=None,
                              expected=other_asset.revision)
    assert services.update_asset(
        scoped_request, scoped_asset.pk, inventory_number="INV-S2", description="", condition="",
        accessories="", storage_location="", max_loan_days=None, expected=scoped_asset.revision,
    ).revision == 1

    asset_scoped, asset_client = account("equip-inv-asset", INVENTORY, scope=("equipment", str(scoped_asset.pk)))
    with pytest.raises(PermissionDenied):
        services.update_asset(request_for(asset_scoped, asset_client), asset.pk, inventory_number="INV-1",
                              description="", condition="", accessories="", storage_location="",
                              max_loan_days=None, expected=asset.revision)

    foreign, foreign_client = account("equip-inv-foreign", MEMBERS_READ)
    with pytest.raises(PermissionDenied):
        services.create_type(request_for(foreign, foreign_client), name="Fremd", description="",
                             max_loan_days=None)
    with pytest.raises(PermissionDenied):
        services.create_type(scoped_request, name="Fremdtyp", description="", max_loan_days=None)

    manager.mfa_device.delete()
    with pytest.raises(PermissionDenied):
        services.update_type(request, type_.pk, name="Neu", description="", max_loan_days=None,
                             expected=type_.revision)


def test_inventory_revision_conflict_and_retirement_final(local_cms):
    manager, client = account("equip-rev", INVENTORY, MEMBERS_READ)
    request = request_for(manager, client)
    type_ = make_type(manager, client)
    asset = make_asset(manager, client, type_)
    with pytest.raises(ValidationError):
        services.update_asset(request, asset.pk, inventory_number="INV-2", description="", condition="",
                              accessories="", storage_location="", max_loan_days=None,
                              expected=asset.revision + 99)
    services.set_asset_status(request, asset.pk, status="maintenance", reason="Defekt", condition="kaputt",
                              expected=asset.revision)
    asset.refresh_from_db()
    assert asset.status == "maintenance" and asset.status_reason == "Defekt" and asset.condition == "kaputt"
    services.set_asset_status(request, asset.pk, status="available", reason="", condition="repariert",
                              expected=asset.revision)
    asset.refresh_from_db()
    assert asset.status == "available"
    services.set_asset_status(request, asset.pk, status="retired", reason="Ausgemustert", condition="defekt",
                              expected=asset.revision)
    asset.refresh_from_db()
    with pytest.raises(ValidationError):
        services.set_asset_status(request, asset.pk, status="available", reason="", condition="",
                                  expected=asset.revision)


# --- Eligibility --------------------------------------------------------------


def test_eligibility_true_false_null_inactive_offline(local_cms):
    from equipment.eligibility import member_loans_eligible

    actor, _ = account("elig-actor")
    make_loans(True, actor=actor, kind_key="ORDINARY")
    make_loans(False, actor=actor, kind_key="PASSIVE")

    eligible, eligible_member, _ = make_member("elig-yes", kind_key="ORDINARY")
    ineligible, ineligible_member, _ = make_member("elig-no", kind_key="PASSIVE")
    unresolved, unresolved_member, _ = make_member("elig-null", kind_key="HONORARY")
    inactive, inactive_member, _ = make_member("elig-inactive", active=False, kind_key="ORDINARY")
    _, suspended_member, _ = make_member(
        "elig-suspended", kind_key="ORDINARY", rights_suspended=True,
    )
    offline = make_member("elig-offline", online=False, kind_key="ORDINARY")[1]

    day = timezone.localdate()
    assert member_loans_eligible(eligible_member, day) is True
    assert member_loans_eligible(ineligible_member, day) is False
    assert member_loans_eligible(unresolved_member, day) is False
    assert member_loans_eligible(inactive_member, day) is False
    assert member_loans_eligible(suspended_member, day) is False
    from equipment.eligibility import eligibility_reason

    assert "ruhen" in eligibility_reason(suspended_member, day)

    manager, client = account("equip-elig-manager", INVENTORY, RESERVATION, MEMBERS_READ, MEMBERS_MANAGE)
    request = request_for(manager, client)
    type_ = make_type(manager, client)
    asset = make_asset(manager, client, type_)
    start = timezone.now() + timedelta(days=10)
    with pytest.raises(ValidationError):
        services.create_offline_reservation(request, asset_id=asset.pk, member_id=ineligible_member.pk,
                                            starts_at=start, ends_at=start + timedelta(days=1))
    reservation = services.create_offline_reservation(
        request, asset_id=asset.pk, member_id=offline.pk, starts_at=start, ends_at=start + timedelta(days=1),
    )
    assert reservation.source == "steward"


# --- Request / decide / reject / cancel ---------------------------------------


def test_request_confirm_reject_and_member_scope(local_cms):
    manager, manager_client = account("equip-flow-manager", INVENTORY, RESERVATION, MEMBERS_READ, MEMBERS_MANAGE)
    make_loans(True, actor=manager)
    request = request_for(manager, manager_client)
    type_ = make_type(manager, manager_client, max_loan_days=30)
    asset = make_asset(manager, manager_client, type_)
    user, member, member_client = make_member("equip-flow-member")

    reservation = make_reservation(user, member_client, asset)
    assert reservation.status == "requested" and reservation.source == "member"

    services.confirm_reservation(request, reservation.pk, expected=0)
    reservation.refresh_from_db()
    assert reservation.status == "confirmed" and reservation.decided_by == manager

    overlapping = make_reservation(user, member_client, asset, start_in_days=10)
    with pytest.raises(ValidationError):
        services.confirm_reservation(request, overlapping.pk, expected=0)
    services.reject_reservation(request, overlapping.pk, reason="Doppelter Zeitraum", expected=0)
    overlapping.refresh_from_db()
    assert overlapping.status == "rejected" and overlapping.decision_reason == "Doppelter Zeitraum"

    no_member_scope, no_client = account("equip-flow-nomember", RESERVATION, INVENTORY)
    with pytest.raises(PermissionDenied):
        services.confirm_reservation(request_for(no_member_scope, no_client), reservation.pk, expected=1)


def test_member_cancel_own_confirmed_before_start_and_steward_task(local_cms):
    manager, manager_client = account("equip-cancel-manager", RESERVATION, INVENTORY, MEMBERS_READ, MEMBERS_MANAGE)
    make_loans(True, actor=manager)
    request = request_for(manager, manager_client)
    type_ = make_type(manager, manager_client)
    asset = make_asset(manager, manager_client, type_)
    user, member, member_client = make_member("equip-cancel-member")
    reservation = make_reservation(user, member_client, asset)
    services.confirm_reservation(request, reservation.pk, expected=0)

    services.cancel_own_reservation(request_for(user, member_client), reservation.pk, expected=1)
    reservation.refresh_from_db()
    assert reservation.status == "cancelled" and reservation.cancelled_by == user
    assert EquipmentNotice.objects.filter(reservation=reservation, recipient_kind="steward",
                                          kind="cancellation", state="pending").exists()

    other = make_reservation(user, member_client, asset, start_in_days=30)
    services.confirm_reservation(request, other.pk, expected=0)
    Reservation.objects.filter(pk=other.pk).update(starts_at=timezone.now() - timedelta(hours=1))
    with pytest.raises(ValidationError):
        services.cancel_own_reservation(request_for(user, member_client), other.pk, expected=1)


def test_foreign_member_cannot_touch_other_reservation(local_cms):
    manager, manager_client = account("equip-foreign-manager", RESERVATION, INVENTORY, MEMBERS_READ, MEMBERS_MANAGE)
    make_loans(True, actor=manager)
    request = request_for(manager, manager_client)
    type_ = make_type(manager, manager_client)
    asset = make_asset(manager, manager_client, type_)
    owner, _, owner_client = make_member("equip-foreign-owner")
    other, _, other_client = make_member("equip-foreign-other")
    reservation = make_reservation(owner, owner_client, asset)
    services.confirm_reservation(request, reservation.pk, expected=0)
    with pytest.raises(PermissionDenied):
        services.cancel_own_reservation(request_for(other, other_client), reservation.pk, expected=1)


# --- Extensions ---------------------------------------------------------------


def test_extension_request_decision_duration_and_overlap(local_cms):
    manager, manager_client = account("equip-ext-manager", RESERVATION, INVENTORY, MEMBERS_READ, MEMBERS_MANAGE)
    make_loans(True, actor=manager)
    request = request_for(manager, manager_client)
    type_ = make_type(manager, manager_client, max_loan_days=30)
    asset = make_asset(manager, manager_client, type_)
    user, member, member_client = make_member("equip-ext-member")
    reservation = make_reservation(user, member_client, asset, days=10)
    services.confirm_reservation(request, reservation.pk, expected=0)

    proposed = reservation.ends_at + timedelta(days=5)
    extension = services.request_extension(request_for(user, member_client), reservation.pk, proposed_end=proposed, expected=1)
    assert extension.status == "requested"
    with pytest.raises(ValidationError):
        services.request_extension(request_for(user, member_client), reservation.pk, proposed_end=proposed, expected=2)

    services.decide_extension(request, extension.pk, reservation_id=reservation.pk, approve=True, reason="", expected=2)
    reservation.refresh_from_db()
    extension.refresh_from_db()
    assert extension.status == "approved" and reservation.ends_at == proposed

    second = make_reservation(user, member_client, asset, days=1, start_in_days=60)
    services.confirm_reservation(request, second.pk, expected=0)
    with pytest.raises(ValidationError):
        services.request_extension(request_for(user, member_client), second.pk, expected=1,
                                   proposed_end=second.starts_at + timedelta(days=40))

    first = make_reservation(user, member_client, asset, days=3, start_in_days=90)
    services.confirm_reservation(request, first.pk, expected=0)
    blocker_user, blocker_member, blocker_client = make_member("equip-ext-blocker")
    blocker = make_reservation(blocker_user, blocker_client, asset, days=3, start_in_days=95)
    services.confirm_reservation(request, blocker.pk, expected=0)
    ext3 = services.request_extension(request_for(user, member_client), first.pk, expected=1,
                                      proposed_end=blocker.starts_at + timedelta(days=1))
    with pytest.raises(ValidationError):
        services.decide_extension(request, ext3.pk, reservation_id=first.pk, approve=True, reason="", expected=2)


def test_extension_rejection_requires_reason_and_supersede_on_cancel(local_cms):
    manager, manager_client = account("equip-ext-reject", RESERVATION, INVENTORY, MEMBERS_READ, MEMBERS_MANAGE)
    make_loans(True, actor=manager)
    request = request_for(manager, manager_client)
    type_ = make_type(manager, manager_client)
    asset = make_asset(manager, manager_client, type_)
    user, member, member_client = make_member("equip-ext-rej-member")
    reservation = make_reservation(user, member_client, asset, days=10)
    services.confirm_reservation(request, reservation.pk, expected=0)
    extension = services.request_extension(request_for(user, member_client), reservation.pk, expected=1,
                                           proposed_end=reservation.ends_at + timedelta(days=2))
    with pytest.raises(ValidationError):
        services.decide_extension(request, extension.pk, reservation_id=reservation.pk, approve=False, reason="", expected=2)
    services.decide_extension(request, extension.pk, reservation_id=reservation.pk, approve=False, reason="Nicht nötig", expected=2)
    extension.refresh_from_db()
    assert extension.status == "rejected" and extension.decision_reason == "Nicht nötig"

    reservation2 = make_reservation(user, member_client, asset, days=10, start_in_days=60)
    services.confirm_reservation(request, reservation2.pk, expected=0)
    ext = services.request_extension(request_for(user, member_client), reservation2.pk, expected=1,
                                     proposed_end=reservation2.ends_at + timedelta(days=1))
    services.cancel_reservation(request, reservation2.pk, reason="Wird nicht benötigt", expected=2)
    ext.refresh_from_db()
    assert ext.status == "superseded"


# --- Retirement / maintenance -------------------------------------------------


def test_retirement_blocks_new_requests_but_existing_visible(local_cms):
    manager, manager_client = account("equip-retire", RESERVATION, INVENTORY, MEMBERS_READ, MEMBERS_MANAGE)
    make_loans(True, actor=manager)
    request = request_for(manager, manager_client)
    type_ = make_type(manager, manager_client)
    asset = make_asset(manager, manager_client, type_)
    user, member, member_client = make_member("equip-retire-member")
    reservation = make_reservation(user, member_client, asset)
    services.confirm_reservation(request, reservation.pk, expected=0)
    services.set_asset_status(request, asset.pk, status="retired", reason="Ausgemustert", condition="defekt",
                              expected=asset.revision)

    with pytest.raises(ValidationError):
        make_reservation(user, member_client, asset, start_in_days=30)
    assert selectors.own_reservation(request_for(user, member_client), reservation.pk).status == "confirmed"
    assert selectors.admin_reservation(request, reservation.pk).pk == reservation.pk


# --- Concurrency --------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_concurrent_confirmation_only_one_wins(local_cms):
    MembershipType.objects.get_or_create(key="ORDINARY", defaults={"name": "Synthetischer Testtyp"})
    manager, manager_client = account("equip-race-manager", RESERVATION, INVENTORY, MEMBERS_READ, MEMBERS_MANAGE)
    make_loans(True, actor=manager)
    type_ = make_type(manager, manager_client)
    asset = make_asset(manager, manager_client, type_)
    one, _, one_client = make_member("equip-race-one")
    two, _, two_client = make_member("equip-race-two")
    start = timezone.now() + timedelta(days=10)
    r1 = services.request_reservation(request_for(one, one_client), asset_id=asset.pk,
                                      starts_at=start, ends_at=start + timedelta(days=1))
    r2 = services.request_reservation(request_for(two, two_client), asset_id=asset.pk,
                                      starts_at=start, ends_at=start + timedelta(days=1))
    barrier = Barrier(2)

    def confirm(reservation_id):
        close_old_connections()
        try:
            barrier.wait(timeout=10)
            services.confirm_reservation(request_for(manager, manager_client), reservation_id, expected=0)
            return "won"
        except ValidationError:
            return "lost"
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = sorted(pool.map(confirm, [r1.pk, r2.pk]))
    assert results == ["lost", "won"]
    assert Reservation.objects.filter(asset=asset, status="confirmed").count() == 1


# --- Audit --------------------------------------------------------------------


def test_audit_deltas_and_pagination(local_cms):
    manager, manager_client = account("equip-audit", INVENTORY, RESERVATION, MEMBERS_READ, MEMBERS_MANAGE)
    request = request_for(manager, manager_client)
    type_ = make_type(manager, manager_client)
    services.update_type(request, type_.pk, name="Umbenannt", description="", max_loan_days=7,
                         expected=type_.revision)
    audits = EquipmentAudit.objects.filter(equipment_type=type_)
    assert audits.filter(action="type_created").exists()
    updated = audits.get(action="type_updated")
    assert updated.details["changes"]["name"] == {"before": "Schleuder", "after": "Umbenannt"}
    assert updated.details["changes"]["max_loan_days"] == {"before": None, "after": 7}
    page, entries = paginated_audit(request, selectors.audit_queryset(request, type_=type_))
    assert len(entries) == len(list(audits)) and entries[0]["changes"][0]["label"] == "Name"


# --- Notifications and manual tasks -------------------------------------------


def test_decision_mail_enqueued_for_verified_member(local_cms):
    manager, manager_client = account("equip-mail-manager", RESERVATION, INVENTORY, MEMBERS_READ, MEMBERS_MANAGE)
    make_loans(True, actor=manager)
    request = request_for(manager, manager_client)
    type_ = make_type(manager, manager_client)
    asset = make_asset(manager, manager_client, type_)
    user, member, member_client = make_member("equip-mail-member")
    verify_email(user)
    reservation = make_reservation(user, member_client, asset)
    services.confirm_reservation(request, reservation.pk, expected=0)
    notice = EquipmentNotice.objects.get(reservation=reservation, recipient_kind="member")
    assert notice.mail_event is not None
    job = OutboxMessage.objects.get(pk=notice.mail_event)
    payload = outbox.decode(job)
    assert payload["kind"] == "reservation_confirmed"
    assert outbox.delivery_allowed(job, payload)


def test_manual_task_without_safe_channel_and_queue_full(local_cms):
    manager, manager_client = account("equip-manual-fallback", RESERVATION, INVENTORY, MEMBERS_READ, MEMBERS_MANAGE)
    make_loans(True, actor=manager)
    request = request_for(manager, manager_client)
    type_ = make_type(manager, manager_client)
    asset = make_asset(manager, manager_client, type_)

    user, member, member_client = make_member("equip-manual-nomail")
    reservation = make_reservation(user, member_client, asset)
    services.confirm_reservation(request, reservation.pk, expected=0)
    notice = EquipmentNotice.objects.get(reservation=reservation, recipient_kind="member")
    assert notice.mail_event is None and notice.state == "pending"

    other_user, other_member, other_client = make_member("equip-manual-queue")
    verify_email(other_user)
    other = make_reservation(other_user, other_client, asset, start_in_days=20)
    import notifications.outbox as outbox_mod

    original = outbox_mod.MAX_QUEUE
    outbox_mod.MAX_QUEUE = 0
    try:
        services.confirm_reservation(request, other.pk, expected=0)
    finally:
        outbox_mod.MAX_QUEUE = original
    other.refresh_from_db()
    assert other.status == "confirmed"
    notice = EquipmentNotice.objects.get(reservation=other, recipient_kind="member")
    assert notice.mail_event is None


def test_manual_notice_record_and_csrf(local_cms):
    manager, manager_client = account("equip-manual", RESERVATION, INVENTORY, MEMBERS_READ, MEMBERS_MANAGE)
    make_loans(True, actor=manager)
    request = request_for(manager, manager_client)
    type_ = make_type(manager, manager_client)
    asset = make_asset(manager, manager_client, type_)
    user, member, member_client = make_member("equip-manual-member")
    reservation = make_reservation(user, member_client, asset)
    services.confirm_reservation(request, reservation.pk, expected=0)
    notice = EquipmentNotice.objects.get(reservation=reservation, recipient_kind="member")
    services.record_manual_notice(request, notice.pk, note="Angerufen am Telefon", decision=notice.decision_id, expected=1)
    notice.refresh_from_db()
    assert notice.state == "done" and notice.note == "Angerufen am Telefon"
    assert EquipmentAudit.objects.filter(reservation=reservation, action="notice_completed").exists()

    path = reverse("equipment_admin:notice_list")
    strict = Client(enforce_csrf_checks=True)
    strict.force_login(manager)
    second = make_reservation(user, member_client, asset, start_in_days=30)
    services.confirm_reservation(request, second.pk, expected=0)
    other = EquipmentNotice.objects.get(reservation=second)
    assert strict.post(path, {"notice": other.pk, "decision": other.decision_id, "expected": 1,
                              "note": "X"}).status_code == HTTPStatus.FORBIDDEN


# --- Task counts / navigation -------------------------------------------------


def test_task_counts_scoped_and_navigation(local_cms):
    manager, manager_client = account("equip-task-manager", RESERVATION, INVENTORY, MEMBERS_READ, MEMBERS_MANAGE)
    make_loans(True, actor=manager)
    request = request_for(manager, manager_client)
    type_ = make_type(manager, manager_client)
    asset = make_asset(manager, manager_client, type_)
    _, member, member_client = make_member("equip-task-member")
    make_reservation(member.user, member_client, asset)
    assert selectors.pending_counts(request)["requests"] == 1
    manager_home = manager_client.get(reverse("accounts:home"))
    assert manager_home.status_code == HTTPStatus.OK
    assert "Geräteverwaltung".encode() in manager_home.content

    _, _, member_client = make_member("equip-task-plain")
    member_home = member_client.get(reverse("accounts:home"))
    assert member_home.status_code == HTTPStatus.OK
    assert "Geräteverwaltung".encode() not in member_home.content


# --- Query growth -------------------------------------------------------------


def test_catalog_and_admin_query_growth(local_cms):
    manager, manager_client = account("equip-growth-manager", RESERVATION, INVENTORY, MEMBERS_READ, MEMBERS_MANAGE)
    make_loans(True, actor=manager)
    type_ = make_type(manager, manager_client)
    _, member, member_client = make_member("equip-growth-member")
    make_asset(manager, manager_client, type_, number="INV-A")
    with CaptureQueriesContext(connection) as small:
        assert member_client.get(reverse("equipment:catalog")).status_code == HTTPStatus.OK
    for number in range(25):
        make_asset(manager, manager_client, type_, number=f"INV-{number}")
    with CaptureQueriesContext(connection) as large:
        assert member_client.get(reverse("equipment:catalog")).status_code == HTTPStatus.OK
    assert len(large) <= len(small)
    assert len(large) <= MAX_CATALOG_QUERIES


# --- View-level CSRF / POST / missing rights ----------------------------------


def test_admin_and_member_views_render(local_cms):
    manager, manager_client = account("equip-render-admin", INVENTORY, RESERVATION, MEMBERS_READ, MEMBERS_MANAGE)
    make_loans(True, actor=manager)
    type_ = make_type(manager, manager_client)
    asset = make_asset(manager, manager_client, type_)
    _, member, member_client = make_member("equip-render-member")
    reservation = make_reservation(member.user, member_client, asset)
    services.confirm_reservation(request_for(manager, manager_client), reservation.pk, expected=0)
    for path in (
        reverse("equipment_admin:index"),
        reverse("equipment_admin:type_list"),
        reverse("equipment_admin:type_detail", args=[type_.pk]),
        reverse("equipment_admin:asset_list"),
        reverse("equipment_admin:asset_detail", args=[asset.pk]),
        reverse("equipment_admin:reservation_list"),
        reverse("equipment_admin:reservation_detail", args=[reservation.pk]),
        reverse("equipment_admin:notice_list"),
        reverse("equipment_admin:reservation_create"),
    ):
        assert manager_client.get(path).status_code == HTTPStatus.OK, path
    for path in (
        reverse("equipment:catalog"),
        reverse("equipment:my_reservations"),
        reverse("equipment:reservation_detail", args=[reservation.pk]),
        reverse("equipment:asset_detail", args=[asset.pk]),
    ):
        assert member_client.get(path).status_code == HTTPStatus.OK, path


def test_view_requires_csrf_post_and_member(local_cms):
    manager, manager_client = account("equip-view-manager", RESERVATION, INVENTORY, MEMBERS_READ, MEMBERS_MANAGE)
    make_loans(True, actor=manager)
    type_ = make_type(manager, manager_client)
    asset = make_asset(manager, manager_client, type_)
    user, member, member_client = make_member("equip-view-member")
    detail = reverse("equipment:asset_detail", args=[asset.pk])
    day = timezone.localdate() + timedelta(days=10)
    data = {"asset": str(asset.pk), "start_date": str(day), "start_time": "10:00",
            "end_date": str(day), "end_time": "12:00"}
    assert member_client.get(detail).status_code == HTTPStatus.OK
    strict = Client(enforce_csrf_checks=True)
    strict.force_login(user)
    assert strict.post(detail, data).status_code == HTTPStatus.FORBIDDEN
    assert member_client.post(detail, data).status_code == HTTPStatus.FOUND
    assert Client().get(detail).status_code == HTTPStatus.FORBIDDEN
