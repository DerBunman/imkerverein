"""Club circulars (#48): editable drafts, immutable dispatch snapshots and audit.

Drafts stay editable until an authorized send confirmation freezes subject,
content, recipient selection and the deduplicated recipient snapshot. The
snapshot stores only member references and HMAC address digests; recipient
addresses and names are never projected to UI, history, audit or logs.
"""
from typing import ClassVar
from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import Case, Q, Value, When
from django.utils import timezone

EXCLUSION_REASONS = (
    "archived_member",
    "inactive_member",
    "missing_email",
    "invalid_email",
    "unsupported_email",
    "duplicate_email",
    "unbound_account",
    "inactive_account",
    "email_changed",
)
EXCLUSION_LABEL_MAP = {
    "archived_member": "Archiviertes Mitglied",
    "inactive_member": "Nicht aktives Mitglied",
    "missing_email": "Ohne E-Mail-Adresse",
    "invalid_email": "Ungültige E-Mail-Adresse",
    "unsupported_email": "Nicht zustellbare Testadresse",
    "duplicate_email": "Doppelte Adresse zusammengeführt",
    "unbound_account": "Rollenkonto ohne Mitgliedsbindung",
    "inactive_account": "Rollenkonto nicht aktiv",
    "email_changed": "Adresse seit Bestätigung geändert",
}
MAIL_RECORD_STATES = (
    "", "pending", "sending", "sent", "dead", "uncertain", "cancelled", "expired",
)
IMMUTABLE_RECIPIENT_FIELDS = (
    "dispatch_id", "event_id", "member_id", "email_digest", "position",
)
IMMUTABLE_RECIPIENT_UPDATE_KEYS = frozenset({
    "dispatch", "dispatch_id", "event_id", "member", "member_id", "email_digest", "position",
})
UPDATE_CONFLICTS_ARG_INDEX = 2
DIGEST_LENGTH = 64
EMPTY_FIELD_VALUE = ""


def _immutable_update_keys(values):
    """Accept both Django field names and attnames in update/bulk_update calls."""
    return {str(value).split("__", 1)[0] for value in values}


def _update_conflicts_requested(args, kwargs):
    return bool(
        kwargs.get("update_conflicts")
        or (len(args) > UPDATE_CONFLICTS_ARG_INDEX and args[UPDATE_CONFLICTS_ARG_INDEX])
    )


class Circular(models.Model):
    class RecipientMode(models.TextChoices):
        ALL_ACTIVE = "all_active", "Alle aktiven Mitglieder mit E-Mail-Adresse"
        ROLES = "roles", "Ausgewählte Rollen (ODER-Verknüpfung)"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False, serialize=False)
    subject = models.CharField(max_length=160)
    rich = models.JSONField(null=True, blank=True)
    body = models.TextField(blank=True)
    recipient_mode = models.CharField(
        max_length=16, choices=RecipientMode.choices, default=RecipientMode.ALL_ACTIVE,
    )
    roles = models.ManyToManyField("accounts.Role", blank=True, related_name="circulars")
    revision = models.PositiveIntegerField(default=0)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(condition=~Q(subject=""), name="circulars_subject_nonempty"),
            models.CheckConstraint(
                condition=Q(recipient_mode__in=("all_active", "roles")),
                name="circulars_recipient_mode_valid",
            ),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["-updated_at", "-created_at", "id"], name="circ_user_updated"),
        ]

    def __str__(self):
        return self.subject


class CircularDispatchQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValueError("Bestätigte Rundschreiben-Snapshots sind unveränderlich.")

    def delete(self):
        raise ValueError("Bestätigte Rundschreiben-Snapshots sind unveränderlich.")

    def bulk_update(self, objs, fields, batch_size=None):
        raise ValueError("Bestätigte Rundschreiben-Snapshots sind unveränderlich.")

    def bulk_create(self, objs, *args, **kwargs):
        if _update_conflicts_requested(args, kwargs):
            raise ValueError("Bestätigte Rundschreiben-Snapshots sind unveränderlich.")
        return super().bulk_create(objs, *args, **kwargs)

    def record_validation(self, outcomes, checked_at, *, scope=False):
        rows = list(outcomes)
        if not rows:
            return 0
        ids = [dispatch_id for dispatch_id, _error in rows]
        error_case = Case(
            *[When(pk=dispatch_id, then=Value(error)) for dispatch_id, error in rows],
            default=Value(""), output_field=models.CharField(max_length=32),
        )
        changes = {"validation_error": error_case}
        changes["scope_checked_at" if scope else "validation_checked_at"] = checked_at
        return models.QuerySet.update(
            self.filter(pk__in=ids, sealed_at__isnull=False), **changes,
        )


