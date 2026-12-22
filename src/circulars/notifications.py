"""Durable outbox integration and bounded materialization for circulars (#48).

Each confirmed circular has an immutable, sealed recipient snapshot. A bounded,
idempotent pass validates pending snapshots, materializes rows into ordinary
encrypted outbox jobs with deterministic event IDs and dedup keys, and isolates
single-item failures. A full outbox queue defers only valid remaining rows,
never losing an obligation. Delivery re-checks the current active member,
address digest and selected role eligibility inside the shared RoleControl lock
before SMTP submission.
"""
import json
from contextlib import contextmanager

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Exists, F, OuterRef, Q, Subquery
from django.utils import timezone
from django.utils.crypto import constant_time_compare

from accounts import role_admin
from notifications import mail, outbox
from notifications.models import OutboxMessage

from . import recipients, rendering
from .models import CircularDispatch, CircularRecipient

MAIL_KIND = "circular"
MAX_ITEMS_PER_RUN = 50
MAX_DISPATCH_CHECKS = 10
INVALID_SNAPSHOT = "invalid_snapshot"
MATERIALIZATION_FAILED = "materialization_error"
PENDING_RECIPIENT_FIELDS = (
    "pk", "dispatch_id", "event_id", "member_id", "email_digest", "position",
    "queued_at", "mail_event_id", "mail_state", "mail_error", "skipped_reason",
)
DISPATCH_FIELDS = (
    "id", "circular_id", "subject", "rich", "body_html", "body_plain",
    "content_digest", "recipient_mode", "roles_snapshot", "recipient_count",
    "recipient_digest", "recipient_scope_digest", "sealed_at",
)
DELIVERY_DISPATCH_FIELDS = (
    "dispatch__id", "dispatch__circular_id", "dispatch__content_digest",
    "dispatch__recipient_mode", "dispatch__roles_snapshot",
    "dispatch__recipient_count", "dispatch__recipient_digest",
    "dispatch__recipient_scope_digest", "dispatch__sealed_at",
)


def content_digest(subject, document, body_html, body_plain):
    """Combined digest over the frozen subject, document and rendered output."""
    return outbox.digest(
        json.dumps(
            {
                "subject": subject,
                "document": document,
                "body_html": body_html,
                "body_plain": body_plain,
            },
            sort_keys=True, ensure_ascii=False, separators=(",", ":"),
        ),
        "circular.content",
    )


def context_for(dispatch):
    return {"dispatch_id": str(dispatch.pk), "path": "/"}


def validate_dispatch_scope(dispatch):
    """Fail closed unless mode and selected role snapshot match the sealed scope."""
    if (
        dispatch.sealed_at is None
        or not isinstance(dispatch.recipient_digest, str) or not dispatch.recipient_digest
        or not isinstance(dispatch.recipient_scope_digest, str)
        or not dispatch.recipient_scope_digest
    ):
        raise ValidationError("Empfängersnapshot ist nicht versiegelt.")
    expected = recipients.recipient_scope_digest(
        dispatch.recipient_mode, dispatch.roles_snapshot,
    )
    if not constant_time_compare(expected, dispatch.recipient_scope_digest):
        raise ValidationError("Rollen-/Empfängermodus-Snapshot ist ungültig.")


def validate_dispatch_set(dispatch):
    """Fail closed unless mode/roles and recipient set match the sealed digest."""
    validate_dispatch_scope(dispatch)
    normalized_roles = recipients.canonical_roles_snapshot(
        dispatch.roles_snapshot, dispatch.recipient_mode,
    )
    rows = list(CircularRecipient.objects.filter(dispatch_id=dispatch.pk).order_by(
        "position",
    ).values_list("member_id", "email_digest", "position"))
    count = dispatch.recipient_count
    if not isinstance(count, int) or count < 1 or len(rows) != count:
        raise ValidationError("Empfängersnapshot ist ungültig.")
    if [row[2] for row in rows] != list(range(count)):
        raise ValidationError("Empfängersnapshot ist ungültig.")
    entries = [
        {"member_id": row[0], "email_digest": row[1]}
        for row in rows
    ]
    if not constant_time_compare(
        recipients.recipient_set_digest(
            entries, recipient_mode=dispatch.recipient_mode,
            roles_snapshot=normalized_roles,
        ),
        dispatch.recipient_digest,
    ):
        raise ValidationError("Empfängersnapshot ist ungültig.")


