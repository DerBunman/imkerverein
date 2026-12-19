from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from io import StringIO
from threading import Event
from unittest.mock import Mock, patch
from uuid import uuid4

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError, IntegrityError, close_old_connections, connection, transaction
from django.test import override_settings
from django.utils import timezone

from notifications import mail, outbox
from notifications.models import OutboxMessage, RestoreQuarantine

pytestmark = pytest.mark.django_db


@pytest.fixture
def queue(db, settings, mailoutbox):
    RestoreQuarantine.objects.get_or_create(pk=1, defaults={"active": False})
    settings.CONTACT_FORM_ENABLED = True
    settings.CONTACT_RECIPIENT = "kontakt@example.invalid"
    settings.DEFAULT_FROM_EMAIL = "dev@example.invalid"
    return mailoutbox


def data(**changes):
    return {"submission_id": uuid4(), "name": "Demo Biene", "email": "visitor@example.invalid",
            "subject": "Test", "message": "Synthetische vertrauliche Nachricht", **changes}


def due(job):
    OutboxMessage.objects.filter(pk=job.pk).update(available_at=timezone.now() - timedelta(seconds=1))


def test_encrypted_payload_dedup_rollback_and_success(queue):
    values = data()
    with pytest.raises(RuntimeError), transaction.atomic():
        outbox.enqueue_contact(values)
        raise RuntimeError("Rollback")
    assert not OutboxMessage.objects.exists()
    job = outbox.enqueue_contact(values)
    assert job.pk == outbox.enqueue_contact(values).pk
    with pytest.raises(ValidationError):
        outbox.enqueue_contact({**values, "message": "Andere Nachricht"})
    assert not queue
    assert "Demo Biene" not in job.encrypted_payload
    assert "visitor@example.invalid" not in job.encrypted_payload
    assert outbox.decode(job)["context"]["message"] == values["message"]
    assert outbox.run_batch() == {"sent": 1}
    job.refresh_from_db()
    assert job.state == "sent" and job.encrypted_payload == ""
    assert job.lease_token is None and job.lease_until is None
    assert outbox.run_batch() == {}
    assert len(queue) == 1
    assert outbox.enqueue_contact(values).pk == job.pk
    assert OutboxMessage.objects.count() == 1


def test_pre_send_retry_backoff_dead_letter_and_manual_retry(queue):
    job = outbox.enqueue_contact(data())
    backend = Mock()
    backend.open.side_effect = OSError("private SMTP response")
    with patch("notifications.outbox.get_connection", return_value=backend):
        for attempt in range(1, outbox.MAX_ATTEMPTS + 1):
            result = outbox.run_batch()
            job.refresh_from_db()
            assert job.attempts == attempt
            if attempt < outbox.MAX_ATTEMPTS:
                assert result == {"pending": 1}
                assert job.available_at > timezone.now()
                assert outbox.run_batch() == {}
                due(job)
            else:
                assert result == {"dead": 1}
    backend.send_messages.assert_not_called()
    assert job.error_code == "connect" and job.encrypted_payload
    assert "private SMTP response" not in job.error_code
    outbox.retry_dead(job.pk)
    job.refresh_from_db()
    assert job.state == "pending" and job.attempts == 0 and job.manual_retries == 1
    assert outbox.run_batch() == {"sent": 1}
    with pytest.raises(ValidationError):
        outbox.retry_dead(job.pk)
    assert len(queue) == 1


def test_ambiguous_send_and_crashed_worker_are_not_retried(queue):
    first = outbox.enqueue_contact(data())
    backend = Mock()
    backend.send_messages.side_effect = OSError("connection lost after DATA")
    with patch("notifications.outbox.get_connection", return_value=backend):
        assert outbox.run_batch() == {"uncertain": 1}
    first.refresh_from_db()
    assert first.state == "uncertain" and first.error_code == "send_unknown"
    assert first.encrypted_payload == ""
    with pytest.raises(ValidationError):
        outbox.retry_dead(first.pk)
    second = outbox.enqueue_contact(data())
    claimed = outbox.claim()
    assert claimed.pk == second.pk
    assert outbox.claim() is None
    OutboxMessage.objects.filter(pk=second.pk).update(lease_until=timezone.now() - timedelta(seconds=1))
    outbox.maintain()
    assert outbox.finish(claimed, "sent") == "uncertain"
    second.refresh_from_db()
    assert second.state == "uncertain" and second.error_code == "lease_expired"
    assert second.encrypted_payload == ""
    assert outbox.run_batch() == {}
    assert not queue


