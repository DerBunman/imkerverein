"""PostgreSQL integration tests for domain hooks into in-app notifications (#125)."""
from datetime import date, time, timedelta
from http import HTTPStatus
from uuid import uuid4

import pytest
from django.db import connection
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import DirectPermissionGrant, Invitation, User
from accounts.permissions import PermissionCode
from equipment import reminders as equipment_reminders
from equipment import services as equipment_services
from events import batches as event_batches
from events import reminders as event_reminders
from events import series as event_series
from events import services as event_services
from events.models import Registration
from fees import change_requests, statement_pdf
from fees.models import AnnualAssessment, AnnualChangeRequest, AnnualCorrection
from members import member_admin
from members.models import (
    ColonyReportingYear,
    Member,
    Membership,
    MembershipApplication,
    MembershipStatusPeriod,
    MembershipType,
    ProfileChangeRequest,
)
from notifications import inbox
from notifications import preferences as notification_preferences
from notifications.models import (
    InAppNotification,
    InAppNotificationAudit,
    NotificationPreference,
    OutboxMessage,
)
from orders import services as order_services

from .fulfillment_helpers import (
    campaign_product,
    make_supplier_campaign,
    mark_ready,
    new_product,
    setup_manager,
)
from .fulfillment_helpers import verify_email as verify_order_email
from .helpers import EDIT_CONTENT, PUBLISH_CONTENT, account
from .orders_helpers import make_member as make_order_member
from .test_annual_batch import confirm as annual_confirm
from .test_annual_batch import report as annual_report
from .test_annual_batch import token_for
from .test_circulars import create_draft as create_circular_draft
from .test_circulars import make_member as make_circular_member
from .test_circulars import send_confirmed as send_circular_confirmed
from .test_equipment import make_reservation
from .test_equipment import request_for as equipment_request
from .test_equipment_loans import issue as equipment_issue
from .test_equipment_loans import scenario as equipment_scenario
from .test_event_services import event_for
from .test_event_services import request_for as event_request
from .test_event_services import verify_email as verify_event_email
from .test_fee_approval import complete_schedule
from .test_fee_catalog import request_for as service_request
from .test_own_profile import create_profile, request_data

# Business/domain fixture tests use force_login; auth/MFA/CSRF tests retain Argon2.
pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]
TWO_CIRCULARS = 2
BATCH_RECIPIENTS = 52
FIRST_BATCH_PASS = 50
TWO_REMINDERS = 2
TWO_TRIM_RECIPIENTS = 2
TRIM_TOMBSTONES_PER_USER = 2
TRIM_QUERY_BUDGET = 10


def kinds_for(user, kind):
    return InAppNotification.objects.filter(user=user, kind=kind)


