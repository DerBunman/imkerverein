"""Equipment inventory, reservation and loan models (#78/#87).

Deny-by-default scope and write authorization live in ``equipment.access`` and
``equipment.services``; this module only defines the persistent shape and the
database-level invariants (unique identity, status pairing, overlap exclusion,
one active loan per asset, append-only loan history).
"""
from typing import ClassVar
from uuid import uuid4

from django.conf import settings
from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import DateTimeRangeField, RangeOperators
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Lower
from django.utils import timezone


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
    public_location = models.CharField(max_length=200, blank=True, default="")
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


class Loan(models.Model):
    """Actual handover of one asset to one member; at most one active per asset."""

    class Status(models.TextChoices):
        ACTIVE = "active", "Ausgeliehen"
        RETURNED = "returned", "Zurückgegeben"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    asset = models.ForeignKey(EquipmentAsset, on_delete=models.PROTECT, related_name="loans")
    member = models.ForeignKey("members.Member", on_delete=models.PROTECT, related_name="equipment_loans")
    reservation = models.ForeignKey(Reservation, on_delete=models.PROTECT, null=True, blank=True,
                                    related_name="loans")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE)
    issued_at = models.DateTimeField()
    due_at = models.DateTimeField()
    returned_at = models.DateTimeField(null=True, blank=True)
    issued_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    returned_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                                    related_name="+")
    issue_condition = models.CharField(max_length=300, blank=True, default="")
    issue_accessories = models.TextField(blank=True, default="")
    issue_note = models.CharField(max_length=300, blank=True, default="")
    return_condition = models.CharField(max_length=300, blank=True, default="")
    return_accessories = models.TextField(blank=True, default="")
    return_note = models.CharField(max_length=300, blank=True, default="")
    return_location = models.CharField(max_length=200, blank=True, default="")
    revision = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(condition=Q(due_at__gt=F("issued_at")),
                                   name="equipment_loan_due_after_issue"),
            models.CheckConstraint(condition=Q(status__in=("active", "returned")),
                                   name="equipment_loan_status_valid"),
            models.CheckConstraint(
                condition=(Q(status="active", returned_at__isnull=True, returned_by__isnull=True,
                             return_condition="", return_accessories="", return_note="", return_location="")
                           | Q(status="returned", returned_at__isnull=False, returned_by__isnull=False)),
                name="equipment_loan_return_pair",
            ),
            models.UniqueConstraint(
                fields=("asset",),
                condition=Q(status="active"),
                name="equipment_loan_one_active_per_asset",
            ),
            models.UniqueConstraint(
                fields=("reservation",),
                condition=Q(reservation__isnull=False),
                name="equipment_loan_reservation_unique",
            ),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["asset", "status"], name="equipment_loan_asset_status"),
            models.Index(fields=["member", "status"], name="equipment_loan_member_status"),
            models.Index(fields=["status", "due_at"], name="equipment_loan_overdue"),
        ]

    def __str__(self):
        return f"{self.asset} · {self.member} · {self.get_status_display()}"

    @property
    def is_overdue(self):
        return self.status == "active" and self.due_at < timezone.now()


class LoanEventQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValueError("Die Leihhistorie ist unveränderlich.")

    def delete(self):
        raise ValueError("Die Leihhistorie ist unveränderlich.")


