"""The persistent interlock shared by all local mail producers and transports."""
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone

from accounts import role_admin

from .models import OutboxMessage, RestoreQuarantine


def fence_installed():
    """Reject partial upgrades or archives without the old-worker safeguard."""
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT EXISTS (
                SELECT FROM pg_trigger
                WHERE tgrelid = 'notifications_outboxmessage'::regclass
                AND tgname = 'notifications_mail_fence' AND tgenabled IN ('O', 'A')
                AND tgfoid = 'notifications_check_mail_gate()'::regprocedure
            )
        """)
        return cursor.fetchone() == (True,)


def restore_quarantine_active(*, lock=False):
    """Absence is unsafe, in particular immediately after an archive restore."""
    if not lock:
        return not RestoreQuarantine.objects.filter(pk=1, active=False).exists()
    if not connection.in_atomic_block:
        raise RuntimeError("The mail gate must be held until transaction end.")
    # Concurrent producers/senders may proceed together. Restore takes the
    # exclusive row lock *before* retiring jobs and waits for every holder.
    with connection.cursor() as cursor:
        cursor.execute("SELECT active FROM notifications_restorequarantine WHERE id = 1 FOR SHARE")
        return cursor.fetchone() != (False,)


def restore_generation():
    """Opaque persistente Restore-Kennung, die jeden Restore unabhängig vom Datenstand neu erzeugt."""
    return str(RestoreQuarantine.objects.filter(pk=1).values_list(
        "generation_token", flat=True,
    ).first() or "")


def _replayable():
    return OutboxMessage.objects.filter(
        Q(state__in=["pending", "sending"]) | Q(state="dead", error_code="connect"),
    )


@transaction.atomic
def quarantine_restored():
    if not role_admin.operations_enabled():
        raise ValidationError("Nur im aktivierten Betrieb zulässig.")
    # Fee retries and reissues already hold RoleControl when locking a job.
    # Drain them before taking the gate and retiring any replayable jobs.
    role_admin.lock_control()
    now = timezone.now()
    new_token = uuid4()
    gate = RestoreQuarantine.objects.select_for_update().filter(pk=1).first()
    if gate is None:
        RestoreQuarantine.objects.create(
            pk=1, active=True, set_at=now, generation=1, generation_token=new_token,
        )
    else:
        gate.active = True
        gate.set_at = now
        gate.generation += 1
        gate.generation_token = new_token
        gate.save(update_fields=["active", "set_at", "generation", "generation_token"])
    # Circular snapshot rows may have been materialized/sent after the backup
    # even though no outbox row exists in the restored database. Fail closed:
    # every still-unqueued row becomes visibly uncertain/restore_review and is
    # never materialized or delivered after a later quarantine release.
    from circulars.models import CircularRecipient

    CircularRecipient.objects.filter(
        queued_at__isnull=True, skipped_reason="", mail_state="", mail_event__isnull=True,
    ).update(mail_state="uncertain", mail_error="restore_review", updated_at=now)
    return _replayable().update(
        state="uncertain", error_code="restore_review", encrypted_payload="",
        lease_until=None, lease_token=None, updated_at=now,
    )


@transaction.atomic
def clear_restore_quarantine(*, reviewed_at=None):
    """Only a local operator can acknowledge this specific restore/upgrade."""
    from .mail import transport_ready

    if not role_admin.operations_enabled() or not transport_ready() or not fence_installed():
        raise ValidationError("Nur mit aktivem freigegebenem Mailtransport zulässig.")
    gate = RestoreQuarantine.objects.select_for_update().filter(pk=1, active=True).first()
    if not gate or not gate.set_at or reviewed_at != gate.set_at.isoformat():
        raise ValidationError("Aktuelle Restore-Sperre ausdrücklich bestätigen.")
    if _replayable().exists():
        raise ValidationError("Offene Mailaufträge vor dem Wiederanlauf prüfen und sperren.")
    gate.active = False
    gate.save(update_fields=["active"])