def validate_dispatch_snapshot(dispatch):
    """Fail closed for corrupt, oversized or tampered snapshots before delivery."""
    subject = rendering.validate_subject(dispatch.subject)
    document = rendering.validate_content(dispatch.rich)
    body_html = dispatch.body_html if isinstance(dispatch.body_html, str) else ""
    body_text = dispatch.body_plain if isinstance(dispatch.body_plain, str) else ""
    if (
        not body_html or len(body_html) > rendering.MAX_HTML_LENGTH
        or not body_text or len(body_text) > rendering.MAX_TEXT_LENGTH
    ):
        raise ValidationError("Rundschreibeninhalt nicht verfügbar.")
    expected = content_digest(subject, document, body_html, body_text)
    if (
        not isinstance(dispatch.content_digest, str) or not dispatch.content_digest
        or not constant_time_compare(expected, dispatch.content_digest)
    ):
        raise ValidationError("Rundschreiben-Snapshot ist ungültig.")
    validate_dispatch_set(dispatch)
    return subject, body_html, body_text


def mail_content(context):
    """Return the immutable subject and validated rendered bodies for mail."""
    if not isinstance(context, dict) or not isinstance(context.get("dispatch_id"), str):
        raise ValidationError("Ungültiger Rundschreiben-Auftrag.")
    dispatch = CircularDispatch.objects.filter(pk=context["dispatch_id"]).first()
    if dispatch is None:
        raise ValidationError("Rundschreiben nicht verfügbar.")
    return validate_dispatch_snapshot(dispatch)


def delivery_allowed(payload):
    if not role_admin.operations_enabled():
        return False
    try:
        if (
            payload.get("kind") != MAIL_KIND or payload.get("reply_to") != []
            or not isinstance(payload.get("event"), str)
            or not isinstance(payload.get("recipient_id"), str)
            or not isinstance(payload.get("dispatch_id"), str)
            or not isinstance(payload.get("circular_id"), str)
            or not isinstance(payload.get("member_id"), str)
            or not isinstance(payload.get("context"), dict)
        ):
            return False
        recipient = CircularRecipient.objects.select_related("dispatch").only(
            "pk", "dispatch_id", "member_id", "event_id", "email_digest",
            "position", "skipped_reason", "mail_state", *DELIVERY_DISPATCH_FIELDS,
        ).filter(
            pk=payload["recipient_id"], dispatch_id=payload["dispatch_id"],
            dispatch__circular_id=payload["circular_id"], member_id=payload["member_id"],
        ).first()
        if (
            recipient is None
            or recipient.skipped_reason
            or recipient.mail_state
            or str(recipient.event_id) != payload["event"]
            or payload.get("content_digest") != recipient.dispatch.content_digest
            or payload["context"] != context_for(recipient.dispatch)
            or not isinstance(recipient.position, int)
            or not 0 <= recipient.position < recipient.dispatch.recipient_count
        ):
            return False
        validate_dispatch_scope(recipient.dispatch)
        row = recipients.member_rows([recipient.member_id]).get(recipient.member_id)
        role_ids = recipients.dispatch_role_ids(recipient.dispatch)
        if (
            recipients.revalidation_reason(row, recipient.email_digest)
            or (role_ids is not None and recipients.role_revalidation_reason(row, role_ids))
        ):
            return False
        address = recipients.normalized_address(row["contact_email"])
        return payload.get("recipients") == [address]
    except (ValidationError, ValueError, TypeError, KeyError):
        return False


@contextmanager
def delivery_guard():
    with transaction.atomic():
        role_admin.lock_control()
        yield


def retain_terminal_history(job_ids):
    states = OutboxMessage.objects.filter(pk=OuterRef("mail_event")).values("state")[:1]
    errors = OutboxMessage.objects.filter(pk=OuterRef("mail_event")).values("error_code")[:1]
    CircularRecipient.objects.filter(mail_event__in=job_ids).update(
        mail_state=Subquery(states), mail_error=Subquery(errors),
    )


def _payload_for(item, dispatch, address):
    return {
        "event": str(item.event_id), "kind": MAIL_KIND,
        "circular_id": str(dispatch.circular_id), "dispatch_id": str(dispatch.pk),
        "recipient_id": str(item.pk), "member_id": str(item.member_id),
        "content_digest": dispatch.content_digest,
        "recipients": [address], "context": context_for(dispatch), "reply_to": [],
    }


