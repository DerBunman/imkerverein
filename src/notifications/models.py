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
    """Per-account choice for optional communication categories.

    Mandatory notices are never controlled by these flags; only optional
    categories (events, news) check them. Optional categories are enabled by
    default for accounts without an explicit preference row (owner decision
    2026-12-22); an explicit account opt-out is stored here and preserved.
    Circulars are mandatory club notices for active members (#48).
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="notification_preference",
    )
    events_enabled = models.BooleanField(default=True)
    news_enabled = models.BooleanField(default=True)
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


NOTIFICATION_KINDS = {
    "application_approved": "Mitgliedsantrag aufgenommen",
    "application_rejected": "Mitgliedsantrag abgelehnt",
    "profile_request_approved": "Änderungswunsch genehmigt",
    "profile_request_rejected": "Änderungswunsch abgelehnt",
    "membership_type_changed": "Mitgliedschaftstyp geändert",
    "membership_rejoined": "Wiederaufnahme dokumentiert",
    "membership_ended": "Mitgliedschaftsende vorgemerkt",
    "membership_corrected": "Mitgliedschaftseintrag korrigiert",
    "fee_assessment_issued": "Jahresabrechnung erstellt",
    "fee_correction_billed": "Korrigierte Jahresabrechnung erstellt",
    "fee_change_approved": "Änderungsantrag zur Jahresmeldung freigegeben",
    "fee_change_rejected": "Änderungsantrag zur Jahresmeldung abgelehnt",
    "event_registration_confirmed": "Terminanmeldung bestätigt",
    "event_registration_waiting": "Auf der Warteliste",
    "event_confirmed": "Teilnahme bestätigt",
    "event_promoted": "Von der Warteliste nachgerückt",
    "event_registration_cancelled": "Terminanmeldung abgesagt",
    "event_removed": "Von Termin abgemeldet",
    "event_cancelled": "Termin abgesagt",
    "event_changed": "Termin geändert",
    "event_reminder": "Terminerinnerung",
    "equipment_reservation_confirmed": "Gerätereservierung bestätigt",
    "equipment_reservation_rejected": "Gerätereservierung abgelehnt",
    "equipment_reservation_cancelled": "Gerätereservierung storniert",
    "equipment_extension_approved": "Reservierungsverlängerung genehmigt",
    "equipment_extension_rejected": "Reservierungsverlängerung abgelehnt",
    "equipment_loan_issued": "Gerät ausgegeben",
    "equipment_loan_returned": "Geräterückgabe dokumentiert",
    "equipment_loan_extension_approved": "Leihverlängerung genehmigt",
    "equipment_loan_extension_rejected": "Leihverlängerung abgelehnt",
    "equipment_loan_due_soon": "Geräterückgabe steht an",
    "equipment_loan_overdue": "Geräterückgabe überfällig",
    "order_confirmed": "Bestellung bestätigt",
    "order_cancelled": "Bestellung storniert",
    "order_pickup_ready": "Bestellung abholbereit",
    "circular_notice": "Neues Rundschreiben des Vereins",
}

ROUTE_TARGET_KINDS = {
    "profile": "Persönliche Daten",
    "profile_requests": "Meine Änderungswünsche",
    "fees_own": "Meine Beiträge",
    "notification_center": "Benachrichtigungszentrale",
}
OBJECT_TARGET_KINDS = {
    "event": "Termin",
    "equipment_reservation": "Gerätereservierung",
    "equipment_loan": "Geräteausleihe",
    "order": "Bestellung",
    "fee_assessment": "Jahresabrechnung",
    "colony_year": "Jahresmeldung",
}
TARGET_KINDS = {**ROUTE_TARGET_KINDS, **OBJECT_TARGET_KINDS}


class InAppNotification(models.Model):
    """Bounded, typed in-app notice for one account; never stores content or PII.

    Display text is derived server-side from the fixed ``kind`` catalog and the
    target is resolved and re-authorized on every render. ``dedup_key`` is a
    server-side HMAC of the originating domain event, unique per account.
    """

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False, serialize=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="in_app_notifications",
    )
    kind = models.CharField(max_length=48, choices=list(NOTIFICATION_KINDS.items()))
    dedup_key = models.CharField(max_length=64)
    target_kind = models.CharField(max_length=32, choices=list(TARGET_KINDS.items()))
    target_id = models.CharField(max_length=128, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)
    hidden_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=models.Q(kind__in=list(NOTIFICATION_KINDS)),
                name="notif_kind_known",
            ),
            models.CheckConstraint(
                condition=models.Q(target_kind__in=list(TARGET_KINDS)),
                name="notif_target_kind_known",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(target_kind__in=list(ROUTE_TARGET_KINDS), target_id="")
                    | (models.Q(target_kind__in=list(OBJECT_TARGET_KINDS)) & ~models.Q(target_id=""))
                ),
                name="notif_target_pair",
            ),
            models.CheckConstraint(condition=~models.Q(dedup_key=""), name="notif_dedup_nonempty"),
            models.UniqueConstraint(fields=["user", "dedup_key"], name="notif_user_dedup_unique"),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["user", "read_at", "-created_at"], name="notif_user_read_created"),
        ]

    def __str__(self):
        return f"In-App-Benachrichtigung {self.kind} für Konto #{self.user_id}"


class InAppNotificationAuditAction(models.TextChoices):
    CREATE = "create", "Erstellt"
    READ = "read", "Gelesen"
    READ_ALL = "read_all", "Alle gelesen"
    PRUNE = "prune", "Verdrängt"
    OPT_OUT = "opt_out", "Abbestellt"
    CANCEL = "cancel", "Storniert"


UPDATE_CONFLICTS_ARG_INDEX = 2


def _update_conflicts_requested(args, kwargs):
    return bool(
        kwargs.get("update_conflicts")
        or (len(args) > UPDATE_CONFLICTS_ARG_INDEX and args[UPDATE_CONFLICTS_ARG_INDEX])
    )


class InAppNotificationAuditQuerySet(models.QuerySet):
    """Append-only audit rows; later mutation or deletion is rejected."""

    def update(self, **kwargs):
        raise ValueError("In-App-Benachrichtigungsaudit ist unveränderlich.")

    def delete(self):
        raise ValueError("In-App-Benachrichtigungsaudit ist unveränderlich.")

    def bulk_update(self, objs, fields, batch_size=None):
        raise ValueError("In-App-Benachrichtigungsaudit ist unveränderlich.")

    def bulk_create(self, objs, *args, **kwargs):
        if _update_conflicts_requested(args, kwargs):
            raise ValueError("In-App-Benachrichtigungsaudit ist unveränderlich.")
        return super().bulk_create(objs, *args, **kwargs)


class InAppNotificationAudit(models.Model):
    """Minimal append-only audit of in-app lifecycle actions without content/PII.

    ``notification_id`` intentionally is a plain UUID rather than a foreign key:
    audit evidence must survive retention pruning, deletion on opt-out or event
    cancellation and still identify the original notification.
    """

    Action = InAppNotificationAuditAction

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False, serialize=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name="in_app_notification_audits",
    )
    notification_id = models.UUIDField()
    action = models.CharField(max_length=16, choices=InAppNotificationAuditAction.choices)
    created_at = models.DateTimeField(auto_now_add=True)
    objects = InAppNotificationAuditQuerySet.as_manager()

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=models.Q(action__in=list(InAppNotificationAuditAction.values)),
                name="notif_audit_action_known",
            ),
            models.UniqueConstraint(
                fields=["notification_id", "action"], name="notif_audit_once",
            ),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["user", "created_at"], name="notif_audit_user_created"),
        ]

    def __str__(self):
        return f"In-App-Audit {self.action} für Konto #{self.user_id}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValueError("In-App-Benachrichtigungsaudit ist unveränderlich.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("In-App-Benachrichtigungsaudit ist unveränderlich.")
