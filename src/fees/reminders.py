"""Bounded reminder worklist and local outbox adapter; no new charges or ledger writes."""

from contextlib import contextmanager
from datetime import timedelta
from time import monotonic
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Exists, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from accounts import mfa, role_admin
from accounts.request_cache import read_cached
from members import colony_reminders
from notifications import mail, outbox
from notifications.models import OutboxMessage
from payments import balances, ledger
from payments.models import Receivable

from . import catalog, payment_policy
from .models import FeeReminderEvent

PHASES = ("before", "after")
SOURCES = ("annual-fee", "annual-correction")
KIND = "fee_reminder"
MAX_EVENTS = 20
MAX_CANDIDATES = 100
# Never send a catch-up flood of historic overdue messages automatically.
AUTO_AFTER_WINDOW = 7


def offset(config, phase):
    return getattr(config, f"{phase}_days") if config and phase in PHASES else None


def due_rows(config, phase, today, *, automatic=False):
    days = offset(config, phase)
    rows = Receivable.objects.filter(source__in=SOURCES, member__isnull=False)
    if days is None:
        return rows.none()
    if phase == "before":
        rows = rows.filter(due_on__gt=today, due_on__lte=today + timedelta(days=days))
    else:
        latest = today - timedelta(days=days)
        rows = rows.filter(due_on__lte=latest)
        if automatic:
            earliest = max(config.valid_from, today - timedelta(days=AUTO_AFTER_WINDOW - 1)) - timedelta(days=days)
            rows = rows.filter(due_on__gte=earliest)
    return balances.receivable_rows(rows).filter(open_cents__gt=0)


def events_for(phase):
    return FeeReminderEvent.objects.filter(receivable_id=OuterRef("pk"), phase=phase)


def actionable(config, phase, today):
    jobs = OutboxMessage.objects.filter(pk=OuterRef("mail_event"))
    handled = events_for(phase).annotate(
        effective_state=Coalesce(Subquery(jobs.values("state")[:1]), "mail_state"),
    ).filter(Q(manual_at__isnull=False) | Q(effective_state__in=["pending", "sending", "sent"]))
    return due_rows(config, phase, today).filter(~Exists(handled))


def count():
    today = timezone.localdate()
    config = payment_policy.current(today)
    if config is None:
        return 0
    return sum(actionable(config, phase, today).count() for phase in PHASES)


def render_count(request):
    return read_cached(request, "fees-reminder-task-count", count)


def context_for():
    return {"path": reverse("accounts:fees_own")}


@sensitive_variables()
def delivery_allowed(payload):
    today = timezone.localdate()
    config = payment_policy.current(today)
    phase = payload["phase"]
    if not role_admin.operations_enabled() or phase not in PHASES or offset(config, phase) != payload["offset"]:
        return False
    event = FeeReminderEvent.objects.select_related("receivable__member__user").filter(
        receivable_id=payload["receivable"], phase=phase, mail_event=payload["event"], manual_at__isnull=True,
    ).first()
    if not event or not due_rows(config, phase, today, automatic=True).filter(pk=event.receivable_id).exists():
        return False
    member = event.receivable.member
    return bool(colony_reminders.recipient_allowed(member)
                and payload["user_id"] == str(member.user_id)
                and payload["recipients"] == [member.contact_email.strip().lower()]
                and payload["context"] == context_for())


@contextmanager
def delivery_guard(payload):
    """Serialize final SMTP attempt with ledger changes and configuration/role changes."""
    with transaction.atomic():
        role_admin.lock_control()
        member_id = Receivable.objects.filter(pk=payload["receivable"]).values_list("member_id", flat=True).first()
        if member_id is not None:
            ledger.lock_member(member_id)
        yield


