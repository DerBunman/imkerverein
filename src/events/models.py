from typing import ClassVar
from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import Q


class EventSeries(models.Model):
    """Stable identity for a bounded set of separately addressable occurrences."""

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    frequency = models.CharField(max_length=8, default="weekly", choices=[
        ("daily", "Täglich"), ("weekly", "Wöchentlich"), ("monthly", "Monatlich"), ("yearly", "Jährlich"),
    ])
    limit_count = models.PositiveSmallIntegerField(null=True, blank=True)
    until_date = models.DateField(null=True, blank=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=Q(frequency__in=("daily", "weekly", "monthly", "yearly")),
                name="event_series_frequency_valid",
            ),
            models.CheckConstraint(
                condition=Q(limit_count__isnull=True) | Q(until_date__isnull=True),
                name="event_series_one_limit",
            ),
            models.CheckConstraint(
                condition=Q(limit_count__isnull=True) | Q(limit_count__gte=1, limit_count__lte=100),
                name="event_series_count_range",
            ),
        ]


class Event(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    title = models.CharField(max_length=200)
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    audience = models.CharField(max_length=10, choices=[
        ("public", "Öffentlich"), ("member", "Mitglieder"), ("board", "Vorstand"),
    ])
    published = models.BooleanField(default=False)
    cancelled = models.BooleanField(default=False)
    capacity = models.PositiveIntegerField()
    reminder_enabled = models.BooleanField(default=False)
    reminder_hours = models.PositiveSmallIntegerField(null=True, blank=True)
    reminder_version = models.PositiveIntegerField(default=0)
    revision = models.PositiveIntegerField(default=0)
    series = models.ForeignKey(EventSeries, on_delete=models.PROTECT, null=True, blank=True,
                               related_name="occurrences")
    series_position = models.PositiveSmallIntegerField(null=True, blank=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(condition=Q(ends_at__gt=models.F("starts_at")), name="event_time_order"),
            models.CheckConstraint(condition=Q(capacity__gt=0), name="event_capacity_positive"),
            models.CheckConstraint(condition=Q(audience__in=("public", "member", "board")), name="event_audience_valid"),
            models.CheckConstraint(condition=~Q(title=""), name="event_title_nonempty"),
            models.CheckConstraint(
                condition=(Q(series__isnull=True, series_position__isnull=True)
                           | Q(series__isnull=False, series_position__isnull=False, series_position__gt=0)),
                name="event_series_position_pair",
            ),
            models.CheckConstraint(
                condition=(Q(reminder_enabled=False, reminder_hours__isnull=True)
                           | Q(reminder_enabled=True, reminder_hours__isnull=False,
                               reminder_hours__gte=1, reminder_hours__lte=168)),
                name="event_reminder_pair",
            ),
            models.UniqueConstraint(fields=("series", "series_position"), name="event_series_position_unique"),
        ]


class Registration(models.Model):
    event = models.ForeignKey(Event, on_delete=models.PROTECT, related_name="registrations")
    member = models.ForeignKey("members.Member", on_delete=models.PROTECT)
    state = models.CharField(max_length=12, choices=[
        ("confirmed", "Bestätigt"), ("waiting", "Warteliste"), ("cancelled", "Abgemeldet"),
    ])
    created_at = models.DateTimeField(auto_now_add=True)
    generation = models.PositiveIntegerField(default=0)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=("event", "member"), name="event_one_registration_member"),
            models.CheckConstraint(condition=Q(state__in=("confirmed", "waiting", "cancelled")), name="event_registration_state_valid"),
        ]


class GuestRegistration(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    event = models.ForeignKey(Event, on_delete=models.PROTECT, related_name="guests")
    name = models.CharField(max_length=200)
    email = models.EmailField(null=True, blank=True)
    state = models.CharField(max_length=12, choices=[("confirmed", "Bestätigt"), ("cancelled", "Abgemeldet")])
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(condition=Q(state__in=("confirmed", "cancelled")), name="event_guest_state_valid"),
            models.CheckConstraint(condition=~Q(name=""), name="event_guest_name_nonempty"),
        ]


class EventAudit(models.Model):
    event = models.ForeignKey(Event, on_delete=models.PROTECT, related_name="audit")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    member = models.ForeignKey("members.Member", on_delete=models.PROTECT, null=True)
    action = models.CharField(max_length=40)
    details = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)