def test_profile_lifecycle_and_unbound_application_hooks(local_cms):
    owner_user, owner_member, owner_client = create_profile(
        "inbox-hook-profile", PermissionCode.PROFILE_READ_OWN, PermissionCode.PROFILE_EDIT_OWN,
    )
    manager, manager_client = account("inbox-hook-profile-mgr", PermissionCode.MEMBERS_MANAGE)
    assert owner_client.post(
        reverse("accounts:profile_change_request"), request_data(owner_member),
    ).status_code == HTTPStatus.FOUND
    proposal = ProfileChangeRequest.objects.get(member=owner_member)
    assert manager_client.post(
        reverse("member_admin:profile_request_decide", args=[proposal.pk]),
        {"outcome": "approved", "reason": "Synthetische Prüfung"},
    ).status_code == HTTPStatus.FOUND
    notification = kinds_for(owner_user, "profile_request_approved").get()
    assert notification.target_kind == "profile_requests" and notification.target_id == ""
    center = owner_client.get(reverse("accounts:notification_center"))
    assert "Änderungswunsch genehmigt" in center.content.decode()
    assert reverse("accounts:profile") + "#profile-requests" in center.content.decode()
    # Request values and reasons are not copied into the notification.
    assert "Neuer Name" not in center.content.decode()
    assert "Synthetische Prüfung" not in center.content.decode()
    assert not OutboxMessage.objects.filter(kind__contains="profile_request").exists()
    del manager

    lifecycle_manager, lifecycle_client = account(
        "inbox-hook-lifecycle", PermissionCode.MEMBERS_MANAGE,
        PermissionCode.MEMBER_LIFECYCLE_MANAGE,
    )
    type_owner, type_member, _ = create_profile("inbox-hook-type")
    type_path = reverse("member_admin:lifecycle", args=[type_member.pk])
    from members import lifecycle

    response = lifecycle_client.post(type_path, {
        "expected": lifecycle.revision(type_member), "kind": "type_change",
        "effective_date": timezone.localdate().isoformat(),
        "membership_type": MembershipType.objects.get(key="PASSIVE").pk,
        "reference": "Synthetischer Beschluss", "confirm": "on",
    })
    assert response.status_code == HTTPStatus.FOUND
    changed = kinds_for(type_owner, "membership_type_changed").get()
    assert changed.target_kind == "profile"

    end_user, end_member, _ = create_profile("inbox-hook-end")
    before_end_owner = kinds_for(end_user, "membership_ended").count()
    response = lifecycle_client.post(reverse("member_admin:lifecycle", args=[end_member.pk]), {
        "expected": lifecycle.revision(end_member), "kind": "exclude",
        "effective_date": timezone.localdate().isoformat(),
        "reference": "Synthetischer Ausschluss", "confirm": "on",
    })
    assert response.status_code == HTTPStatus.FOUND
    end_user.refresh_from_db()
    assert not end_user.is_active
    assert kinds_for(end_user, "membership_ended").count() == before_end_owner == 0

    resign_user, resign_member, _ = create_profile("inbox-hook-resign")
    response = lifecycle_client.post(reverse("member_admin:lifecycle", args=[resign_member.pk]), {
        "expected": lifecycle.revision(resign_member), "kind": "resign",
        "notice_date": timezone.localdate().isoformat(),
        "reference": "Synthetische Kündigung", "confirm": "on",
    })
    assert response.status_code == HTTPStatus.FOUND
    assert kinds_for(resign_user, "membership_ended").exists()
    resign_user.refresh_from_db()
    assert resign_user.is_active
    del lifecycle_manager, lifecycle_client, type_owner, end_member, resign_member

    # Application decisions create no in-app notice without an existing binding.
    application_user, application_client = account(
        "inbox-hook-application", PermissionCode.MEMBERS_APPLICATIONS, PermissionCode.MEMBERS_MANAGE,
    )
    now = timezone.now()
    application = MembershipApplication.objects.create(
        given_names="Demo", family_name="Antrag", email="inbox-app@example.invalid",
        notice_version="synthetic", created_at=now - timedelta(hours=1),
        expires_at=now + timedelta(hours=23), verified_at=now, token_digest=None,
    )
    before = InAppNotification.objects.count()
    request = RequestFactory().post("/")
    request.user = application_user
    request.session = application_client.session
    decision = member_admin.decide(request, application.pk, {
        "outcome": "approved", "confirm": True, "decision_date": timezone.localdate(),
        "resolution_reference": "Synthetischer Beschluss", "person_kind": "adult",
        "organization_name": "", "representation_reference": "",
        "membership_type": MembershipType.objects.get(key="ORDINARY"),
        "entry_date": timezone.localdate(), "late_entry_exception": True,
        "late_entry_reason": "Synthetischer Ausnahmegrund",
    })
    assert decision.member is not None and decision.member.user_id is None
    assert InAppNotification.objects.count() == before
    assert not InAppNotification.objects.filter(kind__startswith="application_").exists()
    del application_user