class LoanEvent(models.Model):
    """Append-only immutable timeline of one loan; never updated or deleted."""

    class Action(models.TextChoices):
        ISSUED = "issued", "Ausgabe dokumentiert"
        EXTENSION_REQUESTED = "extension_requested", "Verlängerung beantragt"
        EXTENSION_APPROVED = "extension_approved", "Verlängerung genehmigt"
        EXTENSION_REJECTED = "extension_rejected", "Verlängerung abgelehnt"
        EXTENSION_SUPERSEDED = "extension_superseded", "Verlängerung überholt"
        TRANSFER_REPORTED = "transfer_reported", "Weiterverleihung gemeldet"
        TRANSFER_PHONE_RECORDED = "transfer_phone_recorded", "Telefonische Weiterverleihung dokumentiert"
        TRANSFER_ACCEPTED = "transfer_accepted", "Übernahme durch neues Mitglied bestätigt"
        TRANSFER_OFFLINE_CONFIRMED = "transfer_offline_confirmed", "Übernahme durch Gerätewart dokumentiert"
        TRANSFER_APPROVED = "transfer_approved", "Weiterverleihung durch Gerätewart bestätigt"
        TRANSFER_REJECTED = "transfer_rejected", "Weiterverleihung abgelehnt"
        TRANSFER_CANCELLED = "transfer_cancelled", "Weiterverleihung abgebrochen"
        RETURNED = "returned", "Rückgabe dokumentiert"
        DUE_SOON_REMINDER = "due_soon_reminder", "Fälligkeitserinnerung vorgemerkt"
        OVERDUE_REMINDER = "overdue_reminder", "Überfälligkeitserinnerung vorgemerkt"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    loan = models.ForeignKey(Loan, on_delete=models.PROTECT, related_name="events")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                              related_name="+")
    action = models.CharField(max_length=32, choices=Action.choices)
    details = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = LoanEventQuerySet.as_manager()

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=Q(action__in=(
                    "issued", "extension_requested", "extension_approved",
                    "extension_rejected", "extension_superseded",
                    "transfer_reported", "transfer_phone_recorded", "transfer_accepted",
                    "transfer_offline_confirmed", "transfer_approved", "transfer_rejected",
                    "transfer_cancelled", "returned", "due_soon_reminder", "overdue_reminder",
                )),
                name="equipment_loan_event_action_valid",
            ),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["loan", "created_at"], name="equipment_loan_event_timeline"),
        ]

    def __str__(self):
        return f"{self.get_action_display()} · {self.created_at:%Y-%m-%d %H:%M}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValueError("Die Leihhistorie ist unveränderlich.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Die Leihhistorie ist unveränderlich.")


class LoanExtension(models.Model):
    """Member/steward request to extend the due date of an active loan."""

    class Status(models.TextChoices):
        REQUESTED = "requested", "Angefragt"
        APPROVED = "approved", "Genehmigt"
        REJECTED = "rejected", "Abgelehnt"
        SUPERSEDED = "superseded", "Überholt"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    loan = models.ForeignKey(Loan, on_delete=models.PROTECT, related_name="extensions")
    proposed_due_at = models.DateTimeField()
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.REQUESTED)
    request_reason = models.CharField(max_length=300, blank=True, default="")
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                                   related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_reason = models.CharField(max_length=300, blank=True, default="")
    revision = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(condition=Q(status__in=("requested", "approved", "rejected", "superseded")),
                                   name="equipment_loan_extension_status_valid"),
            models.CheckConstraint(
                condition=(Q(status="requested", decided_by__isnull=True, decided_at__isnull=True,
                             decision_reason="")
                           | Q(status__in=("approved", "rejected"), decided_by__isnull=False,
                               decided_at__isnull=False)
                           | Q(status="superseded", decided_by__isnull=True, decided_at__isnull=True)),
                name="equipment_loan_extension_decision_pair",
            ),
            models.CheckConstraint(
                condition=((Q(status="rejected") & ~Q(decision_reason="")) | ~Q(status="rejected")),
                name="equipment_loan_extension_reject_reason",
            ),
            models.UniqueConstraint(
                fields=("loan",),
                condition=Q(status="requested"),
                name="equipment_loan_extension_one_open",
            ),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["loan", "created_at"], name="equipment_loan_ext_timeline"),
        ]

    def __str__(self):
        return f"Leihverlängerung {self.loan_id} bis {self.proposed_due_at:%Y-%m-%d %H:%M}"