class CircularDispatch(models.Model):
    """Immutable content and recipient summary snapshot created on confirmation."""

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False, serialize=False)
    circular = models.OneToOneField(Circular, on_delete=models.PROTECT, related_name="dispatch")
    confirmed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    confirmed_at = models.DateTimeField()
    subject = models.CharField(max_length=160)
    rich = models.JSONField()
    body_html = models.TextField()
    body_plain = models.TextField()
    content_digest = models.CharField(max_length=64)
    preview_token = models.CharField(max_length=64)
    recipient_mode = models.CharField(max_length=16)
    roles_snapshot = models.JSONField(default=list)
    recipient_count = models.PositiveIntegerField()
    recipient_digest = models.CharField(max_length=64, blank=True, default="")
    recipient_scope_digest = models.CharField(max_length=64, blank=True, default="")
    sealed_at = models.DateTimeField(null=True, blank=True)
    validation_checked_at = models.DateTimeField(null=True, blank=True)
    scope_checked_at = models.DateTimeField(null=True, blank=True)
    validation_error = models.CharField(max_length=32, blank=True, default="")
    excluded_summary = models.JSONField(default=dict)
    excluded_total = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    objects = CircularDispatchQuerySet.as_manager()

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(condition=~Q(subject=""), name="circ_dispatch_subject_nonempty"),
            models.CheckConstraint(condition=Q(recipient_count__gte=1), name="circ_dispatch_recipient_count"),
            models.CheckConstraint(
                condition=Q(recipient_mode__in=("all_active", "roles")),
                name="circ_dispatch_mode_valid",
            ),
            models.CheckConstraint(
                condition=~Q(preview_token=EMPTY_FIELD_VALUE) & ~Q(content_digest=EMPTY_FIELD_VALUE),
                name="circ_dispatch_tokens_nonempty",
            ),
            models.CheckConstraint(
                condition=Q(sealed_at__isnull=True) | ~Q(recipient_digest=EMPTY_FIELD_VALUE),
                name="circ_dispatch_seal_digest_nonempty",
            ),
        ]

    def __str__(self):
        return f"Versand {self.subject}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValueError("Bestätigte Rundschreiben-Snapshots sind unveränderlich.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Bestätigte Rundschreiben-Snapshots sind unveränderlich.")

    def seal(self, *, recipient_digest, recipient_scope_digest):
        if (
            self.pk is None or self.sealed_at is not None
            or not isinstance(recipient_digest, str)
            or len(recipient_digest) != DIGEST_LENGTH
            or not isinstance(recipient_scope_digest, str)
            or len(recipient_scope_digest) != DIGEST_LENGTH
        ):
            raise ValueError("Empfängersnapshot kann nicht versiegelt werden.")
        now = timezone.now()
        queryset = type(self).objects.filter(pk=self.pk, sealed_at__isnull=True)
        updated = models.QuerySet.update(
            queryset, sealed_at=now, recipient_digest=recipient_digest,
            recipient_scope_digest=recipient_scope_digest,
        )
        if updated != 1:
            raise ValueError("Empfängersnapshot kann nicht versiegelt werden.")
        self.sealed_at = now
        self.recipient_digest = recipient_digest
        self.recipient_scope_digest = recipient_scope_digest


class CircularRecipientQuerySet(models.QuerySet):
    def update(self, **kwargs):
        if _immutable_update_keys(kwargs) & IMMUTABLE_RECIPIENT_UPDATE_KEYS:
            raise ValueError("Der Empfängersnapshot ist unveränderlich.")
        return super().update(**kwargs)

    def delete(self):
        raise ValueError("Der Empfängersnapshot ist unveränderlich.")

    def bulk_update(self, objs, fields, batch_size=None):
        if _immutable_update_keys(fields) & IMMUTABLE_RECIPIENT_UPDATE_KEYS:
            raise ValueError("Der Empfängersnapshot ist unveränderlich.")
        return super().bulk_update(objs, fields, batch_size=batch_size)

    def bulk_create(self, objs, *args, **kwargs):
        if _update_conflicts_requested(args, kwargs):
            raise ValueError("Der Empfängersnapshot ist unveränderlich.")
        dispatch_ids = {
            obj.dispatch_id for obj in objs
            if getattr(obj, "dispatch_id", None) is not None
        }
        if dispatch_ids and CircularDispatch.objects.filter(
            pk__in=dispatch_ids, sealed_at__isnull=False,
        ).exists():
            raise ValueError("Der Empfängersnapshot ist versiegelt.")
        return super().bulk_create(objs, *args, **kwargs)


