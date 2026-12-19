"""Equipment inventory and reservation models (#78).

Deny-by-default scope and write authorization live in ``equipment.access`` and
``equipment.services``; this module only defines the persistent shape and the
database-level invariants (unique identity, status pairing, overlap exclusion).
"""
from typing import ClassVar
from uuid import uuid4

from django.conf import settings
from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import DateTimeRangeField, RangeOperators
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower


class EquipmentType(models.Model):
    """Category/model with an optional maximum loan duration (days)."""

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True)
    max_loan_days = models.PositiveSmallIntegerField(null=True, blank=True)
    revision = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(Lower("name"), name="equipment_type_name_ci_unique"),
            models.CheckConstraint(condition=~Q(name=""), name="equipment_type_name_nonempty"),
            models.CheckConstraint(
                condition=Q(max_loan_days__isnull=True) | Q(max_loan_days__gte=1, max_loan_days__lte=3650),
                name="equipment_type_max_loan_days_range",
            ),
        ]

    def __str__(self):
        return self.name


class EquipmentAsset(models.Model):
    """One concrete, individually numbered device."""

    class Status(models.TextChoices):
        AVAILABLE = "available", "Verfügbar"
        MAINTENANCE = "maintenance", "Wartung"
        RETIRED = "retired", "Ausgemustert"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    equipment_type = models.ForeignKey(EquipmentType, on_delete=models.PROTECT, related_name="assets")
    inventory_number = models.CharField(max_length=120)
    description = models.TextField(blank=True)
    condition = models.CharField(max_length=300, blank=True, default="")
    accessories = models.TextField(blank=True)
    storage_location = models.CharField(max_length=200, blank=True, default="")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.AVAILABLE)
    status_reason = models.CharField(max_length=300, blank=True, default="")
    max_loan_days = models.PositiveSmallIntegerField(null=True, blank=True)
    revision = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(Lower("inventory_number"), name="equipment_asset_inventory_ci_unique"),
            models.CheckConstraint(condition=~Q(inventory_number=""), name="equipment_asset_inventory_nonempty"),
            models.CheckConstraint(condition=Q(status__in=("available", "maintenance", "retired")),
                                   name="equipment_asset_status_valid"),
            models.CheckConstraint(
                condition=(Q(status="available", status_reason="")
                           | (Q(status__in=("maintenance", "retired")) & ~Q(status_reason=""))),
                name="equipment_asset_status_reason_pair",
            ),
            models.CheckConstraint(
                condition=Q(max_loan_days__isnull=True) | Q(max_loan_days__gte=1, max_loan_days__lte=3650),
                name="equipment_asset_max_loan_days_range",
            ),
        ]

    def __str__(self):
        return f"{self.equipment_type.name} · {self.inventory_number}"


class Reservation(models.Model):
    """A member request or a steward-recorded request over a half-open interval."""

    class Status(models.TextChoices):
        REQUESTED = "requested", "Angefragt"
        CONFIRMED = "confirmed", "Bestätigt"
        REJECTED = "rejected", "Abgelehnt"
        CANCELLED = "cancelled", "Storniert"

    class Source(models.TextChoices):
        MEMBER = "member", "Mitglied"
        STEWARD = "steward", "Gerätewart"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    asset = models.ForeignKey(EquipmentAsset, on_delete=models.PROTECT, related_name="reservations")
    member = models.ForeignKey("members.Member", on_delete=models.PROTECT, related_name="equipment_reservations")
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.REQUESTED)
    source = models.CharField(max_length=8, choices=Source.choices)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    decision_reason = models.CharField(max_length=300, blank=True, default="")
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                                   related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                                     related_name="+")
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancellation_reason = models.CharField(max_length=300, blank=True, default="")
    revision = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(condition=Q(ends_at__gt=models.F("starts_at")),
                                   name="equipment_reservation_time_order"),
            models.CheckConstraint(condition=Q(status__in=("requested", "confirmed", "rejected", "cancelled")),
                                   name="equipment_reservation_status_valid"),
            models.CheckConstraint(condition=Q(source__in=("member", "steward")),
                                   name="equipment_reservation_source_valid"),
            models.CheckConstraint(
                condition=(Q(status="requested", decided_by__isnull=True, decided_at__isnull=True, decision_reason="")
                           | Q(status__in=("confirmed", "rejected"), decided_by__isnull=False,
                               decided_at__isnull=False)
                           | Q(status="cancelled")),
                name="equipment_reservation_decision_pair",
            ),
            models.CheckConstraint(
                condition=((Q(status="rejected") & ~Q(decision_reason=""))
                           | ~Q(status="rejected")),
                name="equipment_reservation_reject_reason",
            ),
            models.CheckConstraint(
                condition=(Q(status="cancelled", cancelled_by__isnull=False, cancelled_at__isnull=False)
                           | (~Q(status="cancelled") & Q(cancelled_by__isnull=True, cancelled_at__isnull=True))),
                name="equipment_reservation_cancellation_pair",
            ),
            ExclusionConstraint(
                name="equipment_reservation_no_overlap",
                expressions=[
                    ("asset", RangeOperators.EQUAL),
                    (models.Func("starts_at", "ends_at", models.Value("[)"), function="TSTZRANGE",
                                 output_field=DateTimeRangeField()), RangeOperators.OVERLAPS),
                ],
                condition=Q(status="confirmed"),
            ),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["asset", "starts_at", "ends_at"], name="equip_res_asset_interval"),
            models.Index(fields=["member", "status"], name="equip_res_member_status"),
        ]

    def __str__(self):
        return f"{self.asset} · {self.starts_at:%Y-%m-%d %H:%M} · {self.get_status_display()}"


