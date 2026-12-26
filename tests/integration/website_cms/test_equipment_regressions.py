"""PostgreSQL regressions for delegated equipment workflows (#78)."""
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from http import HTTPStatus
from threading import Event
from uuid import uuid4

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, OperationalError, connection, connections, transaction
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext
from django.urls import resolve, reverse
from django.utils import timezone

from accounts.models import DirectPermissionGrant
from equipment import access, selectors, services
from equipment.audit_history import paginated_audit
from equipment.models import EquipmentAsset, EquipmentAudit, EquipmentNotice, Reservation
from members.models import Member, Membership, MembershipStatusPeriod, MembershipType
from notifications import outbox
from notifications.models import OutboxMessage
from website import cms_views, portal, richtext

from .helpers import account
from .test_equipment import (
    INVENTORY,
    MEMBERS_READ,
    RESERVATION,
    make_asset,
    make_loans,
    make_member,
    make_reservation,
    make_type,
    request_for,
    verify_email,
)

pytestmark = pytest.mark.django_db

REVISION_AFTER_APPROVAL = 3
INTERVAL_PREVIEW = 3
NOTICE_SCALE = 9
MAX_EQUIPMENT_QUERIES = 100


@pytest.fixture
def scenario(local_cms):
    MembershipType.objects.get_or_create(key="ORDINARY", defaults={"name": "Synthetischer Testtyp"})
    actor, client = account("review-steward", INVENTORY, RESERVATION, MEMBERS_READ)
    version = make_loans(True, actor=actor)
    type_ = make_type(actor, client)
    asset = make_asset(actor, client, type_)
    user, member, owner = make_member("review-borrower")
    return request_for(actor, client), client, asset, member, owner, version


def detail(row):
    return reverse("equipment_admin:reservation_detail", args=[row.pk])


def get_request(user, client, path="/"):
    request = RequestFactory().get(path)
    request.user = user
    request.session = client.session
    return request


def portal_request(user, client):
    path = reverse("accounts:home")
    request = get_request(user, client, path)
    request.resolver_match = resolve(path)
    return request


def navigation_labels(context):
    return [
        item["label"]
        for group in context["portal_groups"]
        for item in group["items"]
    ]


def bound_portal_manager(name, asset, target_member):
    manager, client = account(
        name, INVENTORY, RESERVATION, scope=("equipment", str(asset.pk)),
    )
    DirectPermissionGrant.objects.create(
        user=manager, permission=MEMBERS_READ, scope_resource="members",
        scope_id=str(target_member.pk),
    )
    today = timezone.localdate()
    member = Member.objects.create(
        member_number=f"IV-{name}", given_names="Portal", family_name=name, user=manager,
    )
    Membership.objects.create(
        member=member, membership_type=MembershipType.objects.get(key="ORDINARY"),
        valid_from=today, recorded_by=manager,
    )
    MembershipStatusPeriod.objects.create(
        member=member, status="active", valid_from=today, recorded_by=manager,
    )
    return manager, client, member


def confirmed(scenario, start=10):
    request, _, asset, member, owner, _ = scenario
    row = make_reservation(member.user, owner, asset, start_in_days=start)
    return services.confirm_reservation(request, row.pk, expected=0)


def extend(row):
    return {"action": "extend", "expected": row.revision, "end_time": "12:00",
            "end_date": str(timezone.localdate(row.ends_at) + timedelta(days=1))}