class CircularRecipient(models.Model):
    """One deduplicated recipient in the immutable dispatch snapshot.

    No plaintext address is stored here: materialization and the final delivery
    check recompute the HMAC digest from the current active member address.
    """

    dispatch = models.ForeignKey(CircularDispatch, on_delete=models.PROTECT, related_name="recipients")
    event_id = models.UUIDField(default=uuid4, unique=True, editable=False)
    member = models.ForeignKey("members.Member", on_delete=models.PROTECT, related_name="+")
    email_digest = models.CharField(max_length=64)
    position = models.PositiveIntegerField()
    queued_at = models.DateTimeField(null=True, blank=True)
    mail_event = models.OneToOneField(
        "notifications.OutboxMessage", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
    )
    mail_state = models.CharField(max_length=16, blank=True, default="")
    mail_error = models.CharField(max_length=32, blank=True, default="")
    skipped_reason = models.CharField(max_length=32, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    objects = CircularRecipientQuerySet.as_manager()

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=("dispatch", "member"), name="circ_recipient_unique_member"),
            models.UniqueConstraint(fields=("dispatch", "email_digest"), name="circ_recipient_unique_email"),
            models.UniqueConstraint(fields=("dispatch", "position"), name="circ_recipient_unique_position"),
            models.CheckConstraint(condition=~Q(email_digest=""), name="circ_recipient_digest_nonempty"),
            models.CheckConstraint(
                condition=Q(mail_state__in=MAIL_RECORD_STATES), name="circ_recipient_mail_state_valid",
            ),
            models.CheckConstraint(
                condition=Q(skipped_reason__in=("", *EXCLUSION_REASONS)),
                name="circ_recipient_skip_reason_valid",
            ),
            models.CheckConstraint(
                condition=Q(skipped_reason="")
                | Q(queued_at__isnull=True, mail_event__isnull=True, mail_state="", mail_error=""),
                name="circ_recipient_skip_is_terminal",
            ),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(
                fields=["queued_at", "dispatch", "position"],
                condition=Q(queued_at__isnull=True, skipped_reason=""),
                name="circ_recipient_pending",
            ),
        ]

    def __str__(self):
        return f"Empfänger {self.position} · {self.dispatch_id}"

    def save(self, *args, **kwargs):
        if (
            self._state.adding and self.dispatch_id is not None
            and CircularDispatch.objects.filter(
                pk=self.dispatch_id, sealed_at__isnull=False,
            ).exists()
        ):
            raise ValueError("Der Empfängersnapshot ist versiegelt.")
        if not self._state.adding and self.pk is not None:
            original = type(self).objects.filter(pk=self.pk).values(*IMMUTABLE_RECIPIENT_FIELDS).first()
            if original is not None:
                for field in IMMUTABLE_RECIPIENT_FIELDS:
                    if getattr(self, field) != original[field]:
                        raise ValueError("Der Empfängersnapshot ist unveränderlich.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Der Empfängersnapshot ist unveränderlich.")


class CircularAuditQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValueError("Das Rundschreiben-Protokoll ist unveränderlich.")

    def delete(self):
        raise ValueError("Das Rundschreiben-Protokoll ist unveränderlich.")

    def bulk_update(self, objs, fields, batch_size=None):
        raise ValueError("Das Rundschreiben-Protokoll ist unveränderlich.")

    def bulk_create(self, objs, *args, **kwargs):
        if _update_conflicts_requested(args, kwargs):
            raise ValueError("Das Rundschreiben-Protokoll ist unveränderlich.")
        return super().bulk_create(objs, *args, **kwargs)


class CircularAudit(models.Model):
    """Append-only audit of circular draft and send actions without recipient PII."""

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False, serialize=False)
    circular = models.ForeignKey(Circular, on_delete=models.PROTECT, related_name="audit_events")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    action = models.CharField(max_length=48)
    details = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)
    objects = CircularAuditQuerySet.as_manager()

    class Meta:
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["circular", "created_at"], name="circ_audit_circular_created"),
        ]

    def __str__(self):
        return f"{self.action} · {self.created_at:%Y-%m-%d %H:%M}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValueError("Das Rundschreiben-Protokoll ist unveränderlich.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Das Rundschreiben-Protokoll ist unveränderlich.")