def _pending_filter(queryset, dispatch_id):
    queryset = queryset.filter(
        queued_at__isnull=True, skipped_reason="", mail_state="", mail_event__isnull=True,
    )
    if dispatch_id is not None:
        queryset = queryset.filter(dispatch_id=dispatch_id)
    return queryset


def _pending_items(limit, dispatch_id, validation_ids):
    if not validation_ids:
        return []
    queryset = _pending_filter(CircularRecipient.objects.all(), dispatch_id)
    queryset = queryset.filter(dispatch_id__in=validation_ids)
    return list(queryset.select_for_update(skip_locked=True, of=("self",)).only(
        *PENDING_RECIPIENT_FIELDS,
    ).order_by("dispatch__confirmed_at", "dispatch_id", "position", "pk")[:limit])


def _validation_dispatch_ids(dispatch_id, limit):
    pending = CircularRecipient.objects.filter(
        dispatch_id=OuterRef("pk"), queued_at__isnull=True, skipped_reason="",
        mail_state="", mail_event__isnull=True,
    )
    queryset = CircularDispatch.objects.filter(Exists(pending))
    if dispatch_id is not None:
        queryset = queryset.filter(pk=dispatch_id)
    budget = min(max(limit, 1), MAX_DISPATCH_CHECKS)
    return list(queryset.order_by(
        F("validation_checked_at").asc(nulls_first=True), "confirmed_at", "id",
    ).values_list("id", flat=True)[:budget])


def _load_dispatches(dispatch_ids):
    if not dispatch_ids:
        return {}
    queryset = CircularDispatch.objects.filter(pk__in=dispatch_ids).only(*DISPATCH_FIELDS)
    return {dispatch.pk: dispatch for dispatch in queryset}


def _persisted_validation_ids(limit):
    pending = CircularRecipient.objects.filter(
        dispatch_id=OuterRef("pk"), queued_at__isnull=True, skipped_reason="",
        mail_state="", mail_event__isnull=True,
    )
    budget = min(max(limit, 1), MAX_DISPATCH_CHECKS)
    queryset = CircularDispatch.objects.filter(sealed_at__isnull=False).filter(~Exists(pending))
    return list(queryset.order_by(
        F("scope_checked_at").asc(nulls_first=True), "confirmed_at", "id",
    ).values_list("id", flat=True)[:budget])


def validate_snapshot_batch(limit=MAX_DISPATCH_CHECKS):
    """Validate one bounded rotating batch of confirmed snapshots for list issues."""
    ids = _persisted_validation_ids(limit)
    if not ids:
        return 0
    dispatches = _load_dispatches(ids)
    now = timezone.now()
    outcomes = [
        (dispatch.pk, _dispatch_error(dispatch))
        for dispatch in dispatches.values()
    ]
    CircularDispatch.objects.record_validation(outcomes, now, scope=True)
    return len(outcomes)


def _mark_dispatch_failed(dispatch_id, error_code, now):
    return _pending_filter(
        CircularRecipient.objects.filter(dispatch_id=dispatch_id), None,
    ).update(mail_state="dead", mail_error=error_code, updated_at=now)


def _mark_item_failed(recipient_id, error_code, now):
    return _pending_filter(
        CircularRecipient.objects.filter(pk=recipient_id), None,
    ).update(mail_state="dead", mail_error=error_code, updated_at=now)


def _dispatch_error(dispatch):
    try:
        validate_dispatch_snapshot(dispatch)
    except (ValidationError, ValueError, TypeError, KeyError):
        return INVALID_SNAPSHOT
    except Exception:
        return MATERIALIZATION_FAILED
    return ""


def _materialize_one(item, row, dispatch, now, role_eligible):
    try:
        with transaction.atomic():
            outcome, created = _materialize_item(item, row, dispatch, now, role_eligible)
    except (ValidationError, ValueError, TypeError, KeyError):
        return "", 0, INVALID_SNAPSHOT
    except Exception:
        return "", 0, MATERIALIZATION_FAILED
    return outcome, created, ""


