"""Durable, bounded local mail queue with conservative SMTP retry semantics."""
import base64
import json
from contextlib import nullcontext, suppress
from datetime import timedelta
from smtplib import SMTPException
from time import monotonic
from uuid import uuid4

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.mail import get_connection
from django.db import connection, transaction
from django.db.models import Count, Q
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.views.decorators.debug import sensitive_variables

from . import contact_settings, mail
from .models import OutboxMessage
from .quarantine import (
    clear_restore_quarantine as clear_restore_quarantine,
)
from .quarantine import (
    quarantine_restored as quarantine_restored,
)
from .quarantine import (
    restore_generation as restore_generation,
)
from .quarantine import restore_quarantine_active

MAX_ATTEMPTS = 4
MAX_BATCH = 5
MAX_SECONDS = 20
MAX_QUEUE = 500
MAX_PAYLOAD = 32768
LEASE = timedelta(minutes=2)
LIFETIME = timedelta(hours=24)
RETENTION = timedelta(days=30)
BACKOFF = (60, 300, 1800)
ENQUEUE_LOCK = 18470001
TERMINAL = ("sent", "dead", "uncertain", "cancelled", "expired")
PREFERENCE_REVOKED = "preference_revoked"


class QueueFull(ValidationError):
    """The durable mail queue is at capacity.

    Distinct from a configuration/recipient problem so callers can defer the
    obligation (batch snapshot) instead of misreporting a transport error.
    """


def lock_enqueue():
    """Take the same transaction locks for every queue producer."""
    if restore_quarantine_active(lock=True):
        raise ValidationError("Mailversand nach Wiederherstellung gesperrt.")
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [ENQUEUE_LOCK])


def cipher():
    return MultiFernet([
        Fernet(base64.urlsafe_b64encode(
            salted_hmac("imkerverein.outbox.fernet.v1", "mail", secret=key, algorithm="sha256").digest()
        ))
        for key in [settings.SECRET_KEY, *settings.SECRET_KEY_FALLBACKS]
    ])


def digest(value, domain):
    return salted_hmac("imkerverein.outbox." + domain, value, algorithm="sha256").hexdigest()


@sensitive_variables()
def encode(payload):
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    if len(raw) > MAX_PAYLOAD:
        raise ValidationError("Nachricht zu groß.")
    return cipher().encrypt(raw).decode("ascii")


@sensitive_variables()
def decode(job):
    if len(job.encrypted_payload) > 2 * MAX_PAYLOAD:
        raise ValidationError("Ungültiger Mailauftrag.")
    payload = json.loads(cipher().decrypt(job.encrypted_payload.encode("ascii")))
    if not isinstance(payload, dict) or payload["event"] != str(job.pk) or payload["kind"] != job.kind:
        raise ValidationError("Ungültiger Mailauftrag.")
    return payload


@transaction.atomic
def enqueue_contact(data):
    """Deduplicate one explicit form submission; never send inside this transaction."""
    if not contact_settings.available():
        raise ValidationError("Kontaktformular nicht verfügbar.")
    config = contact_settings.current()
    if not config.enabled or not contact_settings.valid(config):
        raise ValidationError("Kontaktformular nicht verfügbar.")
    context = {key: data[key] for key in ("name", "email", "subject", "message")}
    mail.message_for("contact", config.recipients, context, reply_to=[context["email"]])
    key = digest(str(data["submission_id"]), "contact.event")
    contents = digest(json.dumps(context, ensure_ascii=False, sort_keys=True), "contact.contents")
    lock_enqueue()
    previous = OutboxMessage.objects.filter(dedup_key=key).first()
    if previous:
        if not constant_time_compare(previous.payload_digest, contents):
            raise ValidationError("Anfrage wurde bereits verwendet. Bitte Formular neu laden.")
        return previous
    if OutboxMessage.objects.exclude(encrypted_payload="").count() >= MAX_QUEUE:
        raise ValidationError("Mailwarteschlange ausgelastet.")
    event = uuid4()
    payload = {
        "event": str(event), "kind": "contact", "recipients": config.recipients,
        "context": context, "reply_to": [context["email"]], "revision": config.revision,
    }
    now = timezone.now()
    return OutboxMessage.objects.create(
        id=event, dedup_key=key, payload_digest=contents, kind="contact",
        encrypted_payload=encode(payload), available_at=now, expires_at=now + LIFETIME,
    )