class ManualNotice(models.Model):
    event = models.ForeignKey(Event, on_delete=models.PROTECT, related_name="manual_notices")
    registration = models.ForeignKey(Registration, on_delete=models.PROTECT, null=True, blank=True)
    guest = models.ForeignKey(GuestRegistration, on_delete=models.PROTECT, null=True, blank=True)
    mail_event = models.UUIDField(null=True, blank=True)
    mail_state = models.CharField(max_length=16, blank=True, default="")
    kind = models.CharField(max_length=20, choices=[
        ("promotion", "Nachgerückt"), ("cancellation", "Termin abgesagt"), ("change", "Termin geändert"),
        ("confirmation", "Bestätigt"), ("removal", "Abgemeldet"), ("reminder", "Erinnerung"),
        ("guest", "Gast bestätigt"), ("guest_removal", "Gast abgemeldet"),
    ])
    state = models.CharField(max_length=12, default="pending", choices=[
        ("pending", "Offen"), ("done", "Dokumentiert"), ("superseded", "Überholt"),
    ])
    created_at = models.DateTimeField(auto_now_add=True)
    occasion_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    occurred_on = models.DateField(null=True, blank=True)
    delivered_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True)
    method = models.CharField(max_length=12, blank=True, default="")
    note = models.CharField(max_length=300, blank=True, default="")

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=(Q(registration__isnull=False, guest__isnull=True)
                           | Q(registration__isnull=True, guest__isnull=False)),
                name="event_notice_one_recipient",
            ),
            models.CheckConstraint(
                condition=(Q(state="done", delivered_at__isnull=False, delivered_by__isnull=False,
                             occurred_on__isnull=False)
                           | Q(state__in=("pending", "superseded"), delivered_at__isnull=True,
                               delivered_by__isnull=True, occurred_on__isnull=True)),
                name="event_notice_evidence_pair",
            ),
        ]


class EventNoticeBatch(models.Model):
    """Durable, bounded snapshot of one large delivery occasion (>50 recipients).

    Created atomically with the domain state change (cancellation or change) so
    that a crash or retry can never lose a required recipient or re-send an old
    one. Items are materialized into normal outbox/manual-notice records later,
    in bounded, idempotent, keyset-ordered steps under transaction locks.
    """

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    occasion = models.CharField(max_length=24, choices=[
        ("event_cancel", "Absage"), ("event_change", "Änderung"),
    ])
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    anchor = models.ForeignKey(Event, on_delete=models.PROTECT, related_name="notice_batches")
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=Q(occasion__in=("event_cancel", "event_change")),
                name="event_batch_occasion_valid",
            ),
        ]


class EventNoticeBatchItem(models.Model):
    """One recipient snapshot inside a batch; processed lazily and idempotently."""

    batch = models.ForeignKey(EventNoticeBatch, on_delete=models.PROTECT, related_name="items")
    event = models.ForeignKey(Event, on_delete=models.PROTECT, related_name="+")
    registration = models.ForeignKey(Registration, on_delete=models.PROTECT, null=True, blank=True,
                                     related_name="+")
    guest = models.ForeignKey(GuestRegistration, on_delete=models.PROTECT, null=True, blank=True,
                              related_name="+")
    generation = models.PositiveIntegerField(null=True, blank=True)
    revision = models.PositiveIntegerField(null=True, blank=True)
    audit = models.ForeignKey(EventAudit, on_delete=models.PROTECT, related_name="+")
    position = models.PositiveBigIntegerField()
    processed_at = models.DateTimeField(null=True, blank=True)
    deferred_at = models.DateTimeField(null=True, blank=True)
    notice = models.ForeignKey(ManualNotice, on_delete=models.PROTECT, null=True, blank=True,
                               related_name="+")

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=(Q(registration__isnull=False, guest__isnull=True, generation__isnull=False)
                           | Q(registration__isnull=True, guest__isnull=False, generation__isnull=True)),
                name="event_batch_item_one_recipient",
            ),
            models.UniqueConstraint(fields=("batch", "position"), name="event_batch_item_position_unique"),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["batch", "processed_at", "position"], name="event_batch_item_open"),
        ]


class CalendarFeedToken(models.Model):
    """One revocable digest per bound member; never persist the bearer value."""

    member = models.OneToOneField("members.Member", on_delete=models.PROTECT)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    mfa_epoch = models.PositiveBigIntegerField(null=True, editable=False)
    mfa_device_id_at_issue = models.PositiveBigIntegerField(null=True, editable=False)
    digest = models.CharField(max_length=64, unique=True, null=True, blank=True)
    revision = models.PositiveIntegerField(default=0)
    issued_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=(Q(digest__isnull=False, revoked_at__isnull=True)
                           | Q(digest__isnull=True, revoked_at__isnull=False)),
                name="event_feed_token_state",
            ),
        ]


class CalendarFeedAudit(models.Model):
    member = models.ForeignKey("members.Member", on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    action = models.CharField(max_length=16)
    revision = models.PositiveIntegerField()
    operation_id = models.UUIDField(unique=True, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class EventReminder(models.Model):
    """One durable reminder obligation per confirmed registration and event revision.

    The reminder is scheduled lazily once its due time arrives, so a time or
    series change that bumps the event revision, a re-registration that bumps
    the registration generation, or a reminder-configuration change that bumps
    ``Event.reminder_version`` can never re-send a stale reminder. The delivery
    obligation itself (mail or manual task) lives on ``ManualNotice``.
    """

    event = models.ForeignKey(Event, on_delete=models.PROTECT, related_name="reminders")
    registration = models.ForeignKey(Registration, on_delete=models.PROTECT, related_name="reminders")
    generation = models.PositiveIntegerField()
    revision = models.PositiveIntegerField()
    reminder_version = models.PositiveIntegerField(default=0)
    due_at = models.DateTimeField()
    mail_event = models.UUIDField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(
                fields=("registration", "generation", "revision", "reminder_version"),
                name="event_reminder_once",
            ),
        ]