@pytest.mark.parametrize("by_type", [True, False])
def test_scoped_http_edit_confirm_revoke_and_foreign_member(scenario, by_type):
    request, _, asset, member, owner, _ = scenario
    scoped, client = account("scoped-review", INVENTORY, RESERVATION,
                             scope=("equipment", str(asset.equipment_type_id if by_type else asset.pk)))
    grant = DirectPermissionGrant.objects.create(
        user=scoped, permission=MEMBERS_READ, scope_resource="members", scope_id=str(member.pk),
    )
    mine = make_reservation(member.user, owner, asset)
    other, _, foreign = make_member("review-foreign")
    hidden = make_reservation(other, foreign, asset)
    type_ = make_type(request.user, scenario[1], "Außerhalb")
    outside = make_reservation(member.user, owner, make_asset(request.user, scenario[1], type_, "HIDDEN"))
    listing = client.get(reverse("equipment_admin:reservation_list"))
    assert [r.pk for r in listing.context["page"]] == [mine.pk]
    assert client.get(detail(mine)).status_code == HTTPStatus.OK
    for row in (outside, hidden):
        assert client.get(detail(row)).status_code == HTTPStatus.FORBIDDEN
        assert client.post(detail(row), {"action": "confirm", "expected": 0}).status_code == HTTPStatus.FORBIDDEN
    path = reverse("equipment_admin:asset_detail", args=[asset.pk])
    assert client.get(path).status_code == HTTPStatus.OK
    data = {"action": "save", "expected": 0, "inventory_number": "UPDATED",
            "equipment_type_id": str(asset.equipment_type_id)}
    assert client.post(path, {**data, "equipment_type_id": str(type_.pk)}).status_code == HTTPStatus.BAD_REQUEST
    assert client.post(path, data).status_code == HTTPStatus.FOUND
    asset.refresh_from_db()
    assert asset.inventory_number == "UPDATED"
    if not by_type:
        assert client.get(reverse("equipment_admin:asset_create")).status_code == HTTPStatus.FORBIDDEN
    assert client.post(detail(mine), {"action": "confirm", "expected": 0}).status_code == HTTPStatus.FOUND
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    assert client.post(detail(mine), {"action": "cancel", "expected": 1,
                                      "confirm": "yes", "reason": "Test"}).status_code == HTTPStatus.FORBIDDEN
    assert client.get(detail(mine)).status_code == HTTPStatus.FORBIDDEN
    scoped.mfa_device.delete()
    assert client.post(path, {**data, "expected": 1}).status_code == HTTPStatus.FORBIDDEN


def test_extension_binding_outcome_eligibility_and_stale_cancel(scenario):
    request, client, asset, member, owner, version = scenario
    one = confirmed(scenario)
    two = confirmed(scenario, 40)
    own = reverse("equipment:reservation_detail", args=[one.pk])
    assert b'name="expected"' in owner.get(own).content
    assert owner.post(own, extend(one)).status_code == HTTPStatus.FOUND
    ext = one.extensions.get()
    decision = {"action": "extension", "extension": str(ext.pk), "outcome": "approve", "expected": 2}
    assert client.post(detail(two), decision).status_code == HTTPStatus.FORBIDDEN
    for wrong in ({"outcome": "unexpected", "reason": "Test"}, {"extension": "invalid"}, {"expected": 1}):
        assert client.post(detail(one), {**decision, **wrong}).status_code == HTTPStatus.BAD_REQUEST
    for flag in (None, False):
        version.equipment_loans_eligible = flag
        version.save(update_fields=["equipment_loans_eligible"])
        assert client.post(detail(one), decision).status_code == HTTPStatus.BAD_REQUEST
        assert client.post(detail(two), extend(two)).status_code == HTTPStatus.BAD_REQUEST
        assert owner.post(reverse("equipment:reservation_detail", args=[two.pk]), extend(two)).status_code == HTTPStatus.BAD_REQUEST
    version.equipment_loans_eligible = True
    version.save(update_fields=["equipment_loans_eligible"])
    MembershipStatusPeriod.objects.filter(member=member).update(status="ended")
    assert client.post(detail(one), decision).status_code == HTTPStatus.BAD_REQUEST
    assert owner.post(own, extend(one)).status_code == HTTPStatus.FORBIDDEN
    MembershipStatusPeriod.objects.filter(member=member).update(status="active")
    services.set_asset_status(request, asset.pk, status="maintenance", reason="Defekt", condition="Test", expected=0)
    assert client.post(detail(one), decision).status_code == HTTPStatus.BAD_REQUEST
    services.set_asset_status(request, asset.pk, status="available", reason="", condition="OK", expected=1)
    assert not two.extensions.exists() and not one.audit.filter(action="extension_rejected").exists()
    assert client.post(detail(one), decision).status_code == HTTPStatus.FOUND
    assert client.post(detail(one), decision).status_code == HTTPStatus.BAD_REQUEST
    assert owner.post(own, {"action": "cancel", "confirm": "yes", "expected": 1}).status_code == HTTPStatus.BAD_REQUEST
    assert client.post(detail(one), {"action": "cancel", "confirm": "yes", "reason": "Test",
                                     "expected": 2}).status_code == HTTPStatus.BAD_REQUEST
    one.refresh_from_db()
    assert (one.status == "confirmed" and one.ends_at == ext.proposed_end
            and one.revision == REVISION_AFTER_APPROVAL)
    assert not one.audit.filter(action="reservation_cancelled").exists()
    entry = next(item for item in paginated_audit(
        request, selectors.audit_queryset(request, reservation=one),
    )[1] if item["title"] == "Verlängerung genehmigt")
    assert entry["changes"][0]["before"] != entry["changes"][0]["after"]