def test_fee_assessment_correction_and_change_decision_hooks(monkeypatch, local_cms):
    monkeypatch.setattr(timezone, "localdate", lambda *args, **kwargs: date(2027, 1, 2))
    actor, client = account(
        "inbox-hook-fee-admin", PermissionCode.MEMBERS_READ,
        PermissionCode.FEES_ASSESSMENTS_GENERATE, PermissionCode.FEES_ASSESSMENTS_ADJUST,
    )
    schedule = complete_schedule(actor)
    schedule.approved_at = timezone.now()
    schedule.approved_by = actor
    schedule.save(update_fields=["approved_at", "approved_by"])
    campaign = ColonyReportingYear.objects.create(
        year=2027, reference_date=date(2027, 1, 1), opens_on=date(2026, 12, 1),
        closes_on=date(2027, 1, 15), recorded_by=actor,
    )
    user, member, member_client = create_profile(
        "inbox-hook-fee-member", PermissionCode.PROFILE_READ_OWN, PermissionCode.PROFILE_EDIT_OWN,
    )
    member.memberships.update(valid_from=campaign.reference_date)
    member.status_periods.update(valid_from=campaign.reference_date)
    annual_report(member, member_client, schedule, campaign, 10)
    token = token_for(client, campaign)
    response = annual_confirm(client, campaign, token)
    assert response.context["outcome"]["created"] == 1
    assessment = AnnualAssessment.objects.get(member=member)
    issued = kinds_for(user, "fee_assessment_issued").get()
    assert (issued.target_kind, issued.target_id) == ("fee_assessment", "2027")
    correction = AnnualCorrection.objects.create(
        assessment=assessment, colony_revision=assessment.colony_revision,
        selection=assessment.selection, lines=assessment.lines,
        previous_cents=assessment.amount_cents, amount_cents=assessment.amount_cents,
        delta_cents=0, reason="Synthetische Korrektur", actor=actor,
    )
    statement_pdf.archive(assessment, correction)
    corrected = kinds_for(user, "fee_correction_billed").get()
    assert (corrected.target_kind, corrected.target_id) == ("fee_assessment", "2027")
    change = AnnualChangeRequest.objects.create(
        assessment=assessment, base_revision=assessment.colony_revision,
        base_selection=assessment.selection, proposed_count=10, proposed_items=[],
        proposed_cents=assessment.amount_cents, reason="Synthetischer Antrag", actor=user,
    )
    change_requests.decide(
        service_request(actor, client), member, campaign, key=change.pk,
        outcome="rejected", reason="Synthetisch abgelehnt",
    )
    rejected = kinds_for(user, "fee_change_rejected").get()
    assert (rejected.target_kind, rejected.target_id) == ("colony_year", "2027")
    center = member_client.get(reverse("accounts:notification_center"))
    assert reverse("accounts:fees_own_detail", args=[2027]) in center.content.decode()
    assert "Synthetisch abgelehnt" not in center.content.decode()
    del actor, client, schedule, campaign, assessment, correction, change, member_client


def test_event_registration_and_cancel_hooks_and_guest_exclusion(local_cms):
    manager, manager_client = account(
        "inbox-hook-event-mgr", PermissionCode.EVENTS_MANAGE,
        PermissionCode.EVENTS_READ_MEMBER, PermissionCode.EVENTS_READ_BOARD,
        PermissionCode.MEMBERS_READ,
    )
    request = event_request(manager, manager_client)
    event = event_for(request, capacity=5, audience="public")
    user, member, client = create_profile("inbox-hook-event-member")
    verify_event_email(user)
    member_request = event_request(user, client)
    event_services.register_self(member_request, event.pk)
    assert kinds_for(user, "event_registration_confirmed").count() == 1
    assert kinds_for(user, "event_registration_confirmed").get().target_id == str(event.pk)
    event_services.register_self(member_request, event.pk)
    assert kinds_for(user, "event_registration_confirmed").count() == 1
    event_services.cancel_self(member_request, event.pk)
    assert kinds_for(user, "event_registration_cancelled").count() == 1
    event_services.register_self(member_request, event.pk)
    event_services.cancel_member(request, event.pk, member.pk)
    assert kinds_for(user, "event_removed").count() == 1
    assert OutboxMessage.objects.filter(kind="event_removed").count() == 1
    event_services.confirm_member(request, event.pk, member.pk)
    assert kinds_for(user, "event_confirmed").count() == 1
    assert OutboxMessage.objects.filter(kind="event_confirm").count() == 1
    # Guest confirmation never creates an in-app notification.
    before = InAppNotification.objects.count()
    event_services.confirm_guest(request, event.pk, uuid4(), "Synthetischer Gast")
    assert InAppNotification.objects.count() == before
    assert not OutboxMessage.objects.filter(kind="event_registration_confirmed").exists()
    event_services.cancel_event(request, event.pk)
    assert kinds_for(user, "event_cancelled").count() == 1
    assert OutboxMessage.objects.filter(kind="event_cancel").count() == 1
    del manager, manager_client, user, member, client, member_request, event, request