@transaction.atomic
def schedule_one(key, phase):
    role_admin.lock_control()
    today = timezone.localdate()
    config = payment_policy.current(today)
    receipt = due_rows(config, phase, today, automatic=True).select_related("member__user").filter(pk=key).first()
    if (not receipt or not mail.transport_ready() or not role_admin.operations_enabled()
            or outbox.restore_quarantine_active(lock=True)):
        return False
    ledger.lock_member(receipt.member_id)
    receipt.refresh_from_db()
    member = receipt.member
    if not due_rows(config, phase, today, automatic=True).filter(pk=key).exists():
        return False
    if FeeReminderEvent.objects.filter(receivable=receipt, phase=phase).exists():
        return False
    if FeeReminderEvent.objects.filter(receivable__member=member, created_at__date=today,
                                       mail_event__isnull=False).exists():
        return False
    if not colony_reminders.recipient_allowed(member):
        return False
    event = uuid4()
    payload = {
        "event": str(event), "kind": KIND, "receivable": receipt.pk, "phase": phase,
        "offset": offset(config, phase), "user_id": str(member.user_id),
        "recipients": [member.contact_email.strip().lower()], "context": context_for(), "reply_to": [],
    }
    mail.message_for(KIND, payload["recipients"], payload["context"])
    outbox.lock_enqueue()
    if OutboxMessage.objects.exclude(encrypted_payload="").count() >= outbox.MAX_QUEUE:
        return False
    dedup = outbox.digest(f"{receipt.pk}:{phase}", KIND + ".event")
    job = OutboxMessage.objects.create(
        id=event, dedup_key=dedup, payload_digest=outbox.digest(dedup, KIND + ".contents"),
        kind=KIND, encrypted_payload=outbox.encode(payload), available_at=timezone.now(),
        expires_at=timezone.now() + outbox.LIFETIME,
    )
    FeeReminderEvent.objects.create(receivable=receipt, phase=phase, mail_event=job.pk)
    return True


def schedule_due():
    if not role_admin.operations_enabled() or not mail.transport_ready():
        return 0
    today = timezone.localdate()
    config = payment_policy.current(today)
    if config is None or all(offset(config, phase) is None for phase in PHASES):
        return 0
    members = colony_reminders.eligible_candidates(today)
    queued = 0
    deadline = monotonic() + 10
    for phase in PHASES:
        today_events = FeeReminderEvent.objects.filter(
            receivable__member_id=OuterRef("member_id"), created_at__date=today, mail_event__isnull=False,
        )
        keys = due_rows(config, phase, today, automatic=True).filter(member__in=members).filter(
            ~Exists(events_for(phase)), ~Exists(today_events),
        ).order_by("due_on", "pk").values_list("pk", flat=True)[:MAX_CANDIDATES]
        for key in keys:
            if queued >= MAX_EVENTS or monotonic() >= deadline:
                return queued
            queued += int(schedule_one(key, phase))
    return queued


def retain_terminal_history(keys):
    for key, state, updated in OutboxMessage.objects.filter(pk__in=keys, kind=KIND).values_list(
        "pk", "state", "updated_at",
    ):
        FeeReminderEvent.objects.filter(mail_event=key).update(mail_state=state, mail_state_at=updated)


@transaction.atomic
def record_manual(request, key, phase, *, expected, reason):
    actor = payment_policy.locked_actor(request)
    reason = catalog.required_reason(reason)
    today = timezone.localdate()
    config = payment_policy.current(today)
    receipt = due_rows(config, phase, today).filter(pk=key).first()
    if receipt is None:
        raise ValidationError("Forderung nicht mehr offen oder Erinnerung nicht fällig.")
    # Same control -> outbox -> member -> domain lock order as other notices.
    event = FeeReminderEvent.objects.filter(receivable=receipt, phase=phase).first()
    job = OutboxMessage.objects.select_for_update().filter(pk=event.mail_event).first() if event else None
    ledger.lock_member(receipt.member_id)
    if not due_rows(config, phase, today).filter(pk=key).exists():
        raise ValidationError("Forderung inzwischen erledigt.")
    if event:
        event = FeeReminderEvent.objects.select_for_update().get(pk=event.pk)
        if event.manual_at:
            if event.manual_by_id == actor.pk and event.manual_reason == reason:
                return event
            raise ValidationError("Nachhaltung bereits dokumentiert.")
    if expected != (event.pk if event else 0):
        raise ValidationError("Erinnerungsstatus inzwischen geändert. Bitte neu laden.")
    mfa.require_recent(request, actor)
    state = job.state if job else event.mail_state if event else ""
    if state in {"pending", "sending", "sent"}:
        raise ValidationError("Mailauftrag noch in Bearbeitung oder bereits angenommen.")
    if job and job.encrypted_payload:
        job.encrypted_payload = ""
        job.save(update_fields=["encrypted_payload"])
    if event is None:
        event = FeeReminderEvent(receivable=receipt, phase=phase)
    event.manual_at = timezone.now()
    event.manual_by = actor
    event.manual_reason = reason
    event.save()
    return event