def test_expiry_changed_configuration_and_queue_cap(queue):
    first = outbox.enqueue_contact(data())
    second = outbox.enqueue_contact(data())
    OutboxMessage.objects.filter(pk=first.pk).update(expires_at=timezone.now() - timedelta(seconds=1))
    with override_settings(CONTACT_RECIPIENT="other@example.invalid"):
        assert outbox.run_batch() == {"cancelled": 1}
    first.refresh_from_db()
    second.refresh_from_db()
    assert first.state == "expired" and second.state == "cancelled"
    assert first.encrypted_payload == second.encrypted_payload == ""
    with patch("notifications.outbox.MAX_QUEUE", 1):
        outbox.enqueue_contact(data())
        with pytest.raises(ValidationError):
            outbox.enqueue_contact(data())
    assert not queue


def test_batch_bound_status_and_transport_guard(queue):
    for _ in range(outbox.MAX_BATCH + 1):
        outbox.enqueue_contact(data())
    assert outbox.run_batch() == {"sent": outbox.MAX_BATCH}
    status = StringIO()
    call_command("mail_outbox", "--status", stdout=status)
    assert "pending: 1" in status.getvalue()
    assert "visitor@example.invalid" not in status.getvalue()
    with override_settings(CONTACT_FORM_TEST_MODE=False), pytest.raises(CommandError):
        call_command("mail_outbox")
    assert outbox.run_batch() == {"sent": 1}
    assert len(queue) == outbox.MAX_BATCH + 1


def test_scheduled_mode_is_quiet_when_idle_or_disabled(queue):
    stdout = StringIO()
    call_command("mail_outbox", "--scheduled", stdout=stdout)
    assert stdout.getvalue() == ""
    job = outbox.enqueue_contact(data())
    with override_settings(CONTACT_FORM_TEST_MODE=False):
        call_command("mail_outbox", "--scheduled", stdout=stdout)
    job.refresh_from_db()
    assert job.state == "pending" and not queue
    call_command("mail_outbox", "--scheduled", stdout=stdout)
    assert "sent=1" in stdout.getvalue()
    assert len(queue) == 1


def test_local_restore_quarantines_old_mail(queue):
    pending = outbox.enqueue_contact(data())
    sending = outbox.claim()
    assert sending.pk == pending.pk
    other = outbox.enqueue_contact(data())
    with pytest.raises(CommandError):
        call_command("mail_outbox", "--quarantine-restored")
    with patch("accounts.role_admin.local_enabled", return_value=True):
        call_command("mail_outbox", "--quarantine-restored", stdout=StringIO())
    for job in (pending, other):
        job.refresh_from_db()
        assert job.state == "uncertain" and job.error_code == "restore_review"
        assert not job.encrypted_payload and job.lease_token is None
    assert outbox.run_batch() == {} and not queue


def test_restore_quarantine_gate_and_controlled_restart(queue):
    assert not outbox.restore_quarantine_active()
    with patch("accounts.role_admin.local_enabled", return_value=True):
        call_command("mail_outbox", "--quarantine-restored", stdout=StringIO())
    assert outbox.restore_quarantine_active()
    # Clearing requires the isolated local guard.
    with pytest.raises(CommandError):
        call_command("mail_outbox", "--clear-restore-quarantine")
    with patch("accounts.role_admin.local_enabled", return_value=True):
        with pytest.raises(CommandError):
            call_command("mail_outbox", "--clear-restore-quarantine")
        stamp = RestoreQuarantine.objects.get().set_at.isoformat()
        call_command("mail_outbox", "--quarantine-restored", stdout=StringIO())
        with pytest.raises(CommandError):
            call_command("mail_outbox", "--clear-restore-quarantine", "--confirm-reviewed", stamp)
        stamp = RestoreQuarantine.objects.get().set_at.isoformat()
        call_command("mail_outbox", "--clear-restore-quarantine", "--confirm-reviewed", stamp,
                     stdout=StringIO())
    assert not outbox.restore_quarantine_active()