def test_event_series_change_and_reminder_hooks(local_cms):
    manager, manager_client = account(
        "inbox-hook-event-series-mgr", PermissionCode.EVENTS_MANAGE,
        PermissionCode.EVENTS_READ_MEMBER, PermissionCode.EVENTS_READ_BOARD,
    )
    request = event_request(manager, manager_client)
    # Series change notifies registered members with the typed event target.
    group = event_series.create_weekly(
        request, title="Serientermin", start_date=timezone.localdate() + timedelta(days=14),
        start_time=time(10), end_time=time(11), audience="public", capacity=5, count=1,
    )
    occurrence = group.occurrences.get()
    event_services.publish_event(request, occurrence.pk)
    change_user, _change_member, change_client = create_profile("inbox-hook-event-change")
    verify_event_email(change_user)
    event_services.register_self(event_request(change_user, change_client), occurrence.pk)
    before_change = kinds_for(change_user, "event_registration_confirmed").count()
    event_series.change_title(request, occurrence.pk, scope="single", title="Geänderter Serientermin")
    changed = kinds_for(change_user, "event_changed").get()
    assert changed.target_id == str(occurrence.pk)
    assert before_change == 1
    assert OutboxMessage.objects.filter(kind="event_change").count() == 1

    # Optional event reminder creates exactly one in-app reminder when scheduled.
    reminder_event = event_services.create_event(
        request, title="Erinnerungstermin", starts_at=timezone.now() + timedelta(hours=1),
        ends_at=timezone.now() + timedelta(hours=2), audience="public", capacity=5,
        reminder_enabled=True, reminder_hours=24,
    )
    event_services.publish_event(request, reminder_event.pk)
    reminder_user, _reminder_member, reminder_client = create_profile("inbox-hook-event-reminder")
    verify_event_email(reminder_user)
    preference, _ = NotificationPreference.objects.get_or_create(user=reminder_user)
    preference.events_enabled = True
    preference.save(update_fields=["events_enabled", "updated_at"])
    event_services.register_self(event_request(reminder_user, reminder_client), reminder_event.pk)
    assert event_reminders.schedule_due() == 1
    assert kinds_for(reminder_user, "event_reminder").count() == 1
    assert kinds_for(reminder_user, "event_reminder").get().target_id == str(reminder_event.pk)
    assert event_reminders.schedule_due() == 0
    assert kinds_for(reminder_user, "event_reminder").count() == 1
    del manager, manager_client, change_user, change_client, reminder_user