def test_confirmation_fresh_limits_status_time_and_eligibility(scenario):
    request, client, asset, member, owner, version = scenario
    row = make_reservation(member.user, owner, asset, days=4)
    path = detail(row)
    data = {"action": "confirm", "expected": 0}
    for flag in (None, False, True):
        version.equipment_loans_eligible = flag
        version.save(update_fields=["equipment_loans_eligible"])
        if flag is not True:
            assert client.post(path, data).status_code == HTTPStatus.BAD_REQUEST
    services.set_asset_status(request, asset.pk, status="maintenance", condition="Test", reason="Repair", expected=0)
    assert b">Best\xc3\xa4tigen<" not in client.get(path).content
    assert client.post(path, data).status_code == HTTPStatus.BAD_REQUEST
    services.set_asset_status(request, asset.pk, status="available", condition="OK", reason="", expected=1)
    EquipmentAsset.objects.filter(pk=asset.pk).update(max_loan_days=2)
    assert "Höchstleihdauer" in client.post(path, data).content.decode()
    EquipmentAsset.objects.filter(pk=asset.pk).update(max_loan_days=None)
    now = timezone.now()
    for end in (now + timedelta(hours=2), now - timedelta(hours=1)):
        Reservation.objects.filter(pk=row.pk).update(starts_at=now - timedelta(days=1), ends_at=end)
        assert client.post(path, data).status_code == HTTPStatus.BAD_REQUEST
    row.refresh_from_db()
    assert row.status == "requested" and not row.notices.exists() and row.revision == 0
    assert client.post(path, {"action": "reject", "reason": "Abgelaufen", "confirm": "yes",
                              "expected": 0}).status_code == HTTPStatus.FOUND


def test_offline_http_extension_task_and_expiry(scenario):
    request, client, asset, _, _, _ = scenario
    unrelated = confirmed(scenario, 60)
    member = make_member("review-offline", online=False)[1]
    start = timezone.now() + timedelta(days=1)
    row = services.create_offline_reservation(
        request, member_id=member.pk, asset_id=asset.pk, starts_at=start, ends_at=start + timedelta(days=1),
    )
    services.confirm_reservation(request, row.pk, expected=0)
    Reservation.objects.filter(pk=row.pk).update(starts_at=timezone.now() - timedelta(hours=2))
    row.refresh_from_db()
    assert b'Verl\xc3\xa4ngerungsantrag' in client.get(detail(row)).content
    assert client.post(detail(row), extend(row)).status_code == HTTPStatus.FOUND
    link = reverse("equipment_admin:reservation_list") + "?erweiterungen=1"
    assert link.encode() in client.get(reverse("accounts:home")).content
    result = client.get(link)
    assert [item.pk for item in result.context["page"]] == [row.pk]
    assert detail(unrelated).encode() not in result.content
    ext = row.extensions.get()
    Reservation.objects.filter(pk=row.pk).update(ends_at=timezone.now() - timedelta(hours=1))
    data = {"action": "extension", "outcome": "approve", "extension": ext.pk, "expected": 2}
    assert client.post(detail(row), data).status_code == HTTPStatus.BAD_REQUEST
    assert client.post(detail(row), {**data, "outcome": "reject", "reason": "Abgelaufen"}).status_code == HTTPStatus.FOUND
    assert link.encode() not in client.get(reverse("accounts:home")).content