@sensitive_variables()
@transaction.atomic
def enqueue_application(application, token, *, replace_previous=False):
    """Persist only the current application verification, not an account invitation."""
    from members import applications

    path = reverse("member_applications:link", kwargs={"token": token})
    context = {"path": path}
    recipients = [application.email]
    now = timezone.now()
    event = uuid4()
    payload = {
        "event": str(event), "kind": "application", "application_id": str(application.pk),
        "recipients": recipients, "context": context, "reply_to": [],
    }
    if not applications.delivery_allowed(payload):
        raise ValidationError("Antragsbestätigung nicht mehr verfügbar.")
    mail.message_for("application", recipients, context)
    key = digest(str(application.pk), "application.event")
    contents = digest(str(application.token_digest), "application.contents")
    lock_enqueue()
    previous = OutboxMessage.objects.select_for_update().filter(dedup_key=key).first()
    if previous:
        if not replace_previous:
            if not constant_time_compare(previous.payload_digest, contents):
                raise ValidationError("Antragsereignis bereits vergeben.")
            return previous
        if previous.state == "sending" or (previous.state == "pending" and previous.expires_at > now):
            raise ValidationError("Ein Versandauftrag läuft bereits.")
        # Keep terminal metadata, never replay a previous token or ambiguous SMTP attempt.
        previous.dedup_key = digest(str(previous.pk), "application.history")
        previous.encrypted_payload = ""
        if previous.state == "pending":
            previous.state = "expired"
            previous.error_code = "expired"
        previous.save(update_fields=["dedup_key", "encrypted_payload", "state", "error_code", "updated_at"])
    if OutboxMessage.objects.exclude(encrypted_payload="").count() >= MAX_QUEUE:
        raise ValidationError("Mailwarteschlange ausgelastet.")
    return OutboxMessage.objects.create(
        id=event, dedup_key=key, payload_digest=contents, kind="application",
        encrypted_payload=encode(payload), available_at=now, expires_at=application.expires_at,
    )


@sensitive_variables()
@transaction.atomic
def enqueue_member_mail(member, *, kind, invitation=None, token=None):
    from members import member_invites

    if kind not in {"invitation", "reminder"} or (kind == "invitation" and invitation is None):
        raise ValidationError("Ungültiger Mailauftrag.")
    event = uuid4()
    path = reverse("accounts:invitation_link", kwargs={"token": token}) if invitation else reverse("accounts:login")
    context = {"path": path}
    payload = {
        "event": str(event), "kind": kind, "member_id": str(member.pk),
        "recipients": [member.contact_email.strip().lower()], "context": context, "reply_to": [],
    }
    if invitation:
        payload["invitation_id"] = invitation.pk
    if not member_invites.delivery_allowed(payload):
        raise ValidationError("Mitgliedereinladung nicht mehr verfügbar.")
    mail.message_for(kind, payload["recipients"], context)
    lock_enqueue()
    if OutboxMessage.objects.exclude(encrypted_payload="").count() >= MAX_QUEUE:
        raise ValidationError("Mailwarteschlange ausgelastet.")
    now = timezone.now()
    key = digest(str(invitation.pk if invitation else event), kind + ".event")
    contents = digest(str(invitation.token_digest if invitation else member.pk), kind + ".contents")
    return OutboxMessage.objects.create(
        id=event, dedup_key=key, payload_digest=contents, kind=kind,
        encrypted_payload=encode(payload), available_at=now,
        expires_at=invitation.expires_at if invitation else now + LIFETIME,
    )