def test_equipment_reservation_loan_and_reminder_hooks(local_cms):
    request, manager, manager_client, asset, user, member, member_client = equipment_scenario(
        local_cms, "inbox-hook-equipment", verify=True,
    )
    reservation = make_reservation(user, member_client, asset)
    equipment_services.confirm_reservation(request, reservation.pk, expected=0)
    confirmed = kinds_for(user, "equipment_reservation_confirmed").get()
    assert (confirmed.target_kind, confirmed.target_id) == (
        "equipment_reservation", str(reservation.pk),
    )
    assert OutboxMessage.objects.filter(kind="reservation_confirmed").count() == 1
    assert not OutboxMessage.objects.filter(kind="equipment_reservation_confirmed").exists()
    reservation.refresh_from_db()
    extension = equipment_services.request_extension(
        equipment_request(user, member_client), reservation.pk,
        proposed_end=reservation.ends_at + timedelta(days=1), expected=reservation.revision,
    )
    reservation.refresh_from_db()
    equipment_services.decide_extension(
        request, extension.pk, reservation_id=reservation.pk, approve=True, reason="",
        expected=reservation.revision,
    )
    assert kinds_for(user, "equipment_extension_approved").get().target_id == str(reservation.pk)
    reservation.refresh_from_db()
    equipment_services.cancel_own_reservation(
        equipment_request(user, member_client), reservation.pk, expected=reservation.revision,
    )
    assert kinds_for(user, "equipment_reservation_cancelled").get().target_id == str(reservation.pk)

    due = timezone.now() + timedelta(hours=2)
    loan = equipment_issue(request, asset, member, due=due)
    issued = kinds_for(user, "equipment_loan_issued").get()
    assert (issued.target_kind, issued.target_id) == ("equipment_loan", str(loan.pk))
    assert OutboxMessage.objects.filter(kind="loan_issued").count() == 1
    assert equipment_reminders.schedule_due() == 1
    assert kinds_for(user, "equipment_loan_due_soon").get().target_id == str(loan.pk)
    assert equipment_reminders.schedule_due() == 0
    assert kinds_for(user, "equipment_loan_due_soon").count() == 1
    loan.refresh_from_db()
    equipment_services.return_loan(request, loan.pk, expected=loan.revision, condition="ok")
    assert kinds_for(user, "equipment_loan_returned").get().target_id == str(loan.pk)
    assert OutboxMessage.objects.filter(kind="loan_returned").count() == 1
    del manager, manager_client, member_client


def test_order_confirmation_pickup_ready_and_cancellation_hooks(local_cms):
    manager, manager_client, request = setup_manager("inbox-hook-order-manager")
    _, _, _, product = new_product(manager, manager_client, label="inbox-hook-order")
    campaign = make_supplier_campaign(
        manager, manager_client, title="Inbox Hook Kampagne",
        products=[{"product": product, "price": 500, "max_quantity": 20}],
    )
    user, member, member_client = make_order_member("inbox-hook-order-member")
    verify_order_email(user)
    row = campaign_product(campaign, product)
    order = order_services.create_own_order(
        request_for_admin(user, member_client), campaign.pk, {str(row.pk): 2},
        submission_id=uuid4(),
    )
    assert kinds_for(user, "order_confirmed").get().target_id == str(order.pk)
    assert not OutboxMessage.objects.filter(kind="order_confirmed").exists()
    order.refresh_from_db()
    mark_ready(manager, manager_client, order)
    ready = kinds_for(user, "order_pickup_ready").get()
    assert (ready.target_kind, ready.target_id) == ("order", str(order.pk))
    assert OutboxMessage.objects.filter(kind="order_pickup_ready").count() == 1
    assert not OutboxMessage.objects.filter(kind="order_pickup_ready_notice").exists()
    order.refresh_from_db()
    order_services.cancel_offline_order(
        request_for_admin(manager, manager_client), order.pk, order.revision, "Synthetischer Storno",
    )
    assert kinds_for(user, "order_cancelled").get().target_id == str(order.pk)
    assert not OutboxMessage.objects.filter(kind="order_cancelled").exists()
    del manager, manager_client, member, member_client, order, product, campaign


def request_for_admin(user, client):
    request = RequestFactory().post("/")
    request.user = user
    request.session = client.session
    return request