class LoanTransfer(models.Model):
    """Reported member-to-member transfer awaiting target and steward confirmation.

    Responsibility remains with ``from_member`` until an authorized steward
    approves the transfer. Approval changes the active loan's responsible member
    without changing its due date.
    """

    class Status(models.TextChoices):
        PENDING = "pending", "Wartet auf Bestätigung des neuen Ausleihers"
        ACCEPTED = "accepted", "Vom neuen Ausleiher bestätigt"
        APPROVED = "approved", "Vom Gerätewart bestätigt"
        REJECTED = "rejected", "Abgelehnt"
        CANCELLED = "cancelled", "Abgebrochen"

    class Source(models.TextChoices):
        WEB = "web", "Webseite"
        PHONE = "phone", "Telefonisch"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    loan = models.ForeignKey(Loan, on_delete=models.PROTECT, related_name="transfers")
    from_member = models.ForeignKey("members.Member", on_delete=models.PROTECT,
                                    related_name="equipment_transfers_out")
    to_member = models.ForeignKey("members.Member", on_delete=models.PROTECT,
                                  related_name="equipment_transfers_in")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    source = models.CharField(max_length=8, choices=Source.choices)
    due_at = models.DateTimeField(null=True, blank=True)
    reported_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    note = models.CharField(max_length=300, blank=True, default="")
    confirmed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                                     related_name="+")
    confirmed_at = models.DateTimeField(null=True, blank=True)
    confirmed_offline = models.BooleanField(default=False)
    confirmation_note = models.CharField(max_length=300, blank=True, default="")
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                                   related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_reason = models.CharField(max_length=300, blank=True, default="")
    cancelled_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                                     related_name="+")
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancellation_reason = models.CharField(max_length=300, blank=True, default="")
    revision = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=Q(status__in=("pending", "accepted", "approved", "rejected", "cancelled")),
                name="equipment_loan_transfer_status_valid",
            ),
            models.CheckConstraint(
                condition=Q(source__in=("web", "phone")),
                name="equipment_loan_transfer_source_valid",
            ),
            models.CheckConstraint(
                condition=~Q(from_member=F("to_member")),
                name="equipment_loan_transfer_members_distinct",
            ),
            models.CheckConstraint(
                condition=(
                    Q(status__in=("pending", "accepted", "cancelled"), decided_by__isnull=True,
                      decided_at__isnull=True, decision_reason="")
                    | Q(status="approved", decided_by__isnull=False, decided_at__isnull=False,
                        decision_reason="")
                    | (Q(status="rejected", decided_by__isnull=False, decided_at__isnull=False)
                       & ~Q(decision_reason=""))
                ),
                name="equipment_loan_transfer_decision_pair",
            ),
            models.CheckConstraint(
                condition=(
                    Q(status="pending", confirmed_by__isnull=True, confirmed_at__isnull=True)
                    | (Q(status__in=("accepted", "approved"))
                       & Q(confirmed_by__isnull=False, confirmed_at__isnull=False))
                    | Q(status__in=("rejected", "cancelled"))
                ),
                name="equipment_loan_transfer_confirmation_pair",
            ),
            models.CheckConstraint(
                condition=(
                    Q(confirmed_offline=False, confirmation_note="")
                    | (Q(confirmed_offline=True,
                         status__in=("accepted", "approved", "rejected", "cancelled"),
                         confirmed_by__isnull=False, confirmed_at__isnull=False)
                       & ~Q(confirmation_note=""))
                ),
                name="equipment_loan_transfer_offline_evidence",
            ),
            models.CheckConstraint(
                condition=(
                    Q(status="cancelled", cancelled_by__isnull=False, cancelled_at__isnull=False)
                    | (~Q(status="cancelled")
                       & Q(cancelled_by__isnull=True, cancelled_at__isnull=True))
                ),
                name="equipment_loan_transfer_cancellation_pair",
            ),
            models.UniqueConstraint(
                fields=("loan",),
                condition=Q(status__in=("pending", "accepted")),
                name="equipment_loan_transfer_one_open",
            ),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["loan", "created_at"], name="equip_loan_transfer_time"),
            models.Index(fields=["to_member", "status"], name="equip_loan_transfer_in"),
        ]

    def __str__(self):
        return f"Weiterverleihung {self.loan_id} · {self.get_status_display()}"