@sensitive_variables()
@transaction.atomic
def enqueue_email_change(change, *, token=None, old_email=None):
    """One verification or old-address notice, atomically with the domain change."""
    from members import email_changes

    kind = "email_change_notice" if old_email is not None else "email_change"
    path = reverse("accounts:login") if old_email is not None else reverse(
        "accounts:email_change_link", kwargs={"token": token},
    )
    event = uuid4()
    payload = {
        "event": str(event), "kind": kind, "change_id": change.pk,
        "recipients": [old_email if old_email is not None else change.new_email],
        "context": {"path": path}, "reply_to": [],
    }
    if not email_changes.delivery_allowed(payload):
        raise ValidationError("E-Mail-Änderung nicht mehr verfügbar.")
    mail.message_for(kind, payload["recipients"], payload["context"])
    lock_enqueue()
    if OutboxMessage.objects.exclude(encrypted_payload="").count() >= MAX_QUEUE:
        raise ValidationError("Mailwarteschlange ausgelastet.")
    now = timezone.now()
    return OutboxMessage.objects.create(
        id=event, dedup_key=digest(str(change.pk), kind + ".event"),
        payload_digest=digest(str(change.pk), kind + ".contents"), kind=kind,
        encrypted_payload=encode(payload), available_at=now,
        expires_at=now + LIFETIME if old_email is not None else change.expires_at,
    )


@sensitive_variables()
@transaction.atomic
def enqueue_colony_reminder(member, year, phase, context):
    from members import colony_reminders

    event = uuid4()
    payload = {
        "event": str(event), "kind": "colony_reminder", "member_id": str(member.pk),
        "year": year.pk, "phase": phase, "recipients": [member.contact_email.strip().lower()],
        "context": context, "reply_to": [],
    }
    if not colony_reminders.delivery_allowed(payload):
        raise ValidationError("Völkererinnerung nicht mehr verfügbar.")
    mail.message_for("colony_reminder", payload["recipients"], context)
    lock_enqueue()
    key = digest(f"{member.pk}:{year.pk}:{phase}", "colony.event")
    previous = OutboxMessage.objects.filter(dedup_key=key).first()
    if previous:
        return previous
    if OutboxMessage.objects.exclude(encrypted_payload="").count() >= MAX_QUEUE:
        raise ValidationError("Mailwarteschlange ausgelastet.")
    now = timezone.now()
    return OutboxMessage.objects.create(
        id=event, dedup_key=key, payload_digest=digest(key, "colony.contents"), kind="colony_reminder",
        encrypted_payload=encode(payload), available_at=now, expires_at=now + LIFETIME,
    )


def _fee_delivery_allowed(job, payload):
    if job.kind == "fee_reminder":
        from fees import reminders

        return reminders.delivery_allowed(payload)
    from fees import notices

    return notices.delivery_allowed(payload)


_MEMBER_DELIVERY_KINDS = frozenset({
    "colony_reminder", "application", "email_change", "email_change_notice",
    "invitation", "reminder",
})


def _member_delivery_allowed(kind, payload):
    from members import applications, colony_reminders, email_changes, member_invites

    if kind == "colony_reminder":
        return colony_reminders.delivery_allowed(payload)
    if kind == "application":
        return applications.delivery_allowed(payload)
    if kind in {"email_change", "email_change_notice"}:
        return email_changes.delivery_allowed(payload)
    if kind in {"invitation", "reminder"}:
        return member_invites.delivery_allowed(payload)
    return False


def _revoked_event_job(job):
    return job.error_code == PREFERENCE_REVOKED or (
        job.kind == "event_reminder"
        and OutboxMessage.objects.filter(
            pk=job.pk, state="sending", error_code=PREFERENCE_REVOKED,
        ).exists()
    )


def _other_delivery_allowed(job, payload):
    from circulars import notifications as circular_notifications
    from equipment import notifications as equipment_notifications
    from fulfillment import notifications as fulfillment_notifications

    if job.kind == "contact":
        config = contact_settings.current()
        return (
            contact_settings.available() and config.revision == payload["revision"]
            and config.recipients == payload["recipients"]
        )
    if job.kind in equipment_notifications.MAIL_KINDS:
        return (payload["event"] == str(job.pk) and payload["kind"] == job.kind
                and equipment_notifications.delivery_allowed(payload))
    if job.kind == circular_notifications.MAIL_KIND:
        return (payload.get("event") == str(job.pk) and payload.get("kind") == job.kind
                and circular_notifications.delivery_allowed(payload))
    if job.kind in fulfillment_notifications.MAIL_KINDS:
        return (payload.get("event") == str(job.pk) and payload.get("kind") == job.kind
                and fulfillment_notifications.delivery_allowed(payload))
    return False