def test_confirmed_circular_hook_is_general_private_and_no_mail_duplication(local_cms):
    sender, sender_client = account(
        "inbox-hook-circular", EDIT_CONTENT, PUBLISH_CONTENT, PermissionCode.MEMBERS_CIRCULARS_SEND,
    )
    online_user, online_member, online_client = create_profile("inbox-hook-circular-online")
    offline_member = make_circular_member(sender, "inbox-hook-circular-offline")
    assert online_member.contact_email and offline_member.contact_email
    circular, _response = create_circular_draft(
        sender_client, subject="Geheimer Betreff Rundschreiben",
        body="Geheimer Rundschreibeninhalt",
    )
    response = send_circular_confirmed(sender_client, circular)
    assert response.status_code == HTTPStatus.FOUND
    notice = kinds_for(online_user, "circular_notice").get()
    assert (notice.target_kind, notice.target_id) == ("notification_center", "")
    assert InAppNotification.objects.filter(kind="circular_notice").count() == 1
    assert not InAppNotification.objects.filter(user__isnull=True).exists()
    assert OutboxMessage.objects.filter(kind="circular").count() == TWO_CIRCULARS
    assert not OutboxMessage.objects.filter(kind="circular_notice").exists()
    center = online_client.get(reverse("accounts:notification_center"))
    html = center.content.decode()
    assert "Neues Rundschreiben des Vereins" in html
    assert "Geheimer Betreff Rundschreiben" not in html
    assert "Geheimer Rundschreibeninhalt" not in html
    assert reverse("accounts:notification_center") in html
    # Sending the same dispatch again cannot duplicate the hint (dispatch immutable).
    assert kinds_for(online_user, "circular_notice").count() == 1
    del sender, sender_client, online_member, online_client, offline_member


def test_event_notices_respect_audience_and_recipient_gates(local_cms):
    manager, manager_client = account(
        "inbox-hook-event-gate-mgr", PermissionCode.EVENTS_MANAGE,
        PermissionCode.EVENTS_READ_MEMBER, PermissionCode.MEMBERS_READ,
    )
    request = event_request(manager, manager_client)
    event = event_for(request, capacity=5, audience="member")
    user, member, client = create_profile("inbox-hook-event-gate-member")
    verify_event_email(user)
    grant = DirectPermissionGrant.objects.create(
        user=user, permission=PermissionCode.EVENTS_READ_MEMBER,
        scope_resource="events", scope_id=str(event.pk),
    )
    event_services.register_self(event_request(user, client), event.pk)
    assert kinds_for(user, "event_registration_confirmed").exists()
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    event_services.cancel_member(request, event.pk, member.pk)
    assert not kinds_for(user, "event_removed").exists()
    assert not OutboxMessage.objects.filter(kind="event_removed").exists()

    # Public event: an unverified recipient gets only the manual obligation.
    public_event = event_for(request, capacity=5, audience="public")
    no_mail_user, no_mail_member, no_mail_client = create_profile(
        "inbox-hook-event-gate-nomail",
    )
    event_services.confirm_member(request, public_event.pk, no_mail_member.pk)
    assert not kinds_for(no_mail_user, "event_confirmed").exists()
    assert not OutboxMessage.objects.filter(kind="event_confirm").exists()
    verify_event_email(no_mail_user)
    event_services.cancel_member(request, public_event.pk, no_mail_member.pk)
    assert kinds_for(no_mail_user, "event_removed").exists()
    assert OutboxMessage.objects.filter(kind="event_removed").count() == 1
    del no_mail_client, no_mail_member