class EquipmentAudit(models.Model):
    """Append-only record of real inventory/reservation/loan changes and decisions."""

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    equipment_type = models.ForeignKey(EquipmentType, on_delete=models.PROTECT, null=True, blank=True,
                                       related_name="audit")
    asset = models.ForeignKey(EquipmentAsset, on_delete=models.PROTECT, null=True, blank=True, related_name="audit")
    reservation = models.ForeignKey(Reservation, on_delete=models.PROTECT, null=True, blank=True,
                                    related_name="audit")
    loan = models.ForeignKey(Loan, on_delete=models.PROTECT, null=True, blank=True, related_name="audit")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                              related_name="+")
    action = models.CharField(max_length=40)
    communicated_change = models.OneToOneField(
        "self", on_delete=models.PROTECT, null=True, blank=True, related_name="communication",
    )
    details = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=(Q(equipment_type__isnull=False) | Q(asset__isnull=False)
                           | Q(reservation__isnull=False) | Q(loan__isnull=False)),
                name="equipment_audit_has_target",
            ),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["asset", "created_at"], name="equip_audit_asset_created"),
            models.Index(fields=["reservation", "created_at"], name="equip_audit_res_created"),
            models.Index(fields=["loan", "created_at"], name="equip_audit_loan_created"),
        ]

    def __str__(self):
        return f"{self.action} · {self.created_at:%Y-%m-%d %H:%M}"


class EquipmentNotice(models.Model):
    """Manual communication task or mail-tracked delivery obligation.

    ``recipient_kind="member"`` marks an obligation to inform the member about a
    decision; delivery is either a durable outbox mail (``mail_event`` set) or a
    manual task for the steward. ``recipient_kind="steward"`` is always a manual
    steward task (e.g. a member self-cancellation of a confirmed reservation).
    Reservation notices keep their #78 decision/extension binding; loan notices
    bind to the loan and optional loan extension; the single overdue reminder is
    bound to the loan without a decision audit.
    """

    class Kind(models.TextChoices):
        DECISION = "decision", "Entscheidung"
        EXTENSION_DECISION = "extension_decision", "Verlängerungsentscheidung"
        CANCELLATION = "cancellation", "Stornierung"
        LOAN_ISSUED = "loan_issued", "Geräteausgabe"
        LOAN_RETURNED = "loan_returned", "Geräterückgabe"
        LOAN_EXTENSION_DECISION = "loan_extension_decision", "Leihverlängerungsentscheidung"
        LOAN_DUE_SOON = "loan_due_soon", "Fälligkeitserinnerung"
        LOAN_OVERDUE = "loan_overdue", "Überfälligkeitserinnerung"

    class RecipientKind(models.TextChoices):
        MEMBER = "member", "Mitglied"
        STEWARD = "steward", "Gerätewart"

    class State(models.TextChoices):
        PENDING = "pending", "Offen"
        DONE = "done", "Dokumentiert"
        SUPERSEDED = "superseded", "Überholt"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    reservation = models.ForeignKey(Reservation, on_delete=models.PROTECT, null=True, blank=True,
                                    related_name="notices")
    loan = models.ForeignKey(Loan, on_delete=models.PROTECT, null=True, blank=True, related_name="notices")
    member = models.ForeignKey("members.Member", on_delete=models.PROTECT, related_name="equipment_notices")
    decision = models.OneToOneField(EquipmentAudit, on_delete=models.PROTECT, null=True, blank=True,
                                    related_name="notice")
    extension = models.OneToOneField(ReservationExtension, on_delete=models.PROTECT, null=True, blank=True)
    loan_extension = models.OneToOneField(LoanExtension, on_delete=models.PROTECT, null=True, blank=True,
                                          related_name="notice")
    decision_revision = models.PositiveIntegerField()
    reminder_due_at = models.DateTimeField(null=True, blank=True)
    reminder_scheduled_for = models.DateTimeField(null=True, blank=True)
    legacy_reminder = models.BooleanField(default=False)
    kind = models.CharField(max_length=32, choices=Kind.choices)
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
            models.CheckConstraint(
                condition=Q(kind__in=("decision", "extension_decision", "cancellation", "loan_issued",
                                      "loan_returned", "loan_extension_decision", "loan_due_soon",
                                      "loan_overdue")),
                name="equipment_notice_kind_valid",
            ),
            models.CheckConstraint(
                condition=(
                    (Q(reservation__isnull=False, loan__isnull=True, decision__isnull=False,
                       loan_extension__isnull=True,
                       kind__in=("decision", "extension_decision", "cancellation"))
                     & (Q(kind="extension_decision", extension__isnull=False)
                        | Q(kind__in=("decision", "cancellation"), extension__isnull=True)))
                    | (Q(reservation__isnull=True, loan__isnull=False, extension__isnull=True)
                       & (Q(kind__in=("loan_issued", "loan_returned"), loan_extension__isnull=True,
                            decision__isnull=False)
                          | Q(kind="loan_extension_decision", loan_extension__isnull=False,
                              decision__isnull=False)
                          | Q(kind__in=("loan_due_soon", "loan_overdue"),
                              loan_extension__isnull=True, decision__isnull=True,
                              reminder_due_at__isnull=False, reminder_scheduled_for__isnull=False)))
                ),
                name="equipment_notice_binding",
            ),
            models.CheckConstraint(
                condition=(
                    (Q(kind__in=("loan_due_soon", "loan_overdue"))
                     & Q(reminder_due_at__isnull=False, reminder_scheduled_for__isnull=False))
                    | (~Q(kind__in=("loan_due_soon", "loan_overdue"))
                       & Q(reminder_due_at__isnull=True, reminder_scheduled_for__isnull=True))
                ),
                name="equipment_notice_reminder_fields_pair",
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
            models.UniqueConstraint(
                fields=("loan", "member", "reminder_due_at"),
                condition=Q(kind="loan_due_soon") & ~Q(state="superseded"),
                name="equipment_notice_one_due_soon_per_cycle",
            ),
            models.UniqueConstraint(
                fields=("loan", "member", "reminder_due_at", "reminder_scheduled_for"),
                condition=Q(kind="loan_overdue") & ~Q(state="superseded"),
                name="equipment_notice_one_overdue_per_cycle",
            ),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["state", "recipient_kind"], name="equipment_notice_open"),
        ]

    def __str__(self):
        return f"{self.get_kind_display()} · {self.get_recipient_kind_display()} · {self.get_state_display()}"