@sensitive_variables()
def delivery_allowed(job, payload):
    from events import notifications as event_notifications

    if _revoked_event_job(job):
        return False
    if job.kind in event_notifications.EVENT_KINDS:
        return event_notifications.delivery_allowed(payload)
    if job.kind in {"fee_reminder", "assessment", "annual_decision"}:
        return _fee_delivery_allowed(job, payload)
    if job.kind in _MEMBER_DELIVERY_KINDS:
        return _member_delivery_allowed(job.kind, payload)
    return _other_delivery_allowed(job, payload)


@transaction.atomic
def maintain():
    """Recover abandoned leases without resending and expire bounded old payloads."""
    now = timezone.now()
    abandoned = list(OutboxMessage.objects.select_for_update(skip_locked=True).filter(
        state="sending", lease_until__lte=now,
    ).order_by("lease_until", "pk").values_list("pk", flat=True)[:50])
    OutboxMessage.objects.filter(pk__in=abandoned).update(
        state="uncertain", lease_until=None, lease_token=None, encrypted_payload="",
        error_code="lease_expired", updated_at=now,
    )
    expired = list(OutboxMessage.objects.select_for_update(skip_locked=True).filter(
        Q(state="pending") | Q(state="dead", error_code="connect"),
        expires_at__lte=now,
    ).order_by("expires_at", "pk").values_list("pk", flat=True)[:50])
    OutboxMessage.objects.filter(pk__in=expired).update(
        state="expired", encrypted_payload="", error_code="expired", updated_at=now,
    )
    old = list(OutboxMessage.objects.select_for_update(skip_locked=True).filter(
        state__in=TERMINAL, encrypted_payload="", updated_at__lt=now - RETENTION,
    ).order_by("updated_at", "pk").values_list("pk", flat=True)[:50])
    from events import notifications as event_notifications
    from fees import notices, reminders

    event_notifications.retain_terminal_history(old)
    notices.retain_terminal_history(old)
    reminders.retain_terminal_history(old)
    from circulars import notifications as circular_notifications
    from equipment import notifications as equipment_notifications

    circular_notifications.retain_terminal_history(old)
    equipment_notifications.retain_terminal_history(old)
    from fulfillment import notifications as fulfillment_notifications

    fulfillment_notifications.retain_terminal_history(old)
    OutboxMessage.objects.filter(pk__in=old).delete()


@transaction.atomic
def claim():
    if restore_quarantine_active(lock=True):
        return None
    now = timezone.now()
    job = OutboxMessage.objects.select_for_update(skip_locked=True).filter(
        state="pending", available_at__lte=now, expires_at__gt=now, attempts__lt=MAX_ATTEMPTS,
    ).exclude(error_code=PREFERENCE_REVOKED).order_by("available_at", "pk").first()
    if job is None:
        return None
    job.state = "sending"
    job.attempts += 1
    job.lease_until = now + LEASE
    job.lease_token = uuid4()
    job.save(update_fields=["state", "attempts", "lease_until", "lease_token", "updated_at"])
    return job


def finish(job, state, code="", *, keep_payload=False, available_at=None):
    """Fence stale workers: an expired or replaced lease cannot overwrite another result."""
    changes = {
        "state": state, "error_code": code,
        "updated_at": timezone.now(),
    }
    if not keep_payload:
        changes["encrypted_payload"] = ""
    if available_at is not None:
        changes["available_at"] = available_at
    changed = OutboxMessage.objects.filter(
        pk=job.pk, state="sending", lease_token=job.lease_token, lease_until__gt=timezone.now(),
    ).update(lease_until=None, lease_token=None, **changes)
    return state if changed else "uncertain"