class ReservationExtension(models.Model):
    """A request to extend an existing reservation beyond its current end."""

    class Status(models.TextChoices):
        REQUESTED = "requested", "Angefragt"
        APPROVED = "approved", "Genehmigt"
        REJECTED = "rejected", "Abgelehnt"
        SUPERSEDED = "superseded", "Überholt"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    reservation = models.ForeignKey(Reservation, on_delete=models.PROTECT, related_name="extensions")
    proposed_end = models.DateTimeField()
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.REQUESTED)
    request_reason = models.CharField(max_length=300, blank=True, default="")
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                                   related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_reason = models.CharField(max_length=300, blank=True, default="")

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(condition=Q(status__in=("requested", "approved", "rejected", "superseded")),
                                   name="equipment_extension_status_valid"),
            models.CheckConstraint(
                condition=(Q(status="requested", decided_by__isnull=True, decided_at__isnull=True, decision_reason="")
                           | Q(status__in=("approved", "rejected"), decided_by__isnull=False, decided_at__isnull=False)
                           | Q(status="superseded", decided_by__isnull=True, decided_at__isnull=True)),
                name="equipment_extension_decision_pair",
            ),
            models.CheckConstraint(
                condition=((Q(status="rejected") & ~Q(decision_reason="")) | ~Q(status="rejected")),
                name="equipment_extension_reject_reason",
            ),
            models.UniqueConstraint(
                fields=("reservation",),
                condition=Q(status="requested"),
                name="equipment_extension_one_open",
            ),
        ]

    def __str__(self):
        return f"Verlängerung {self.reservation_id} bis {self.proposed_end:%Y-%m-%d %H:%M}"


class EquipmentAudit(models.Model):
    """Append-only record of real inventory/reservation changes and decisions."""

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    equipment_type = models.ForeignKey(EquipmentType, on_delete=models.PROTECT, null=True, blank=True,
                                       related_name="audit")
    asset = models.ForeignKey(EquipmentAsset, on_delete=models.PROTECT, null=True, blank=True, related_name="audit")
    reservation = models.ForeignKey(Reservation, on_delete=models.PROTECT, null=True, blank=True,
                                    related_name="audit")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    action = models.CharField(max_length=40)
    communicated_change = models.OneToOneField(
        "self", on_delete=models.PROTECT, null=True, blank=True, related_name="communication",
    )
    details = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=(Q(equipment_type__isnull=False) | Q(asset__isnull=False) | Q(reservation__isnull=False)),
                name="equipment_audit_has_target",
            ),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["asset", "created_at"], name="equip_audit_asset_created"),
            models.Index(fields=["reservation", "created_at"], name="equip_audit_res_created"),
        ]

    def __str__(self):
        return f"{self.action} · {self.created_at:%Y-%m-%d %H:%M}"


class EquipmentNotice(models.Model):
    """Manual communication task or mail-tracked delivery obligation.

    ``recipient_kind="member"`` marks an obligation to inform the member about a
    decision; delivery is either a durable outbox mail (``mail_event`` set) or a
    manual task for the steward. ``recipient_kind="steward"`` is always a manual
    steward task (e.g. a member self-cancellation of a confirmed reservation).
    """

    class Kind(models.TextChoices):
        DECISION = "decision", "Entscheidung"
        EXTENSION_DECISION = "extension_decision", "Verlängerungsentscheidung"
        CANCELLATION = "cancellation", "Stornierung"

    class RecipientKind(models.TextChoices):
        MEMBER = "member", "Mitglied"
        STEWARD = "steward", "Gerätewart"

    class State(models.TextChoices):
        PENDING = "pending", "Offen"
        DONE = "done", "Dokumentiert"
        SUPERSEDED = "superseded", "Überholt"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    reservation = models.ForeignKey(Reservation, on_delete=models.PROTECT, related_name="notices")
    decision = models.OneToOneField(EquipmentAudit, on_delete=models.PROTECT, related_name="notice")
    extension = models.OneToOneField(ReservationExtension, on_delete=models.PROTECT, null=True, blank=True)
    decision_revision = models.PositiveIntegerField()
    kind = models.CharField(max_length=20, choices=Kind.choices)
    recipient_kind = models.CharField(max_length=10, choices=RecipientKind.choices)
    state = models.CharField(max_length=12, choices=State.choices, default=State.PENDING)
    mail_event = models.UUIDField(null=True, blank=True, unique=True)
    mail_state = models.CharField(max_length=16, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    completed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                                     related_name="+")
    completed_at = models.DateTimeField(null=True, blank=True)
    note = models.CharField(max_length=300, blank=True, default="")

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(condition=Q(kind__in=("decision", "extension_decision", "cancellation")),
                                   name="equipment_notice_kind_valid"),
            models.CheckConstraint(
                condition=Q(kind="extension_decision", extension__isnull=False)
                | Q(kind__in=("decision", "cancellation"), extension__isnull=True),
                name="equipment_notice_extension_pair",
            ),
            models.CheckConstraint(condition=Q(recipient_kind__in=("member", "steward")),
                                   name="equipment_notice_recipient_valid"),
            models.CheckConstraint(condition=Q(state__in=("pending", "done", "superseded")),
                                   name="equipment_notice_state_valid"),
            models.CheckConstraint(
                condition=((Q(state="done", completed_by__isnull=False, completed_at__isnull=False)
                            & ~Q(note=""))
                           | Q(state__in=("pending", "superseded"), completed_by__isnull=True,
                               completed_at__isnull=True, note="")),
                name="equipment_notice_evidence_pair",
            ),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["state", "recipient_kind"], name="equipment_notice_open"),
        ]

    def __str__(self):
        return f"{self.get_kind_display()} · {self.get_recipient_kind_display()} · {self.get_state_display()}"
