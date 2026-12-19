from concurrent.futures import ThreadPoolExecutor
from datetime import time, timedelta
from threading import Barrier
from uuid import uuid4

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import close_old_connections, connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.permissions import PermissionCode
from events import batches, notifications, series, services
from events.models import (
    EventAudit,
    EventNoticeBatch,
    EventNoticeBatchItem,
    GuestRegistration,
    ManualNotice,
    Registration,
)
from notifications import outbox
from notifications.models import OutboxMessage, RestoreQuarantine

from .helpers import account
from .test_event_services import event_for, request_for, verify_email
from .test_own_profile import create_profile

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]


def bulk_guests(event, count):
    return GuestRegistration.objects.bulk_create([
        GuestRegistration(event=event, name=f"Gast {i:02d}", state="confirmed") for i in range(count)
    ])


def test_cancel_over_limit_snapshots_and_materializes_bounded(local_cms):
    manager, client = account("batch-cancel", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = event_for(request, capacity=60)
    user, member, member_client = create_profile("batch-cancel-recipient")
    verify_email(user)
    services.register_self(request_for(user, member_client), event.pk)
    bulk_guests(event, 55)
    services.cancel_event(request, event.pk)
    event.refresh_from_db()
    assert event.cancelled
    # Nothing is delivered eagerly; the durable snapshot holds everything.
    assert not OutboxMessage.objects.filter(kind="event_cancel").exists()
    assert not ManualNotice.objects.filter(event=event).exists()
    batch = EventNoticeBatch.objects.get(anchor=event)
    assert batch.occasion == "event_cancel"
    assert batch.items.count() == 56
    assert batch.items.filter(processed_at__isnull=True).count() == 56
    audit = EventAudit.objects.get(event=event, action="event_cancelled")
    assert audit.details == {"cancelled": {"before": False, "after": True}, "recipient_count": 56}
    assert EventAudit.objects.filter(event=event, action="event_cancelled").count() == 1
    # First bounded pass: 50 items, including the electronic member.
    assert batches.schedule_due() == {"processed": 50, "deferred": 0}
    assert batch.items.filter(processed_at__isnull=False).count() == 50
    assert OutboxMessage.objects.filter(kind="event_cancel").count() == 1
    # Second pass drains the remainder and finalizes the batch.
    assert batches.schedule_due() == {"processed": 6, "deferred": 0}
    batch.refresh_from_db()
    assert batch.items.filter(processed_at__isnull=True).count() == 0
    assert batch.finished_at is not None
    # Exactly one delivery obligation per recipient; the member got mail, guests manual.
    assert ManualNotice.objects.filter(event=event).count() == 56
    assert ManualNotice.objects.filter(event=event, registration__member=member, mail_event__isnull=False).count() == 1
    assert ManualNotice.objects.filter(event=event, guest__isnull=False).count() == 55
    assert EventAudit.objects.filter(event=event, action="notice_created").count() == 56
    # A third retry is a no-op: no duplicates, no lost progress.
    assert batches.schedule_due() == {"processed": 0, "deferred": 0}
    assert ManualNotice.objects.filter(event=event).count() == 56


def test_queue_full_defers_mail_but_not_manual_items(local_cms):
    manager, client = account("batch-queue", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = event_for(request, capacity=60)
    user, member, member_client = create_profile("batch-queue-recipient")
    verify_email(user)
    services.register_self(request_for(user, member_client), event.pk)
    bulk_guests(event, 55)
    services.cancel_event(request, event.pk)
    batch = EventNoticeBatch.objects.get(anchor=event)
    now = timezone.now()
    OutboxMessage.objects.bulk_create([
        OutboxMessage(dedup_key=f"fill-{i:04d}", payload_digest="x", kind="contact",
                      encrypted_payload="x", available_at=now, expires_at=now + timedelta(hours=1))
        for i in range(outbox.MAX_QUEUE)
    ])
    # The electronic member (position 0) defers; the manual guests behind it still progress.
    assert batches.schedule_due() == {"processed": 49, "deferred": 1}
    assert ManualNotice.objects.filter(event=event, guest__isnull=False).count() == 49
    assert not OutboxMessage.objects.filter(kind="event_cancel").exists()
    assert batch.items.filter(processed_at__isnull=True).count() == 7
    # Free the queue and drain the remainder.
    OutboxMessage.objects.filter(dedup_key__startswith="fill-").delete()
    assert batches.schedule_due() == {"processed": 7, "deferred": 0}
    assert OutboxMessage.objects.filter(kind="event_cancel").count() == 1
    assert ManualNotice.objects.filter(event=event).count() == 56


def test_cancel_supersedes_previous_manual_notice(local_cms):
    manager, client = account("batch-supersede", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = event_for(request, capacity=60)
    user, member, member_client = create_profile("batch-supersede-recipient")
    registration = services.register_self(request_for(user, member_client), event.pk)
    previous = ManualNotice.objects.create(event=event, registration=registration, kind="promotion")
    bulk_guests(event, 60)
    services.cancel_event(request, event.pk)
    previous.refresh_from_db()
    assert previous.state == "superseded"
    batch = EventNoticeBatch.objects.get(anchor=event)
    assert batch.items.count() == 61
    batches.schedule_due()
    batches.schedule_due()
    assert ManualNotice.objects.filter(event=event, kind="promotion").count() == 1
    assert ManualNotice.objects.get(event=event, kind="promotion").state == "superseded"
    assert ManualNotice.objects.filter(event=event, kind="cancellation").count() == 61


def test_stale_member_snapshot_is_superseded_not_delivered(local_cms):
    manager, client = account("batch-stale", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = event_for(request, capacity=2)
    user, member, member_client = create_profile("batch-stale-recipient")
    verify_email(user)
    registration = services.register_self(request_for(user, member_client), event.pk)
    audit = services._audit(event, manager, member, "event_cancelled", {
        "cancelled": {"before": False, "after": True}, "recipient_count": 1,
    })
    notifications.snapshot_batch(
        manager, occasion="event_cancel", anchor_event=event,
        members=[(registration, audit)], guests=[],
    )
    # A later transition invalidates the snapshot without changing the event.
    registration.generation += 1
    registration.save(update_fields=["generation"])
    assert batches._process_open() == {"processed": 1, "deferred": 0}
    item = EventNoticeBatchItem.objects.get()
    assert item.processed_at is not None and item.notice is None
    assert not ManualNotice.objects.filter(event=event).exists()
    assert not OutboxMessage.objects.filter(kind="event_cancel").exists()


def test_process_authorized_requires_current_manage_scope(local_cms):
    manager, client = account("batch-owner", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = event_for(request, capacity=60)
    bulk_guests(event, 60)
    services.cancel_event(request, event.pk)
    batch = EventNoticeBatch.objects.get(anchor=event)
    outsider, outsider_client = account(
        "batch-outsider", PermissionCode.EVENTS_MANAGE, scope=("events", str(uuid4())),
    )
    outsider_request = request_for(outsider, outsider_client)
    with pytest.raises(PermissionDenied):
        batches.process_authorized(outsider_request, batch.pk)
    assert batch.items.filter(processed_at__isnull=True).count() == 60
    # HTTP path stays fail-closed for the same scope.
    path = reverse("events:manual_notices")
    assert outsider_client.post(path, {"action": "process_batch", "batch": batch.pk}).status_code == 403
    # The owner may process and reach the worklist.
    assert client.post(path, {"action": "process_batch", "batch": batch.pk}).status_code == 302
    assert batch.items.filter(processed_at__isnull=True).count() == 10


def test_board_audience_batch_requires_read_scope(local_cms):
    creator, creator_client = account(
        "batch-board-creator", PermissionCode.EVENTS_MANAGE, PermissionCode.EVENTS_READ_BOARD,
    )
    request = request_for(creator, creator_client)
    event = event_for(request, capacity=60, audience="board")
    bulk_guests(event, 60)
    services.cancel_event(request, event.pk)
    batch = EventNoticeBatch.objects.get(anchor=event)
    manager, manager_client = account("batch-board-manage", PermissionCode.EVENTS_MANAGE)
    manager_request = request_for(manager, manager_client)
    # Manage scope alone does not expose board-audience delivery tasks.
    assert batches.pending_count(manager_request) == 0
    assert not list(batches.open_batches(manager_request))
    with pytest.raises(PermissionDenied):
        batches.process_authorized(manager_request, batch.pk)
    # The creator, with board read scope, sees and can act.
    assert batches.pending_count(request) == 60
    assert list(batches.open_batches(request))


def test_series_change_over_limit_snapshots(local_cms):
    actor, client = account("batch-series", PermissionCode.EVENTS_MANAGE)
    request = request_for(actor, client)
    start = timezone.localdate() + timedelta(days=14)
    group = series.create_weekly(
        request, title="Vorher", start_date=start, start_time=time(10), end_time=time(11),
        audience="public", capacity=60, count=1,
    )
    row = group.occurrences.get()
    services.publish_event(request, row.pk)
    bulk_guests(row, 55)
    series.change_title(request, row.pk, scope="single", title="Nachher")
    batch = EventNoticeBatch.objects.get(anchor=row)
    assert batch.occasion == "event_change"
    assert batch.items.count() == 55
    assert not ManualNotice.objects.filter(event=row).exists()
    assert EventAudit.objects.filter(event=row, action="series_title_changed").count() == 1
    batches.schedule_due()
    batches.schedule_due()
    assert ManualNotice.objects.filter(event=row, kind="change").count() == 55


def test_second_change_supersedes_stale_first_snapshot(local_cms):
    actor, client = account("batch-change-stale", PermissionCode.EVENTS_MANAGE)
    request = request_for(actor, client)
    start = timezone.localdate() + timedelta(days=14)
    group = series.create_weekly(
        request, title="Erst", start_date=start, start_time=time(10), end_time=time(11),
        audience="public", capacity=60, count=1,
    )
    row = group.occurrences.get()
    services.publish_event(request, row.pk)
    bulk_guests(row, 55)
    series.change_title(request, row.pk, scope="single", title="Zweit")
    first_batch = EventNoticeBatch.objects.get(anchor=row)
    series.change_title(request, row.pk, scope="single", title="Dritt")
    assert EventNoticeBatch.objects.count() == 2
    # A later change invalidates the first snapshot: its items supersede, never re-deliver.
    assert batches._process_open(batch=first_batch.pk, limit=60) == {"processed": 55, "deferred": 0}
    assert first_batch.items.filter(processed_at__isnull=True).count() == 0
    assert first_batch.items.filter(notice__isnull=True).count() == 55
    assert not ManualNotice.objects.filter(event=row).exists()
    # The current snapshot still delivers exactly once.
    batches.schedule_due()
    batches.schedule_due()
    assert ManualNotice.objects.filter(event=row, kind="change").count() == 55


def test_promote_before_change_uses_fresh_generation_eager(local_cms):
    actor, client = account("batch-promote", PermissionCode.EVENTS_MANAGE)
    request = request_for(actor, client)
    start = timezone.localdate() + timedelta(days=14)
    group = series.create_weekly(
        request, title="Vorher", start_date=start, start_time=time(10), end_time=time(11),
        audience="public", capacity=1, count=1,
    )
    row = group.occurrences.get()
    services.publish_event(request, row.pk)
    first, first_member, first_client = create_profile("batch-promote-first")
    second, second_member, second_client = create_profile("batch-promote-second")
    verify_email(first)
    verify_email(second)
    services.register_self(request_for(first, first_client), row.pk)
    services.register_self(request_for(second, second_client), row.pk)
    series.change(request, row.pk, scope="single", title="Nachher", capacity=2)
    second_reg = Registration.objects.get(event=row, member=second_member)
    assert second_reg.state == "confirmed" and second_reg.generation == 1
    assert OutboxMessage.objects.filter(kind="event_promotion").count() == 1
    change_jobs = list(OutboxMessage.objects.filter(kind="event_change"))
    assert len(change_jobs) == 2
    # No stale change notice: the promoted member's notice carries the fresh generation.
    second_job = next(job for job in change_jobs if outbox.decode(job)["registration_id"] == second_reg.pk)
    assert outbox.decode(second_job)["generation"] == 1
    assert all(outbox.delivery_allowed(job, outbox.decode(job)) for job in change_jobs)


def test_promote_before_change_uses_fresh_generation_batched(local_cms):
    actor, client = account("batch-promote-batched", PermissionCode.EVENTS_MANAGE)
    request = request_for(actor, client)
    start = timezone.localdate() + timedelta(days=14)
    group = series.create_weekly(
        request, title="Vorher", start_date=start, start_time=time(10), end_time=time(11),
        audience="public", capacity=1, count=1,
    )
    row = group.occurrences.get()
    services.publish_event(request, row.pk)
    first, first_member, first_client = create_profile("batch-promote-batched-first")
    second, second_member, second_client = create_profile("batch-promote-batched-second")
    verify_email(first)
    verify_email(second)
    services.register_self(request_for(first, first_client), row.pk)
    services.register_self(request_for(second, second_client), row.pk)
    bulk_guests(row, 55)
    # Raise capacity well above the confirmed guests so the waiting member is promoted.
    series.change(request, row.pk, scope="single", title="Nachher", capacity=60)
    batch = EventNoticeBatch.objects.get(anchor=row)
    second_reg = Registration.objects.get(event=row, member=second_member)
    assert second_reg.state == "confirmed" and second_reg.generation == 1
    # The snapshot captured the fresh post-promotion generation, so it is not superseded.
    assert batch.items.get(registration=second_reg).generation == 1
    batches.schedule_due()
    batches.schedule_due()
    assert OutboxMessage.objects.filter(kind="event_promotion").count() == 1
    change_jobs = list(OutboxMessage.objects.filter(kind="event_change"))
    assert len(change_jobs) == 2
    assert all(outbox.delivery_allowed(job, outbox.decode(job)) for job in change_jobs)


def test_manual_notice_done_retires_dead_connect_job(local_cms):
    manager, client = account("batch-manual-retry", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = event_for(request)
    user, member, member_client = create_profile("batch-manual-recipient")
    verify_email(user)
    services.register_self(request_for(user, member_client), event.pk)
    services.cancel_event(request, event.pk)
    job = OutboxMessage.objects.get(kind="event_cancel")
    OutboxMessage.objects.filter(pk=job.pk).update(state="dead", error_code="connect")
    notice = ManualNotice.objects.get(mail_event=job.pk)
    services.record_manual_notice(request, notice.pk, method="phone", note="Synthetisch",
                                  occurred_on=timezone.localdate())
    job.refresh_from_db()
    assert job.state == "cancelled"
    assert job.error_code == "manual_delivery"
    with pytest.raises(ValidationError):
        outbox.retry_dead(job.pk)
    assert not OutboxMessage.objects.filter(pk=job.pk, state="pending").exists()


def test_batch_notice_records_delivery_back_to_snapshot_date(local_cms):
    manager, client = account("batch-occasion", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = event_for(request, capacity=60)
    bulk_guests(event, 60)
    services.cancel_event(request, event.pk)
    batch = EventNoticeBatch.objects.get(anchor=event)
    snapshot = timezone.now() - timedelta(days=3)
    EventNoticeBatch.objects.filter(pk=batch.pk).update(created_at=snapshot)
    batches.schedule_due()
    batches.schedule_due()
    notice = ManualNotice.objects.filter(event=event, guest__isnull=False).first()
    assert notice.occasion_at == snapshot
    snapshot_date = timezone.localtime(snapshot).date()
    # A delivery on the snapshot date is recordable even though materialization is later.
    services.record_manual_notice(request, notice.pk, method="phone", note="Früh informiert",
                                  occurred_on=snapshot_date)
    notice.refresh_from_db()
    assert notice.state == "done" and notice.occurred_on == snapshot_date


def test_worker_materialization_is_marked_automatic_with_batch_actor(local_cms):
    manager, client = account("batch-auto", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = event_for(request, capacity=60)
    bulk_guests(event, 60)
    services.cancel_event(request, event.pk)
    batches.schedule_due()
    batches.schedule_due()
    audit = EventAudit.objects.filter(event=event, action="notice_created").first()
    assert audit.details.get("automatic") is True
    assert audit.actor == manager


def test_authorized_processing_records_the_actual_actor(local_cms):
    manager, client = account("batch-author", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = event_for(request, capacity=60)
    bulk_guests(event, 60)
    services.cancel_event(request, event.pk)
    batch = EventNoticeBatch.objects.get(anchor=event)
    batches.process_authorized(request, batch.pk)
    batches.process_authorized(request, batch.pk)
    audit = EventAudit.objects.filter(event=event, action="notice_created").first()
    assert audit.actor == manager
    assert audit.details.get("automatic") is not True


def test_snapshot_chunks_large_recipient_sets(local_cms):
    manager, client = account("batch-chunk", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = event_for(request, capacity=600)
    bulk_guests(event, 600)
    services.cancel_event(request, event.pk)
    batch = EventNoticeBatch.objects.get(anchor=event)
    assert batch.items.count() == 600
    assert list(batch.items.order_by("position").values_list("position", flat=True)[:3]) == [0, 1, 2]
    assert batch.items.order_by("position").last().position == 599


def test_manual_notices_query_growth_with_batches(local_cms):
    manager, client = account("batch-queries", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = event_for(request, capacity=60)
    bulk_guests(event, 1)
    with CaptureQueriesContext(connection) as small:
        assert client.get(reverse("events:manual_notices")).status_code == 200
    bulk_guests(event, 54)
    services.cancel_event(request, event.pk)
    with CaptureQueriesContext(connection) as large:
        assert client.get(reverse("events:manual_notices")).status_code == 200
    assert len(large) <= len(small) + 12, (len(small), len(large))
    assert len(large) <= 90


@pytest.mark.django_db(transaction=True)
def test_concurrent_batch_processing_has_no_duplicates(local_cms):
    manager, client = account("batch-race", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = event_for(request, capacity=60)
    bulk_guests(event, 60)
    services.cancel_event(request, event.pk)
    batch = EventNoticeBatch.objects.get(anchor=event)
    barrier = Barrier(2)

    def run():
        close_old_connections()
        try:
            barrier.wait(timeout=10)
            # The production worker entry holds RoleControl; each connection runs
            # its own transaction and skip-locked keyset step, so nothing duplicates.
            return batches.schedule_due()
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: run(), range(2)))
    assert sum(result["processed"] for result in results) == 60
    assert batch.items.filter(processed_at__isnull=True).count() == 0
    assert ManualNotice.objects.filter(event=event).count() == 60
    assert EventAudit.objects.filter(event=event, action="notice_created").count() == 60


def fill_queue():
    now = timezone.now()
    OutboxMessage.objects.bulk_create([
        OutboxMessage(dedup_key=f"fill-{i:04d}", payload_digest="x", kind="contact",
                      encrypted_payload="x", available_at=now, expires_at=now + timedelta(hours=1))
        for i in range(outbox.MAX_QUEUE)
    ])


def test_repeated_deferrals_rotate_after_recipient_becomes_manual(local_cms):
    manager, client = account("batch-rotate", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    names = ("first", "last")
    event = event_for(request, capacity=len(names))
    for name in names:
        user, member, member_client = create_profile(f"rotate-{name}")
        verify_email(user)
        services.register_self(request_for(user, member_client), event.pk)
    fill_queue()
    services.cancel_event(request, event.pk)
    batch = EventNoticeBatch.objects.get()
    for _ in names:
        assert batches._process_open(batch=batch, limit=1) == {"processed": 0, "deferred": 1}
    assert batch.items.filter(deferred_at__isnull=False).count() == len(names)
    user.is_active = False
    user.save(update_fields=["is_active"])
    assert batches._process_open(limit=1) == {"processed": 0, "deferred": 1}
    assert batches._process_open(limit=1) == {"processed": 1, "deferred": 0}
    assert ManualNotice.objects.get(registration__member=member).mail_event is None
    assert batch.items.filter(processed_at__isnull=True).count() == 1


def test_full_queue_preserves_confirmation_removal_and_fifo(local_cms):
    manager, client = account("batch-single", PermissionCode.EVENTS_MANAGE, PermissionCode.MEMBERS_READ)
    request = request_for(manager, client)
    event = event_for(request)
    first, first_member, _ = create_profile("full-first")
    waiting, next_member, waiting_client = create_profile("full-next")
    verify_email(first)
    verify_email(waiting)
    fill_queue()
    registered = services.confirm_member(request, event.pk, first_member.pk)
    assert registered.state == "confirmed"
    original = ManualNotice.objects.get(registration=registered, kind="confirmation", state="pending")
    assert original.mail_event is None
    assert services.register_self(request_for(waiting, waiting_client), event.pk).state == "waiting"
    services.cancel_member(request, event.pk, first_member.pk)
    original.refresh_from_db()
    assert original.state == "superseded"
    assert Registration.objects.get(member=first_member).state == "cancelled"
    assert Registration.objects.get(member=next_member).state == "confirmed"
    assert set(ManualNotice.objects.filter(state="pending", mail_event=None).values_list(
        "kind", "registration__member_id",
    )) == {("removal", first_member.pk), ("promotion", next_member.pk)}
    assert list(event.audit.filter(action="notice_created").order_by("pk").values_list(
        "details__kind", "member_id",
    )) == [("confirmation", first_member.pk), ("removal", first_member.pk), ("promotion", next_member.pk)]
    assert not OutboxMessage.objects.exclude(kind="contact").exists()


def test_cancel_small_recipient_set_survives_full_queue(local_cms):
    manager, client = account("cancel-queue", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = event_for(request, capacity=2)
    user, member, member_client = create_profile("cancel-queue-recipient")
    verify_email(user)
    services.register_self(request_for(user, member_client), event.pk)
    fill_queue()
    # A full queue must not roll back the cancellation for a small recipient set.
    services.cancel_event(request, event.pk)
    event.refresh_from_db()
    assert event.cancelled
    batch = EventNoticeBatch.objects.get(anchor=event)
    assert batch.occasion == "event_cancel"
    assert batch.items.count() == 1
    assert not OutboxMessage.objects.filter(kind="event_cancel").exists()
    # Free the queue; the worker materializes the durable snapshot exactly once.
    OutboxMessage.objects.filter(dedup_key__startswith="fill-").delete()
    assert batches.schedule_due() == {"processed": 1, "deferred": 0}
    assert OutboxMessage.objects.filter(kind="event_cancel").count() == 1
    assert ManualNotice.objects.filter(
        event=event, registration__member=member, mail_event__isnull=False,
    ).count() == 1


def test_small_change_snapshots_only_the_unqueued_remainder(local_cms):
    manager, client = account("partial-change", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    group = series.create_weekly(
        request, title="Vorher", start_date=timezone.localdate() + timedelta(days=14),
        start_time=time(10), end_time=time(11), audience="public", capacity=4, count=1,
    )
    event = group.occurrences.get()
    services.publish_event(request, event.pk)
    registrations = []
    for label in ("first", "second"):
        user, _, member_client = create_profile(f"partial-{label}")
        verify_email(user)
        registrations.append(services.register_self(request_for(user, member_client), event.pk))
    guest, = bulk_guests(event, 1)
    fill_queue()
    OutboxMessage.objects.get(dedup_key="fill-0000").delete()
    series.change_title(request, event.pk, scope="single", title="Nachher")
    assert ManualNotice.objects.get(kind="change").registration == registrations[0]
    batch = EventNoticeBatch.objects.get(occasion="event_change")
    assert list(batch.items.order_by("position").values_list("registration_id", "guest_id")) == [
        (registrations[1].pk, None), (None, guest.pk),
    ]
    assert batches.schedule_due() == {"processed": 1, "deferred": 1}
    OutboxMessage.objects.get(dedup_key="fill-0001").delete()
    assert batches.schedule_due() == {"processed": 1, "deferred": 0}
    assert batches.schedule_due() == {"processed": 0, "deferred": 0}
    assert OutboxMessage.objects.filter(kind="event_change").count() == len(registrations)
    assert ManualNotice.objects.filter(kind="change").count() == len(registrations) + 1


def test_change_batch_guest_items_superseded_after_cancel(local_cms):
    actor, client = account("batch-change-cancel", PermissionCode.EVENTS_MANAGE)
    request = request_for(actor, client)
    start = timezone.localdate() + timedelta(days=14)
    group = series.create_weekly(
        request, title="Vorher", start_date=start, start_time=time(10), end_time=time(11),
        audience="public", capacity=60, count=1,
    )
    row = group.occurrences.get()
    services.publish_event(request, row.pk)
    guests = bulk_guests(row, 55)
    series.change_title(request, row.pk, scope="single", title="Nachher")
    change_batch = EventNoticeBatch.objects.get(anchor=row, occasion="event_change")
    # Cancel before the change snapshot is materialized.
    services.cancel_event(request, row.pk)
    row.refresh_from_db()
    assert row.cancelled
    # Stale change guest items supersede instead of becoming change notices.
    assert batches._process_open(batch=change_batch.pk, limit=60) == {"processed": 55, "deferred": 0}
    assert change_batch.items.filter(notice__isnull=True).count() == len(guests)
    assert not ManualNotice.objects.filter(event=row, kind="change").exists()


def test_full_queue_does_not_starve_manual_guests_behind_many_mail_members(local_cms):
    manager, client = account("batch-starve", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    mail_count = 60
    event = event_for(request, capacity=120)
    for i in range(mail_count):
        user, member, member_client = create_profile(f"batch-starve-member-{i}")
        verify_email(user)
        services.register_self(request_for(user, member_client), event.pk)
    guests = bulk_guests(event, 60)
    services.cancel_event(request, event.pk)
    batch = EventNoticeBatch.objects.get(anchor=event)
    assert batch.items.count() == mail_count + len(guests)
    fill_queue()
    # Manual guests keep progressing across position boundaries; only mail defers.
    for _ in range(10):
        batches.schedule_due()
        if ManualNotice.objects.filter(event=event, guest__isnull=False).count() == len(guests):
            break
    assert ManualNotice.objects.filter(event=event, guest__isnull=False).count() == len(guests)
    assert not OutboxMessage.objects.filter(kind="event_cancel").exists()
    assert batch.items.filter(processed_at__isnull=True, guest__isnull=True).count() == mail_count
    # Free the queue and drain the 60 electronic members.
    OutboxMessage.objects.filter(dedup_key__startswith="fill-").delete()
    for _ in range(10):
        batches.schedule_due()
        if ManualNotice.objects.filter(event=event).count() == mail_count + len(guests):
            break
    assert OutboxMessage.objects.filter(kind="event_cancel").count() == mail_count
    assert ManualNotice.objects.filter(event=event).count() == mail_count + len(guests)


def test_full_queue_does_not_starve_manual_members(local_cms):
    manager, client = account("batch-starve-member", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = event_for(request, capacity=120)
    # 60 mail recipients register first (low positions).
    mail_count = 60
    for i in range(mail_count):
        user, member, member_client = create_profile(f"batch-starve-mail-{i}")
        verify_email(user)
        services.register_self(request_for(user, member_client), event.pk)
    # 60 members without a safe channel register later (high positions).
    manual_members = []
    for i in range(60):
        user, member, member_client = create_profile(f"batch-starve-manual-{i}")
        services.register_self(request_for(user, member_client), event.pk)
        manual_members.append(member)
    services.cancel_event(request, event.pk)
    batch = EventNoticeBatch.objects.get(anchor=event)
    assert batch.items.count() == mail_count + len(manual_members)
    fill_queue()
    # Manual members are still processed, never starved behind deferred mail.
    for _ in range(10):
        batches.schedule_due()
        if ManualNotice.objects.filter(
            event=event, registration__member__in=manual_members,
        ).count() == len(manual_members):
            break
    assert ManualNotice.objects.filter(event=event, registration__member__in=manual_members).count() == len(manual_members)
    assert not OutboxMessage.objects.filter(kind="event_cancel").exists()


def test_batch_list_scope_matches_process_authorization(local_cms):
    actor, client = account("batch-multiscope", PermissionCode.EVENTS_MANAGE)
    request = request_for(actor, client)
    start = timezone.localdate() + timedelta(days=14)
    group = series.create_weekly(
        request, title="Serie", start_date=start, start_time=time(10), end_time=time(11),
        audience="public", capacity=60, count=2,
    )
    rows = list(group.occurrences.order_by("series_position"))
    per_occurrence = 30
    for row in rows:
        services.publish_event(request, row.pk)
        bulk_guests(row, per_occurrence)
    series.cancel(request, rows[0].pk, scope="future")
    batch = EventNoticeBatch.objects.get()
    assert batch.items.count() == per_occurrence * len(rows)
    # A manager scoped to only the first event sees no actionable batch.
    scoped, scoped_client = account(
        "batch-multiscope-partial", PermissionCode.EVENTS_MANAGE, scope=("events", str(rows[0].pk)),
    )
    scoped_request = request_for(scoped, scoped_client)
    assert batches.pending_count(scoped_request) == 0
    assert not list(batches.open_batches(scoped_request))
    with pytest.raises(PermissionDenied):
        batches.process_authorized(scoped_request, batch.pk)
    # The globally-scoped creator sees and can process the whole batch.
    assert batches.pending_count(request) == per_occurrence * len(rows)
    assert list(batches.open_batches(request))


def test_restore_quarantine_blocks_batch_materialization_and_explicit_action(local_cms):
    manager, client = account("batch-restore", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = event_for(request, capacity=60)
    guests = bulk_guests(event, 60)
    services.cancel_event(request, event.pk)
    batch = EventNoticeBatch.objects.get(anchor=event)
    assert batch.items.filter(processed_at__isnull=True).count() == len(guests)
    # The restore gate blocks automatic AND explicit processing.
    outbox.quarantine_restored()
    assert outbox.restore_quarantine_active()
    assert batches.schedule_due() == {"processed": 0, "deferred": 0}
    assert batch.items.filter(processed_at__isnull=True).count() == len(guests)
    with pytest.raises(ValidationError):
        batches.process_authorized(request, batch.pk)
    # A controlled restart re-enables processing.
    outbox.clear_restore_quarantine(reviewed_at=RestoreQuarantine.objects.get().set_at.isoformat())
    assert not outbox.restore_quarantine_active()
    assert batches.schedule_due()["processed"] == batches.MAX_ITEMS_PER_RUN


def test_capacity_increase_survives_full_queue_with_manual_promotion(local_cms):
    manager, client = account("promote-queue", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = event_for(request, capacity=1)
    first, first_member, first_client = create_profile("promote-queue-first")
    verify_email(first)
    second, second_member, second_client = create_profile("promote-queue-second")
    verify_email(second)
    services.register_self(request_for(first, first_client), event.pk)
    services.register_self(request_for(second, second_client), event.pk)
    fill_queue()
    # Capacity increase promotes the waiting member; a full queue must not roll back.
    new_capacity = 2
    services.set_capacity(request, event.pk, new_capacity)
    event.refresh_from_db()
    assert event.capacity == new_capacity
    second_reg = Registration.objects.get(event=event, member=second_member)
    assert second_reg.state == "confirmed"
    # The promotion fell back to a manual delivery task (no misleading retry).
    assert not OutboxMessage.objects.filter(kind="event_promotion").exists()
    assert ManualNotice.objects.filter(
        event=event, registration=second_reg, kind="promotion",
    ).exists()