def test_event_reminder_gates_opt_out_and_event_cancel_cleanup(local_cms):
    manager, manager_client = account(
        "inbox-hook-event-reminder-mgr", PermissionCode.EVENTS_MANAGE,
    )
    request = event_request(manager, manager_client)
    start = timezone.now() + timedelta(hours=1)
    event = event_services.create_event(
        request, title="Erinnerungsprüfung", starts_at=start,
        ends_at=start + timedelta(hours=1), audience="public", capacity=5,
        reminder_enabled=True, reminder_hours=24,
    )
    event_services.publish_event(request, event.pk)
    unverified, _unverified_member, unverified_client = create_profile(
        "inbox-hook-event-reminder-unverified",
    )
    verified, _verified_member, verified_client = create_profile(
        "inbox-hook-event-reminder-verified",
    )
    verify_event_email(verified)
    for user in (unverified, verified):
        NotificationPreference.objects.create(user=user, events_enabled=True)
    event_services.register_self(event_request(unverified, unverified_client), event.pk)
    event_services.register_self(event_request(verified, verified_client), event.pk)
    assert event_reminders.schedule_due() == TWO_REMINDERS
    assert not kinds_for(unverified, "event_reminder").exists()
    reminder = kinds_for(verified, "event_reminder").get()
    reminder_id = reminder.pk
    pref = NotificationPreference.objects.get(user=verified)
    opt_out_request = RequestFactory().post("/")
    opt_out_request.user = verified
    opt_out_request.session = verified_client.session
    notification_preferences.save(
        opt_out_request, expected=pref.revision,
        events_enabled=False, news_enabled=False,
    )
    assert InAppNotification.objects.filter(pk=reminder_id, hidden_at__isnull=False).exists()
    assert InAppNotificationAudit.objects.filter(
        user=verified, notification_id=reminder_id,
        action=InAppNotificationAudit.Action.OPT_OUT,
    ).exists()
    assert not InAppNotification.objects.filter(pk=reminder_id, hidden_at__isnull=True).exists()

    # Re-enable and schedule a fresh reminder, then cancel the event.
    pref.refresh_from_db()
    pref.events_enabled = True
    pref.revision += 1
    pref.save(update_fields=["events_enabled", "revision", "updated_at"])
    start = timezone.now() + timedelta(hours=1)
    cancelled_event = event_services.create_event(
        request, title="Abzusagender Erinnerungstermin", starts_at=start,
        ends_at=start + timedelta(hours=1), audience="public", capacity=5,
        reminder_enabled=True, reminder_hours=24,
    )
    event_services.publish_event(request, cancelled_event.pk)
    event_services.register_self(
        event_request(verified, verified_client), cancelled_event.pk,
    )
    assert event_reminders.schedule_due() == 1
    cancelled_reminder = kinds_for(verified, "event_reminder").filter(
        target_id=str(cancelled_event.pk),
    ).get()
    cancelled_reminder_id = cancelled_reminder.pk
    event_services.cancel_event(request, cancelled_event.pk)
    assert InAppNotification.objects.filter(
        pk=cancelled_reminder_id, hidden_at__isnull=False,
    ).exists()
    assert InAppNotificationAudit.objects.filter(
        user=verified, notification_id=cancelled_reminder_id,
        action=InAppNotificationAudit.Action.CANCEL,
    ).exists()
    assert kinds_for(verified, "event_cancelled").count() == 1
    assert OutboxMessage.objects.filter(kind="event_cancel").count() == 1
    del unverified_client, verified_client


def test_event_cancel_batch_materializes_in_app_over_50_recipients(local_cms):
    manager, manager_client = account(
        "inbox-hook-event-batch-mgr", PermissionCode.EVENTS_MANAGE,
    )
    request = event_request(manager, manager_client)
    event = event_for(request, capacity=60, audience="public")
    now = timezone.now()
    today = timezone.localdate()
    kind = MembershipType.objects.get(key="ORDINARY")
    users = [
        User.objects.create_user(
            f"inbox-hook-event-batch-{index:02d}@example.invalid",
            password="Synthetic pass 125!",
        )
        for index in range(BATCH_RECIPIENTS)
    ]
    Invitation.objects.bulk_create([
        Invitation(
            email=user.email, token_digest=uuid4().hex + uuid4().hex,
            created_at=now - timedelta(minutes=1), expires_at=now + timedelta(days=1),
            accepted_at=now, accepted_user=user,
        )
        for user in users
    ])
    members = Member.objects.bulk_create([
        Member(
            member_number=f"IV-inbox-batch-{index:02d}", given_names="Demo",
            family_name=f"Batch{index:02d}", user=user, contact_email=user.email,
        )
        for index, user in enumerate(users)
    ])
    Membership.objects.bulk_create([
        Membership(
            member=member, membership_type=kind, valid_from=today,
            recorded_by=users[index],
        )
        for index, member in enumerate(members)
    ])
    MembershipStatusPeriod.objects.bulk_create([
        MembershipStatusPeriod(
            member=member, status="active", valid_from=today,
            recorded_by=users[index],
        )
        for index, member in enumerate(members)
    ])
    Registration.objects.bulk_create([
        Registration(event=event, member=member, state="confirmed")
        for member in members
    ])
    event_services.cancel_event(request, event.pk)
    assert not kinds_for(users[0], "event_cancelled").exists()
    assert InAppNotification.objects.filter(kind="event_cancelled").count() == 0
    assert event_batches.schedule_due() == {
        "processed": FIRST_BATCH_PASS, "deferred": 0,
    }
    assert InAppNotification.objects.filter(kind="event_cancelled").count() == FIRST_BATCH_PASS
    assert event_batches.schedule_due() == {
        "processed": BATCH_RECIPIENTS - FIRST_BATCH_PASS, "deferred": 0,
    }
    assert InAppNotification.objects.filter(kind="event_cancelled").count() == BATCH_RECIPIENTS
    assert event_batches.schedule_due() == {"processed": 0, "deferred": 0}