def _materialize_item(item, row, dispatch, now, role_eligible):
    reason = recipients.revalidation_reason(row, item.email_digest)
    if reason:
        item.skipped_reason = reason
        item.save(update_fields=["skipped_reason", "updated_at"])
        return "skipped", False
    if role_eligible is not None and (
        row is None or row["user_id"] not in role_eligible
    ):
        item.mail_state = "cancelled"
        item.mail_error = recipients.ROLE_UNAVAILABLE
        item.save(update_fields=["mail_state", "mail_error", "updated_at"])
        return "skipped", False
    address = recipients.normalized_address(row["contact_email"])
    payload = _payload_for(item, dispatch, address)
    key = outbox.digest(str(item.event_id), "circular.event")
    payload_digest = outbox.digest(
        f"{dispatch.content_digest}:{item.email_digest}:{item.event_id}", "circular.contents",
    )
    previous = OutboxMessage.objects.filter(Q(dedup_key=key) | Q(pk=item.event_id)).first()
    if previous is not None and (previous.kind != MAIL_KIND or previous.dedup_key != key):
        raise ValidationError("Mailauftrag bereits vergeben.")
    if previous is None:
        job = OutboxMessage.objects.create(
            id=item.event_id, dedup_key=key, payload_digest=payload_digest, kind=MAIL_KIND,
            encrypted_payload=outbox.encode(payload), available_at=now,
            expires_at=now + outbox.LIFETIME,
        )
        created = True
    else:
        job = previous
        created = False
    item.mail_event = job
    item.queued_at = now
    item.save(update_fields=["mail_event", "queued_at", "updated_at"])
    return "queued", created


def _role_eligible_for_items(items, rows, dispatches, failed_dispatches):
    users_by_dispatch = {}
    for item in items:
        if item.dispatch_id in failed_dispatches:
            continue
        dispatch = dispatches.get(item.dispatch_id)
        row = rows.get(item.member_id)
        if dispatch is None or row is None or dispatch.recipient_mode != "roles":
            continue
        users = users_by_dispatch.setdefault(dispatch.pk, set())
        if row["user_id"] is not None:
            users.add(row["user_id"])
    return {
        dispatch_id: recipients.eligible_role_users(
            recipients.dispatch_role_ids(dispatches[dispatch_id]), user_ids,
        )
        for dispatch_id, user_ids in users_by_dispatch.items()
    }


def _materialize_batch(items, dispatches, now):
    rows = recipients.member_rows(
        [item.member_id for item in items], timezone.localdate(),
    )
    outbox.lock_enqueue()
    used = OutboxMessage.objects.exclude(encrypted_payload="").count()
    result = {"queued": 0, "skipped": 0}
    failed_total = 0
    failed_dispatches = set()
    outcomes = []
    for dispatch in dispatches.values():
        code = _dispatch_error(dispatch)
        outcomes.append((dispatch.pk, code))
        if code:
            failed_dispatches.add(dispatch.pk)
            failed_total += _mark_dispatch_failed(dispatch.pk, code, now)
    CircularDispatch.objects.record_validation(outcomes, now)
    role_eligible = _role_eligible_for_items(items, rows, dispatches, failed_dispatches)
    for item in items:
        dispatch = dispatches.get(item.dispatch_id)
        if dispatch is None or item.dispatch_id in failed_dispatches:
            continue
        if used >= outbox.MAX_QUEUE:
            continue
        eligible = role_eligible.get(dispatch.pk) if dispatch.recipient_mode == "roles" else None
        outcome, created, code = _materialize_one(
            item, rows.get(item.member_id), dispatch, now, eligible,
        )
        if code:
            failed_total += _mark_item_failed(item.pk, code, now)
            continue
        if outcome == "skipped":
            result["skipped"] += 1
            continue
        result["queued"] += 1
        used += int(created)
    if failed_total:
        result["failed"] = failed_total
    return result


@transaction.atomic
def materialize_due(*, limit=MAX_ITEMS_PER_RUN, dispatch_id=None):
    if not role_admin.operations_enabled() or outbox.restore_quarantine_active():
        return {"queued": 0, "skipped": 0}
    if not mail.transport_ready():
        return {"queued": 0, "skipped": 0}
    role_admin.lock_control()
    if outbox.restore_quarantine_active(lock=True):
        return {"queued": 0, "skipped": 0}
    if dispatch_id is None:
        validate_snapshot_batch(limit)
    validation_ids = _validation_dispatch_ids(dispatch_id, limit)
    items = _pending_items(limit, dispatch_id, validation_ids)
    if not validation_ids:
        return {"queued": 0, "skipped": 0}
    try:
        mail.canonical_link("/")
    except ValidationError as error:
        raise ValidationError(
            "Mailversand ist nicht vollständig konfiguriert: ungültige kanonische Adresse.",
        ) from error
    return _materialize_batch(items, _load_dispatches(validation_ids), timezone.now())