def test_member_navigation_catalog_privacy_pagination_and_cms(scenario):
    request, client, asset, member, owner, _ = scenario
    row = confirmed(scenario)
    _, _, reader = make_member("review-reader")
    catalog = reverse("equipment:catalog")
    assert catalog.encode() in reader.get(reverse("accounts:home")).content
    EquipmentAsset.objects.filter(pk=asset.pk).update(storage_location="Privatort-XY",
                                                      condition="Interner Zustand")
    path = reverse("equipment:asset_detail", args=[asset.pk])
    for url in (path, catalog, reverse("equipment:inventory_changes")):
        response = reader.get(url)
        assert response.status_code == HTTPStatus.OK
        assert b"Privatort-XY" not in response.content and b"Lagerstandort" not in response.content
        assert "Interner Zustand".encode() not in response.content
        assert b"Stammdaten" not in response.content
    # B06 replaces the old anonymity rule with active-member transparency.
    for url in (path, catalog):
        assert member.display_name.encode() in reader.get(url).content
    assert member.display_name.encode() not in reader.get(
        reverse("equipment:inventory_changes"),
    ).content
    assert b'name="start_date"' in reader.get(path).content
    assert timezone.localtime(row.starts_at).strftime("%d.%m.%Y %H:%M").encode() in reader.get(path).content
    Reservation.objects.bulk_create([
        Reservation(asset=asset, member=member, requested_by=member.user, source="member", status="confirmed",
                    decided_at=timezone.now(), decided_by=request.user, starts_at=row.starts_at + timedelta(days=i),
                    ends_at=row.ends_at + timedelta(days=i)) for i in range(1, 23)
    ])
    with CaptureQueriesContext(connection) as queries:
        first = reader.get(catalog).context["assets"][0]
    assert len(first["blocked"]) == INTERVAL_PREVIEW and first["more"]
    assert any("LIMIT 4" in q["sql"] and "ARRAY" in q["sql"] for q in queries)
    assert len(reader.get(path + "?page=2").context["blocked"]) == INTERVAL_PREVIEW
    assert reader.get(detail(row)).status_code == HTTPStatus.FORBIDDEN
    target = "equipment:catalog"
    source = request_for(member.user, owner)
    assert richtext.target_url(target, request=source, source_audience="internal") == catalog
    assert richtext.target_url(target, request=source) is None
    assert richtext.target_url(target, request=request, source_audience="internal") is None
    assert richtext.target_url(target, source_audience="board") is None
    assert not richtext.valid_target("equipment:catalog?next=evil")
    choices = cms_views.list_editor_targets(source, {"audience": "internal"}, "Geräte")
    assert (target, "Geräteverleih und Reservierungen") in choices
    assert any(group["kind"] == "equipment" for group in cms_views.group_editor_targets(choices))
    assert not cms_views.list_editor_targets(source, {"audience": "public"}, "Geräteverleih")
    MembershipStatusPeriod.objects.filter(member=member).update(status="ended")
    assert richtext.target_url(target, request=source, source_audience="internal") is None
    assert owner.get(catalog).status_code == HTTPStatus.FORBIDDEN
    assert client.get(catalog).status_code == HTTPStatus.FORBIDDEN


def test_authorized_snapshots_and_offline_inventory_evidence(scenario):
    request, client, asset, member, owner, _ = scenario
    created = services.create_asset(
        request, equipment_type_id=asset.equipment_type_id, inventory_number="HIST",
        description="Original", condition="OK", accessories="Sieb", storage_location="Privatort", max_loan_days=5,
    )
    row = make_reservation(member.user, owner, created)
    old_name = member.display_name
    member.family_name = "NeuerName"
    member.save(update_fields=["family_name"])
    services.update_asset(request, created.pk, inventory_number="NEW", description="Original",
                          condition="OK", accessories="Sieb", storage_location="Geheimort", max_loan_days=5, expected=0)
    services.update_type(request, asset.equipment_type_id, name="Neuer Typ", description="", max_loan_days=5, expected=0)
    entries = paginated_audit(request, selectors.audit_queryset(request, asset=created))[1]
    assert entries[-1]["target"] == "Schleuder · HIST"
    assert {"Original", "Sieb", "Privatort"} <= {item["value"] for item in entries[-1]["notes"]}
    assert {"label": "Standort", "before": "Privatort", "after": "Geheimort"} in entries[0]["changes"]
    original = paginated_audit(request, selectors.audit_queryset(request, reservation=row))[1][0]
    assert old_name in original["target_number"] and old_name in original["actor"]
    assert "NeuerName" not in str(original) and original["target"] == "Schleuder · HIST"
    other, outsider = account("other-inventory", INVENTORY, scope=("equipment", str(asset.pk)))
    for filters in ({"reservation": row}, {"asset": created}):
        with pytest.raises(PermissionDenied):
            list(selectors.audit_queryset(request_for(other, outsider), **filters))
    path = reverse("equipment_admin:inventory_communications")
    event = EquipmentAudit.objects.get(asset=created, action="asset_created")
    data = {"change_id": str(event.pk), "note": "Synthetischer Aushang"}
    assert path.encode() in client.get(reverse("accounts:home")).content
    assert data["change_id"].encode() not in outsider.get(path).content
    assert outsider.post(path, data).status_code == HTTPStatus.FORBIDDEN
    assert owner.post(path, data).status_code == HTTPStatus.FORBIDDEN
    assert client.post(path, data).status_code == HTTPStatus.FOUND
    assert client.post(path, data).status_code == HTTPStatus.BAD_REQUEST
    assert data["change_id"].encode() not in client.get(path).content
    assert event.communication.actor == request.user
    feed = owner.get(reverse("equipment:inventory_changes")).content
    assert b"HIST" in feed and b"Privatort" not in feed and b"Geheimort" not in feed
    assert b"Aushang" not in feed and not OutboxMessage.objects.exists()


def notice_data(notice):
    return {"notice": str(notice.pk), "decision": str(notice.decision_id),
            "expected": notice.reservation.revision, "note": "Testanruf"}