@transaction.atomic
def connection_failure(job):
    """Retry a pre-send connect failure unless the job was revoked meanwhile.

    The row lock makes the revocation check and retry transition atomic: an
    opt-out can never be overwritten with pending/dead or a re-armed payload.
    A failed ``open()`` proves that no SMTP submission occurred, so a revoked
    job is cancelled rather than reported as an ambiguous delivery.
    """
    now = timezone.now()
    current = OutboxMessage.objects.select_for_update().filter(
        pk=job.pk, state="sending", lease_token=job.lease_token,
    ).only("pk", "kind", "attempts", "error_code").first()
    if current is None:
        return "uncertain"
    if current.error_code == PREFERENCE_REVOKED:
        if current.kind == "event_reminder":
            from events import reminders as event_reminders

            event_reminders.supersede_manual_for_job(job.pk)
        OutboxMessage.objects.filter(
            pk=job.pk, state="sending", lease_token=job.lease_token,
        ).update(
            state="cancelled", error_code=PREFERENCE_REVOKED, encrypted_payload="",
            lease_until=None, lease_token=None, updated_at=now,
        )
        return "cancelled"
    if current.attempts >= MAX_ATTEMPTS:
        return finish(job, "dead", "connect", keep_payload=True)
    return finish(job, "pending", "connect", keep_payload=True,
                  available_at=now + timedelta(seconds=BACKOFF[current.attempts - 1]))


def lease_valid(job):
    return OutboxMessage.objects.filter(
        pk=job.pk, state="sending", lease_token=job.lease_token, lease_until__gt=timezone.now(),
    ).exists()


def _cancel_revoked(job):
    if job.kind == "event_reminder":
        from events import reminders as event_reminders

        event_reminders.supersede_manual_for_job(job.pk)
    return finish(job, "cancelled", PREFERENCE_REVOKED)


def _defer_transport(job):
    now = timezone.now()
    updated = OutboxMessage.objects.filter(
        pk=job.pk, state="sending", lease_token=job.lease_token, lease_until__gt=now,
    ).exclude(error_code=PREFERENCE_REVOKED).update(
        state="pending", attempts=job.attempts - 1, lease_until=None, lease_token=None,
        error_code="transport_disabled", available_at=now + timedelta(minutes=5),
        updated_at=now,
    )
    if updated:
        return "pending"
    current = OutboxMessage.objects.filter(
        pk=job.pk, state="sending", lease_token=job.lease_token, lease_until__gt=now,
    ).values("error_code").first()
    if current and current["error_code"] == PREFERENCE_REVOKED:
        return _cancel_revoked(job)
    return "uncertain"


def _cancel_unavailable(job):
    from equipment import notifications as equipment_notifications
    from events import notifications as event_notifications
    from fulfillment import notifications as fulfillment_notifications

    if job.kind in event_notifications.EVENT_KINDS:
        revoked = job.error_code == PREFERENCE_REVOKED or OutboxMessage.objects.filter(
            pk=job.pk, error_code=PREFERENCE_REVOKED,
        ).exists()
        if revoked:
            return _cancel_revoked(job)
        if job.kind == "event_reminder":
            from events import reminders as event_reminders

            event_reminders.supersede_manual_for_job(job.pk)
        code = "event_unavailable"
    elif job.kind in {"assessment", "annual_decision", "fee_reminder"}:
        code = "assessment_unavailable"
    elif job.kind == "colony_reminder":
        code = "colony_unavailable"
    elif job.kind in equipment_notifications.LOAN_MAIL_KINDS:
        code = "loan_unavailable"
    elif job.kind in equipment_notifications.RESERVATION_MAIL_KINDS:
        code = "reservation_unavailable"
    elif job.kind == "circular":
        code = "circular_unavailable"
    elif job.kind in fulfillment_notifications.MAIL_KINDS:
        code = "order_unavailable"
    else:
        code = "configuration_changed" if job.kind == "contact" else (
            "application_unavailable" if job.kind == "application" else
            ("email_change_unavailable" if job.kind.startswith("email_change") else "invitation_unavailable")
        )
    return finish(job, "cancelled", code)