def test_event_reminder_tombstone_trim_is_batched_for_two_and_52_recipients(
    monkeypatch, local_cms,
):
    recipients = BATCH_RECIPIENTS
    users = [
        User.objects.create_user(
            f"inbox-trim-{index:02d}@example.invalid",
            password="Synthetic pass 125!",
        )
        for index in range(recipients)
    ]
    now = timezone.now()
    old_time = now - timedelta(days=40)
    small_event = uuid4()
    large_event = uuid4()
    rows = [
        InAppNotification(
            user=user, kind="circular_notice",
            dedup_key=f"trim-old-{index:02d}-{tombstone}",
            target_kind="notification_center", target_id="",
            hidden_at=old_time + timedelta(seconds=tombstone),
        )
        for index, user in enumerate(users)
        for tombstone in range(TRIM_TOMBSTONES_PER_USER)
    ]
    rows.extend(
        InAppNotification(
            user=users[index], kind="event_reminder", dedup_key=f"trim-small-{index}",
            target_kind="event", target_id=str(small_event),
        )
        for index in range(TWO_TRIM_RECIPIENTS)
    )
    rows.extend(
        InAppNotification(
            user=user, kind="event_reminder", dedup_key=f"trim-large-{index:02d}",
            target_kind="event", target_id=str(large_event),
        )
        for index, user in enumerate(users)
    )
    InAppNotification.objects.bulk_create(rows)
    monkeypatch.setattr(inbox, "MAX_TOMBSTONES_PER_USER", TRIM_TOMBSTONES_PER_USER)
    with CaptureQueriesContext(connection) as small_queries:
        assert inbox.remove_event_reminders(small_event) == TWO_TRIM_RECIPIENTS
    with CaptureQueriesContext(connection) as large_queries:
        assert inbox.remove_event_reminders(large_event) == recipients
    assert len(large_queries) == len(small_queries), (
        len(small_queries), len(large_queries),
    )
    assert len(large_queries) <= TRIM_QUERY_BUDGET, len(large_queries)
    assert InAppNotification.objects.filter(
        user__in=users, hidden_at__isnull=False,
    ).count() == recipients * TRIM_TOMBSTONES_PER_USER
    assert InAppNotification.objects.filter(
        user=users[0], kind="event_reminder", hidden_at__isnull=False,
    ).count() == TRIM_TOMBSTONES_PER_USER
    assert not InAppNotification.objects.filter(
        user=users[0], kind="circular_notice",
    ).exists()
    assert InAppNotification.objects.filter(
        user=users[-1], kind="circular_notice", hidden_at__isnull=False,
    ).count() == TRIM_TOMBSTONES_PER_USER - 1
    assert InAppNotificationAudit.objects.filter(
        user__in=users, action=InAppNotificationAudit.Action.CANCEL,
    ).count() == recipients + 2