def test_distinct_notice_obligations_stale_event_and_replay(scenario):
    _, client, _, _, owner, _ = scenario
    row = confirmed(scenario)
    before = notice_data(row.notices.get())
    for reason in ("Testgrund Eins", "Testgrund Zwei"):
        assert client.post(detail(row), extend(row)).status_code == HTTPStatus.FOUND
        row.refresh_from_db()
        ext = row.extensions.get(status="requested")
        assert client.post(detail(row), {
            "action": "extension", "outcome": "reject", "reason": reason, "extension": str(ext.pk),
            "expected": row.revision,
        }).status_code == HTTPStatus.FOUND
        row.refresh_from_db()
    notices = list(row.notices.filter(kind="extension_decision").order_by("decision_revision"))
    assert [n.decision_revision for n in notices] == [3, 5]
    path = reverse("equipment_admin:notice_list")
    response = client.get(path)
    assert detail(row).encode() in response.content
    assert b"Testgrund Eins" in response.content and b"Testgrund Zwei" in response.content
    data = notice_data(notices[0])
    assert client.post(path, before).status_code == HTTPStatus.BAD_REQUEST
    assert client.post(path, {**data, "decision": notices[1].decision_id}).status_code == HTTPStatus.FORBIDDEN
    assert client.post(path, data).status_code == HTTPStatus.FOUND
    assert client.post(path, data).status_code == HTTPStatus.BAD_REQUEST
    assert owner.post(reverse("equipment:reservation_detail", args=[row.pk]), {
        "action": "cancel", "confirm": "yes", "expected": row.revision,
    }).status_code == HTTPStatus.FOUND
    assert client.post(path, {**notice_data(notices[1]), "expected": 6}).status_code == HTTPStatus.BAD_REQUEST
    assert row.notices.filter(state="pending").get().recipient_kind == "steward"
    assert row.audit.filter(action="notice_completed").count() == 1


def test_sent_purge_expired_job_binding_and_restore(scenario, mailoutbox):
    request, client, _, member, _, _ = scenario
    verify_email(member.user)
    sent = confirmed(scenario).notices.get()
    path = reverse("equipment_admin:notice_list")
    job = OutboxMessage.objects.get(pk=sent.mail_event)
    payload = outbox.decode(job)
    for change in ({"event": str(uuid4())}, {"decision_id": str(uuid4())}, {"revision": 7}):
        assert not outbox.delivery_allowed(job, {**payload, **change})
    assert client.post(path, notice_data(sent)).status_code == HTTPStatus.BAD_REQUEST
    assert outbox.run_batch() == {"sent": 1}
    assert len(mailoutbox) == 1
    assert client.post(path, notice_data(sent)).status_code == HTTPStatus.BAD_REQUEST
    OutboxMessage.objects.filter(pk=job.pk).update(updated_at=timezone.now() - timedelta(days=40))
    outbox.maintain()
    sent.refresh_from_db()
    assert sent.mail_state == "sent" and not OutboxMessage.objects.filter(pk=job.pk).exists()
    assert client.post(path, notice_data(sent)).status_code == HTTPStatus.BAD_REQUEST
    expired = confirmed(scenario, 30).notices.get()
    OutboxMessage.objects.filter(pk=expired.mail_event).update(expires_at=timezone.now() - timedelta(minutes=1))
    assert str(expired.pk).encode() in client.get(path).content
    assert selectors.pending_counts(request)["notices"] == 1
    assert client.post(path, notice_data(expired)).status_code == HTTPStatus.FOUND
    assert OutboxMessage.objects.get(pk=expired.mail_event).state == "cancelled"
    assert client.post(path, notice_data(expired)).status_code == HTTPStatus.BAD_REQUEST
    queued = confirmed(scenario, 50).notices.get()
    assert outbox.quarantine_restored() == 1
    assert OutboxMessage.objects.get(pk=queued.mail_event).state == "uncertain"
    assert confirmed(scenario, 70).notices.get().mail_event is None
    assert outbox.run_batch() == {} and len(mailoutbox) == 1