def _delivery_guard(job, payload):
    if job.kind == "fee_reminder":
        from fees import reminders

        return reminders.delivery_guard(payload)
    if job.kind == "circular":
        from circulars import notifications as circular_notifications

        return circular_notifications.delivery_guard()
    if job.kind == "order_pickup_ready":
        from fulfillment import notifications as fulfillment_notifications

        return fulfillment_notifications.delivery_guard()
    from equipment import notifications as equipment_notifications
    from events import notifications as event_notifications

    if job.kind in event_notifications.EVENT_KINDS:
        return event_notifications.delivery_guard()
    if job.kind in equipment_notifications.MAIL_KINDS:
        return equipment_notifications.delivery_guard()
    return nullcontext()


@sensitive_variables()
def _deliver(job, payload, message):
    # Opening the transport cannot submit a message. Only these failures can
    # safely be retried automatically. Any failure after entering send_messages
    # is ambiguous, including a disconnect after SMTP DATA.
    backend = get_connection(fail_silently=False)
    try:
        try:
            backend.open()
        except (OSError, SMTPException):
            return connection_failure(job)
        with _delivery_guard(job, payload), transaction.atomic():
            if restore_quarantine_active(lock=True) or not lease_valid(job):
                return "uncertain"
            if job.expires_at <= timezone.now():
                return finish(job, "expired", "expired")
            if not delivery_allowed(job, payload):
                return _cancel_unavailable(job)
            try:
                accepted = backend.send_messages([message])
            except (OSError, SMTPException, ValueError):
                return finish(job, "uncertain", "send_unknown")
            return finish(job, "sent") if accepted == 1 else finish(job, "uncertain", "send_unknown")
    finally:
        # A failure on QUIT must not trigger resending an accepted message.
        with suppress(OSError, SMTPException):
            backend.close()


def _process_ready(job):
    try:
        payload = decode(job)
        if not delivery_allowed(job, payload):
            return _cancel_unavailable(job)
        message = mail.message_for(
            job.kind, payload["recipients"], payload["context"], reply_to=payload["reply_to"],
        )
    except (InvalidToken, ValueError, TypeError, KeyError, ValidationError):
        return finish(job, "dead", "invalid_payload")
    if job.expires_at <= timezone.now():
        return finish(job, "expired", "expired")
    return _deliver(job, payload, message)


@sensitive_variables()
def process(job):
    current = OutboxMessage.objects.filter(
        pk=job.pk, state="sending", lease_token=job.lease_token,
        lease_until__gt=timezone.now(),
    ).values("error_code").first()
    if restore_quarantine_active() or current is None:
        return "uncertain"
    if current["error_code"] == PREFERENCE_REVOKED:
        return _cancel_revoked(job)
    if not mail.transport_ready():
        # No SMTP attempt; make the claim eligible again without spending a retry.
        return _defer_transport(job)
    return _process_ready(job)


def run_batch():
    if restore_quarantine_active():
        return {}
    if not mail.transport_ready():
        raise ValidationError("Mailtransport nicht freigegeben.")
    maintain()
    from members import applications

    applications.purge_unverified()
    counts = {}
    deadline = monotonic() + MAX_SECONDS
    for _ in range(MAX_BATCH):
        if monotonic() >= deadline:
            break
        job = claim()
        if job is None:
            break
        result = process(job)
        counts[result] = counts.get(result, 0) + 1
    return counts


@transaction.atomic
def retry_dead(event):
    """One explicit retry of known pre-send failures; never retry uncertain delivery."""
    if not mail.transport_ready() or restore_quarantine_active(lock=True):
        raise ValidationError("Mailtransport nicht freigegeben.")
    job = OutboxMessage.objects.select_for_update().filter(
        pk=event, state="dead", error_code="connect", manual_retries=0,
        expires_at__gt=timezone.now(),
    ).exclude(encrypted_payload="").first()
    if job is None:
        raise ValidationError("Auftrag nicht sicher wiederholbar.")
    job.state = "pending"
    job.attempts = 0
    job.manual_retries = 1
    job.error_code = ""
    job.available_at = timezone.now()
    job.save(update_fields=["state", "attempts", "manual_retries", "error_code", "available_at", "updated_at"])


def status():
    return {row["state"]: row["count"] for row in OutboxMessage.objects.values("state").annotate(count=Count("pk"))}
