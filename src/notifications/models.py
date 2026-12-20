from typing import ClassVar
from uuid import uuid4

from django.conf import settings
from django.db import models


class ContactSettings(models.Model):
    """Singleton; explicit settings supersede the legacy local fallback."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    enabled = models.BooleanField(default=False)
    recipients = models.JSONField(default=list)
    confirmation = models.CharField(max_length=500)
    revision = models.PositiveBigIntegerField(default=0)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(condition=models.Q(id=1), name="notifications_contact_singleton"),
        ]


class ContactSettingsAudit(models.Model):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    revision = models.PositiveBigIntegerField(unique=True)
    changed_fields = models.JSONField(default=list)
    recipient_count = models.PositiveSmallIntegerField()
    enabled = models.BooleanField()
    created_at = models.DateTimeField(auto_now_add=True)


class RestoreQuarantine(models.Model):
    """Persistent fail-closed gate set by the local restore.

    Shared by producers, transports and the PostgreSQL outbox trigger.
    """

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    active = models.BooleanField(default=True)
    set_at = models.DateTimeField(null=True, blank=True)
    generation = models.PositiveIntegerField(default=0)
    generation_token = models.UUIDField(default=uuid4, editable=False)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(condition=models.Q(id=1), name="notifications_restore_quarantine_singleton"),
        ]

    def __str__(self):
        return "Mailversand gesperrt" if self.active else "Mailversand nicht gesperrt"


STATES = [("pending", "Wartend"), ("sending", "In Bearbeitung"), ("sent", "Angenommen"), ("dead", "Fehlgeschlagen"), ("uncertain", "Unklar"), ("cancelled", "Abgebrochen"), ("expired", "Abgelaufen")]


class OutboxMessage(models.Model):
    """Bounded durable mail event; terminal metadata contains no plaintext payload."""

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False, serialize=False)
    dedup_key = models.CharField(max_length=64, unique=True)
    payload_digest = models.CharField(max_length=64)
    kind = models.CharField(max_length=24)
    state = models.CharField(max_length=16, default="pending", choices=STATES)
    encrypted_payload = models.TextField(blank=True, default="")
    attempts = models.PositiveSmallIntegerField(default=0)
    manual_retries = models.PositiveSmallIntegerField(default=0)
    available_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    lease_until = models.DateTimeField(null=True, blank=True)
    lease_token = models.UUIDField(null=True, blank=True)
    error_code = models.CharField(max_length=32, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(condition=models.Q(state__in=[key for key, _ in STATES]), name="notifications_outbox_state_known"),
            models.CheckConstraint(condition=(models.Q(state="sending", lease_until__isnull=False, lease_token__isnull=False) | (~models.Q(state="sending") & models.Q(lease_until__isnull=True, lease_token__isnull=True))), name="notifications_outbox_lease_pair"),
            models.CheckConstraint(condition=models.Q(attempts__lte=4, manual_retries__lte=1), name="notifications_outbox_attempt_bounds"),
            models.CheckConstraint(condition=(~models.Q(state__in=["sent", "uncertain", "cancelled", "expired"]) | models.Q(encrypted_payload="")), name="notifications_outbox_terminal_payload"),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["state", "available_at"], name="notifications_outbox_ready"),
            models.Index(fields=["state", "lease_until"], name="notifications_outbox_lease"),
            models.Index(fields=["expires_at"], name="notifications_outbox_expiry"),
        ]


class NotificationPreference(models.Model):
    """Per-account opt-in for optional communication categories.

    Mandatory notices are never controlled by these flags; only optional
    categories (events, news) check them. Defaults are deliberately off
    (privacy/B08): no optional mail without an explicit opt-in. Circulars are
    mandatory club notices for active members (#48) and have no opt-in.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="notification_preference",
    )
    events_enabled = models.BooleanField(default=False)
    news_enabled = models.BooleanField(default=False)
    revision = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Benachrichtigungen für Konto #{self.user_id}"


class NotificationPreferenceEvent(models.Model):
    """Append-only own-account audit of optional notification preferences."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="notification_preference_events",
    )
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    before = models.JSONField(default=dict)
    after = models.JSONField(default=dict)
    changed_fields = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["user", "created_at"], name="notif_pref_event_user_created"),
        ]

    def __str__(self):
        return f"Benachrichtigungsänderung Konto #{self.user_id}"