def test_fresh_authorization_revocation_mfa_and_membership_same_request(scenario):
    _, _, asset, member, owner, _ = scenario
    scoped, client = account("fresh-scope", INVENTORY, scope=("equipment", str(asset.pk)))
    scoped_request = get_request(scoped, client)
    assert access.can_manage_inventory(scoped_request) is True
    assert access.render_scopes(scoped_request)[access.INVENTORY_MANAGE] == frozenset({str(asset.pk)})
    assert selectors.inventory_assets(scoped_request).filter(pk=asset.pk).exists()
    assert portal.can_manage_equipment(scoped_request) is True
    assert portal.navigation_permissions(scoped_request)["equipment-admin"] is True

    grant = DirectPermissionGrant.objects.get(user=scoped, permission=INVENTORY)
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    assert access.can_manage_inventory(scoped_request) is False
    assert access.render_scopes(scoped_request)[access.INVENTORY_MANAGE] == frozenset()
    assert not selectors.inventory_assets(scoped_request).exists()
    assert portal.can_manage_equipment(scoped_request) is False
    assert portal.navigation_permissions(scoped_request)["equipment-admin"] is False
    assert selectors.pending_counts(scoped_request)["inventory"] == 0

    grant.revoked_at = None
    grant.save(update_fields=["revoked_at"])
    assert access.can_manage_inventory(scoped_request) is True
    scoped.mfa_device.delete()
    assert access.can_manage_inventory(scoped_request) is False
    assert not selectors.inventory_assets(scoped_request).exists()
    assert portal.can_manage_equipment(scoped_request) is False
    assert portal.navigation_permissions(scoped_request)["equipment-admin"] is False

    member_request = get_request(member.user, owner)
    assert portal.can_view_equipment(member_request) is True
    assert portal.navigation_permissions(member_request)["equipment"] is True
    assert portal.NAVIGATION["equipment"].allowed(member_request) is True
    MembershipStatusPeriod.objects.filter(member=member).update(status="ended")
    assert portal.can_view_equipment(member_request) is False
    assert portal.navigation_permissions(member_request)["equipment"] is False
    assert portal.NAVIGATION["equipment"].allowed(member_request) is False


def _assert_equipment_nav(request, expected_admin, expected_member):
    permissions = portal.render_navigation_permissions(request)
    assert permissions["equipment-admin"] is expected_admin
    assert permissions["equipment"] is expected_member
    labels = navigation_labels(portal.navigation_context(request))
    assert ("Geräteverwaltung" in labels) is expected_admin
    assert ("Geräte" in labels) is expected_member
    assert bool(portal.navigation_context(request)["equipment_counts"]) is expected_admin


def _assert_equipment_tasks(request, expected):
    keys = {key for key, _, _ in portal.pending_tasks(request)}
    assert ("equipment-requests" in keys) is expected
    assert ("equipment-inventory" in keys) is expected


def test_portal_render_permissions_and_tasks_are_fresh_same_request(scenario):
    _, _, asset, member, owner, _ = scenario
    row = make_reservation(member.user, owner, asset)
    assert row.status == "requested"

    # Grant revocation on the same GET request object.
    manager, client, _ = bound_portal_manager("portal-grant", asset, member)
    request = portal_request(manager, client)
    assert portal.render_membership_allows(request) is True
    _assert_equipment_nav(request, True, True)
    _assert_equipment_tasks(request, True)
    DirectPermissionGrant.objects.filter(
        user=manager, permission__in=(INVENTORY, RESERVATION),
    ).update(revoked_at=timezone.now())
    assert portal.render_membership_allows(request) is True
    _assert_equipment_nav(request, False, True)
    _assert_equipment_tasks(request, False)
    DirectPermissionGrant.objects.filter(
        user=manager, permission__in=(INVENTORY, RESERVATION),
    ).update(revoked_at=None)
    _assert_equipment_nav(request, True, True)
    _assert_equipment_tasks(request, True)

    # MFA device loss on the same GET request object.
    mfa_manager, mfa_client, _ = bound_portal_manager("portal-mfa", asset, member)
    request = portal_request(mfa_manager, mfa_client)
    assert portal.render_membership_allows(request) is True
    _assert_equipment_nav(request, True, True)
    _assert_equipment_tasks(request, True)
    mfa_manager.mfa_device.delete()
    assert portal.render_membership_allows(request) is True
    _assert_equipment_nav(request, False, False)
    _assert_equipment_tasks(request, False)


def test_portal_render_membership_and_context_are_fresh_same_request(scenario):
    _, _, asset, member, owner, _ = scenario
    row = make_reservation(member.user, owner, asset)
    assert row.status == "requested"
    ended_manager, ended_client, ended_member = bound_portal_manager(
        "portal-member", asset, member,
    )
    request = portal_request(ended_manager, ended_client)
    assert portal.render_membership_allows(request) is True
    _assert_equipment_nav(request, True, True)
    _assert_equipment_tasks(request, True)
    MembershipStatusPeriod.objects.filter(member=ended_member).update(status="ended")
    assert portal.render_membership_allows(request) is False
    assert portal.render_navigation_permissions(request)["equipment-admin"] is False
    assert portal.render_navigation_permissions(request)["equipment"] is False
    labels = navigation_labels(portal.navigation_context(request))
    assert "Geräteverwaltung" not in labels and "Geräte" not in labels
    assert portal.navigation_context(request)["equipment_counts"] == {}
    assert portal.pending_tasks(request) == ()
    MembershipStatusPeriod.objects.filter(member=ended_member).update(status="active")
    assert portal.render_membership_allows(request) is True
    _assert_equipment_nav(request, True, True)
    _assert_equipment_tasks(request, True)