class EquipmentReminderSettings(models.Model):
    """Global reminder timing configured by authorized loan administration."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    due_soon_hours = models.PositiveSmallIntegerField(default=24)
    overdue_repeat_days = models.PositiveSmallIntegerField(default=7)
    revision = models.PositiveIntegerField(default=0)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(condition=Q(id=1), name="equipment_reminder_settings_singleton"),
            models.CheckConstraint(
                condition=Q(due_soon_hours__gte=1, due_soon_hours__lte=168),
                name="equipment_reminder_due_soon_hours_range",
            ),
            models.CheckConstraint(
                condition=Q(overdue_repeat_days__gte=1, overdue_repeat_days__lte=30),
                name="equipment_reminder_repeat_days_range",
            ),
        ]

    def __str__(self):
        return f"Erinnerungen: {self.due_soon_hours} h vorher, alle {self.overdue_repeat_days} Tage"


class EquipmentReminderSettingsAudit(models.Model):
    """Append-only audit of global reminder timing changes."""

    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    revision = models.PositiveIntegerField(unique=True)
    before = models.JSONField(default=dict)
    after = models.JSONField(default=dict)
    changed_fields = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Erinnerungseinstellungen Stand {self.revision}"


class EquipmentExportRun(models.Model):
    """Minimal audit of a generated equipment export; no search text or PII."""

    class Kind(models.TextChoices):
        INVENTORY = "inventory", "Inventar"
        LOANS = "loans", "Ausleihen"

    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    kind = models.CharField(max_length=16, choices=Kind.choices)
    row_count = models.PositiveIntegerField()
    columns = models.JSONField(default=list)
    filtered = models.BooleanField(default=False)
    status_filter = models.CharField(max_length=16, blank=True, default="")

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=Q(kind__in=("inventory", "loans")),
                name="equipment_export_run_kind_valid",
            ),
        ]

    def __str__(self):
        return f"{self.get_kind_display()}export · {self.row_count} Zeilen"