def test_restore_blocks_direct_transport_legacy_writers_and_missing_gate(queue, local_cms):
    job = outbox.enqueue_contact(data())
    claimed = outbox.claim()
    outbox.quarantine_restored()
    assert outbox.process(claimed) == "uncertain"
    assert not mail.deliver("invitation", ["demo@example.invalid"], {"path": "/test/"})
    with pytest.raises(ValidationError):
        outbox.enqueue_contact(data())
    with pytest.raises(CommandError):
        call_command("mail_outbox")
    # These direct writes use the same schema as a worker predating the gate.
    # Its Python code need not know anything about RestoreQuarantine.
    for missing in (False, True):
        if missing:
            RestoreQuarantine.objects.all().delete()
        assert outbox.restore_quarantine_active()
        with pytest.raises(IntegrityError, match="Mail delivery suspended"), transaction.atomic():
            OutboxMessage.objects.create(
                kind="contact", dedup_key="old-worker", payload_digest="x", encrypted_payload="x",
                available_at=timezone.now(), expires_at=timezone.now() + timedelta(hours=1),
            )
        with pytest.raises(IntegrityError, match="Mail delivery suspended"), transaction.atomic():
            OutboxMessage.objects.filter(pk=job.pk).update(
                state="sending", lease_until=timezone.now() + outbox.LEASE, lease_token=uuid4(),
            )
    assert not queue


def test_upgrade_with_pending_work_cannot_be_cleared_by_acknowledgement(queue, local_cms):
    job = outbox.enqueue_contact(data())
    stamp = timezone.now()
    RestoreQuarantine.objects.update(active=True, set_at=stamp)
    with pytest.raises(ValidationError):
        outbox.clear_restore_quarantine(reviewed_at=stamp.isoformat())
    assert outbox.claim() is None
    with pytest.raises(CommandError):
        call_command("mail_outbox", "--clear-restore-quarantine", "--confirm-reviewed", stamp.isoformat())
    job.refresh_from_db()
    assert job.state == "pending" and job.encrypted_payload
    assert outbox.restore_quarantine_active()
    assert not queue


def test_restart_requires_complete_mail_fence(queue, local_cms):
    outbox.quarantine_restored()
    stamp = RestoreQuarantine.objects.get().set_at.isoformat()
    status = StringIO()
    call_command("mail_outbox", "--restore-state", stdout=status)
    assert status.getvalue().strip() == "blocked"
    # Rename only in this rolled-back test transaction; protection stays active.
    with connection.cursor() as cursor:
        cursor.execute("""
            ALTER TRIGGER notifications_mail_fence ON notifications_outboxmessage
            RENAME TO unexpected_trigger
        """)
    with pytest.raises(CommandError):
        call_command("mail_outbox", "--restore-state")
    with pytest.raises(CommandError):
        call_command("mail_outbox", "--clear-restore-quarantine", "--confirm-reviewed", stamp)
    assert outbox.restore_quarantine_active()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("stage", ["insert", "transport"])
def test_restore_lock_held_through_insert_and_submission(queue, local_cms, stage):
    reached = Event()
    proceed = Event()

    def pause():
        reached.set()
        assert proceed.wait(10)

    def before_insert(execute, sql, params, many, context):
        if sql.startswith('INSERT INTO "notifications_outboxmessage"'):
            pause()
        return execute(sql, params, many, context)

    def send(messages):
        pause()
        return len(messages)

    def worker():
        close_old_connections()
        try:
            if stage == "insert":
                with connection.execute_wrapper(before_insert):
                    return outbox.enqueue_contact(data()).pk
            backend = Mock()
            backend.send_messages.side_effect = send
            with patch("notifications.outbox.get_connection", return_value=backend):
                return outbox.process(outbox.claim())
        finally:
            close_old_connections()

    if stage == "transport":
        outbox.enqueue_contact(data())
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(worker)
        try:
            assert reached.wait(10)
            # Independent PostgreSQL connection: a restore cannot overtake the
            # in-flight insert or the final transport call.
            with pytest.raises(DatabaseError) as error, transaction.atomic():
                RestoreQuarantine.objects.select_for_update(nowait=True).get(pk=1)
            assert error.value.__cause__.sqlstate == "55P03"
        finally:
            proceed.set()
        result = future.result(timeout=10)
    outbox.quarantine_restored()
    job = OutboxMessage.objects.get()
    if stage == "insert":
        assert result == job.pk and job.state == "uncertain"
    else:
        assert result == job.state == "sent"
    assert not job.encrypted_payload