def test_task_counts_respect_scope_member_scope_null_and_revocation(scenario):
    request, _, asset, member, owner, _ = scenario
    row = make_reservation(member.user, owner, asset)
    counts = selectors.pending_counts(request)
    assert counts == {"requests": 1, "extensions": 0, "notices": 0, "inventory": 2}

    scoped, client = account("task-scope-fresh", RESERVATION, scope=("equipment", str(asset.pk)))
    grant = DirectPermissionGrant.objects.create(
        user=scoped, permission=MEMBERS_READ, scope_resource="members", scope_id=str(member.pk),
    )
    scoped_request = request_for(scoped, client)
    assert selectors.pending_counts(scoped_request)["requests"] == 1
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    assert selectors.pending_counts(scoped_request) == {
        "requests": 0, "extensions": 0, "notices": 0, "inventory": 0,
    }
    grant.revoked_at = None
    grant.save(update_fields=["revoked_at"])
    assert selectors.pending_counts(scoped_request)["requests"] == 1
    scoped.mfa_device.delete()
    assert selectors.pending_counts(scoped_request)["requests"] == 0
    assert portal.navigation_permissions(get_request(scoped, client))["equipment-admin"] is False

    without_member_scope, client_without = account(
        "task-no-member-scope", RESERVATION, scope=("equipment", str(asset.pk)),
    )
    assert selectors.pending_counts(request_for(without_member_scope, client_without))["requests"] == 0
    outsider, outsider_client = account("task-outsider")
    assert selectors.pending_counts(request_for(outsider, outsider_client)) == {
        "requests": 0, "extensions": 0, "notices": 0, "inventory": 0,
    }
    assert portal.navigation_permissions(
        get_request(outsider, outsider_client),
    )["equipment-admin"] is False
    assert row.status == "requested"


def test_audit_actor_names_respect_member_scope_and_history(scenario):
    request, _, asset, member, owner, _ = scenario
    actor_user, actor_member, _ = make_member("audit-visible-actor")
    EquipmentAudit.objects.create(
        actor=actor_user, action="type_created", equipment_type=asset.equipment_type,
        details={"name": asset.equipment_type.name, "description": "", "max_loan_days": None},
    )
    viewer, viewer_client = account(
        "audit-scope-viewer", INVENTORY, scope=("equipment", str(asset.equipment_type_id)),
    )
    DirectPermissionGrant.objects.create(
        user=viewer, permission=MEMBERS_READ, scope_resource="members",
        scope_id=str(actor_member.pk),
    )
    visible_request = get_request(viewer, viewer_client)
    visible_entries = paginated_audit(
        visible_request, selectors.audit_queryset(visible_request, type_=asset.equipment_type),
    )[1]
    assert any(entry["actor"] == actor_member.display_name for entry in visible_entries)

    outsider, outsider_client = account(
        "audit-no-member-scope", INVENTORY, scope=("equipment", str(asset.equipment_type_id)),
    )
    outside_request = get_request(outsider, outsider_client)
    outside_entries = paginated_audit(
        outside_request, selectors.audit_queryset(outside_request, type_=asset.equipment_type),
    )[1]
    assert f"Konto #{actor_user.pk}" in {entry["actor"] for entry in outside_entries}
    assert actor_member.display_name not in str(outside_entries)
    page = outsider_client.get(reverse("equipment_admin:type_detail", args=[asset.equipment_type_id]))
    assert page.status_code == HTTPStatus.OK
    content = page.content.decode()
    assert actor_member.display_name not in content and actor_user.email not in content

    # Historical borrower snapshot stays unchanged even after a member rename.
    old_name = member.display_name
    row = make_reservation(member.user, owner, asset)
    member.family_name = "Umbenannt"
    member.save(update_fields=["family_name"])
    historical = paginated_audit(
        request, selectors.audit_queryset(request, reservation=row),
    )[1][0]
    assert old_name in historical["actor"] and "Umbenannt" not in str(historical)


def test_admin_reservation_detail_form_ids_are_unique(scenario):
    request, client, asset, member, owner, _ = scenario
    row = make_reservation(member.user, owner, asset)
    services.confirm_reservation(request, row.pk, expected=0)
    proposed = row.ends_at + timedelta(days=1)
    extension = services.request_extension(
        request_for(member.user, owner), row.pk, proposed_end=proposed, expected=1,
    )
    page = client.get(detail(row))
    assert page.status_code == HTTPStatus.OK
    ids = re.findall(r'\bid="([^"]+)"', page.content.decode())
    assert len(ids) == len(set(ids))
    assert {"decision_expected", "decision_reason", "extension_decision_reason"} <= set(ids)
    assert "id_expected" not in ids and "id_reason" not in ids

    services.decide_extension(
        request, extension.pk, reservation_id=row.pk, approve=False,
        reason="Synthetische Ablehnung", expected=2,
    )
    page = client.get(detail(row))
    assert page.status_code == HTTPStatus.OK
    ids = re.findall(r'\bid="([^"]+)"', page.content.decode())
    assert len(ids) == len(set(ids))
    assert {"decision_expected", "decision_reason", "extend_expected"} <= set(ids)
    assert "id_expected" not in ids and "id_reason" not in ids


def test_notice_and_inventory_query_growth(scenario):
    _, client, asset, member, owner, _ = scenario
    row = confirmed(scenario)
    paths = [
        (client, reverse("equipment_admin:notice_list")),
        (client, reverse("equipment_admin:inventory_communications")),
        (owner, reverse("equipment:inventory_changes")),
        (owner, reverse("equipment:asset_detail", args=[asset.pk])),
        (client, reverse("equipment_admin:reservation_list")),
    ]

    def counts():
        result = []
        for browser, url in paths:
            with CaptureQueriesContext(connection) as queries:
                page = browser.get(url)
                assert page.status_code == HTTPStatus.OK
            result.append(len(queries))
        return result

    small = counts()
    for i in range(8):
        confirmed(scenario, 30 + 2 * i)
        make_asset(scenario[0].user, client, asset.equipment_type, f"MEASURE-{i}")
    assert EquipmentNotice.objects.count() == NOTICE_SCALE
    assert row.member == member
    large = counts()
    print("Equipment SQL (1 → 9):", small, large)
    assert large == small
    assert max(large) <= MAX_EQUIPMENT_QUERIES


@pytest.mark.django_db(transaction=True)
def test_worker_serializes_cancel_through_transport(scenario, monkeypatch):
    _, _, _, member, owner, _ = scenario
    verify_email(member.user)
    row = confirmed(scenario)
    job = outbox.claim()
    entered, release = Event(), Event()
    observed = []

    class SyntheticTransport:
        def open(self):
            pass

        def close(self):
            pass

        def send_messages(self, messages):
            entered.set()
            assert release.wait(10)
            observed.append(Reservation.objects.get(pk=row.pk).status)
            return len(messages)

    def worker():
        try:
            return outbox.process(job)
        finally:
            connections.close_all()

    monkeypatch.setattr(outbox, "get_connection", lambda **kwargs: SyntheticTransport())
    cancel = request_for(member.user, owner)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(worker)
        try:
            assert entered.wait(10)
            with pytest.raises(OperationalError) as blocked, transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute("SET LOCAL lock_timeout = '250ms'")
                services.cancel_own_reservation(cancel, row.pk, expected=1)
            assert blocked.value.__cause__.sqlstate == "55P03"
        finally:
            release.set()
        assert future.result(timeout=10) == "sent"
    assert observed == ["confirmed"]
    assert services.cancel_own_reservation(cancel, row.pk, expected=1).status == "cancelled"
    other = confirmed(scenario, 30)
    claimed = outbox.claim()
    services.cancel_own_reservation(cancel, other.pk, expected=1)
    assert outbox.process(claimed) == "cancelled"
    assert observed == ["confirmed"]


def test_gist_and_transaction_rollback_even_if_precheck_misses(scenario, monkeypatch):
    request, _, asset, member, owner, _ = scenario
    row = confirmed(scenario)
    duplicate = make_reservation(member.user, owner, asset)
    with pytest.raises(IntegrityError) as conflict, transaction.atomic():
        Reservation.objects.filter(pk=duplicate.pk).update(
            status="confirmed", decided_by=request.user, decided_at=timezone.now(),
        )
    assert conflict.value.__cause__.diag.constraint_name == "equipment_reservation_no_overlap"
    monkeypatch.setattr(services, "has_confirmed_overlap", lambda *args, **kwargs: False)
    with pytest.raises(ValidationError, match="belegt"):
        services.confirm_reservation(request, duplicate.pk, expected=0)
    duplicate.refresh_from_db()
    assert duplicate.status == "requested" and duplicate.revision == 0
    assert not duplicate.notices.exists() and duplicate.audit.count() == 1
    assert row.notices.count() == 1
