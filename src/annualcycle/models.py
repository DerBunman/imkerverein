import uuid
from typing import ClassVar

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from accounts.permissions import PermissionCode


class Process(models.TextChoices):
    COLONY_REPORT = "colony_report", "Völkermeldung"
    FEE_TARIFF_ASSESSMENT = "fee_tariff_assessment", "Beitragstarif und Abrechnung"
    ASSOCIATION_REPORT_REMITTANCE = "association_report_remittance", "Verbandsmeldung und Abführung"
    CASH_CLOSE_AUDIT = "cash_close_audit", "Kassenabschluss und Prüfung"
    ANNUAL_REPORT_MEETING = "annual_report_meeting", "Jahresbericht und Mitgliederversammlung"


PROCESS_CHOICES = list(Process.choices)


class ImmutableAuditQuerySet(models.QuerySet):
    message = "Jahresablauf-Protokolle sind unveränderlich."

    def update(self, **kwargs):
        if self.exists():
            raise ValueError(self.message)
        return super().update(**kwargs)

    def delete(self):
        if self.exists():
            raise ValueError(self.message)
        return super().delete()

    def bulk_update(self, objs, fields, batch_size=None):
        if any(obj.pk is not None for obj in objs):
            raise ValueError(self.message)
        return super().bulk_update(objs, fields, batch_size=batch_size)

    def bulk_create(self, objs, *args, **kwargs):
        if kwargs.get("update_conflicts"):
            raise ValueError(self.message)
        return super().bulk_create(objs, *args, **kwargs)


class AnnualCycleVersionQuerySet(models.QuerySet):
    message = "Aktive und abgelöste Jahresablauf-Versionen sind unveränderlich."

    def update(self, **kwargs):
        if self.exclude(state=AnnualCycleVersion.State.DRAFT).exists():
            raise ValueError(self.message)
        if "state" in kwargs:
            raise ValueError("Statuswechsel nur über den Aktivierungsservice.")
        return super().update(**kwargs)

    def delete(self):
        if self.exclude(state=AnnualCycleVersion.State.DRAFT).exists():
            raise ValueError(self.message)
        return super().delete()

    def bulk_update(self, objs, fields, batch_size=None):
        objs = list(objs)
        ids = {obj.pk for obj in objs if obj.pk is not None}
        if self.model.objects.filter(pk__in=ids).exclude(
            state=AnnualCycleVersion.State.DRAFT,
        ).exists():
            raise ValueError(self.message)
        if "state" in fields:
            raise ValueError("Statuswechsel nur über den Aktivierungsservice.")
        return super().bulk_update(objs, fields, batch_size=batch_size)

    def bulk_create(self, objs, *args, **kwargs):
        if kwargs.get("update_conflicts"):
            raise ValueError(self.message)
        return super().bulk_create(objs, *args, **kwargs)


class AnnualCycleVersion(models.Model):
    """Versioned annual plan; a new year/version never approves business processes."""

    class State(models.TextChoices):
        DRAFT = "draft", "Entwurf"
        ACTIVE = "active", "Aktiv"
        SUPERSEDED = "superseded", "Abgelöst"

    year = models.PositiveSmallIntegerField(db_index=True)
    version = models.PositiveIntegerField()
    state = models.CharField(max_length=12, choices=State.choices, default=State.DRAFT)
    based_on = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="derived_versions",
    )
    submission_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    reason = models.CharField(max_length=300, blank=True, default="")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    activated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
    )
    activated_at = models.DateTimeField(null=True, blank=True)
    objects = AnnualCycleVersionQuerySet.as_manager()

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["year", "version"], name="annualcycle_year_version_unique"),
            models.UniqueConstraint(
                fields=["year"], condition=models.Q(state="active"),
                name="annualcycle_one_active_per_year",
            ),
            models.CheckConstraint(
                condition=models.Q(year__gte=1900, year__lte=9999, version__gte=1),
                name="annualcycle_version_range",
            ),
            models.CheckConstraint(
                condition=models.Q(state__in=["draft", "active", "superseded"]),
                name="annualcycle_state_valid",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(state="draft", activated_at__isnull=True, activated_by__isnull=True)
                    | models.Q(state__in=["active", "superseded"],
                               activated_at__isnull=False, activated_by__isnull=False)
                ),
                name="annualcycle_activation_pair",
            ),
        ]

    def __str__(self):
        return f"Jahresablauf {self.year} / Version {self.version}"

    _IMMUTABLE_FIELDS = (
        "year", "version", "based_on_id", "submission_id", "reason", "created_by_id",
        "created_at", "activated_by_id", "activated_at",
    )

    def save(self, *args, **kwargs):
        if self._state.adding:
            return super().save(*args, **kwargs)
        previous = type(self).objects.filter(pk=self.pk).values(
            "state", *self._IMMUTABLE_FIELDS,
        ).first()
        if previous is not None:
            if previous["state"] == self.State.SUPERSEDED:
                raise ValueError("Abgelöste Jahresablauf-Versionen sind unveränderlich.")
            if previous["state"] == self.State.ACTIVE:
                unchanged = all(getattr(self, field) == previous[field] for field in self._IMMUTABLE_FIELDS)
                if self.state != self.State.SUPERSEDED or not unchanged:
                    raise ValueError("Aktive Jahresablauf-Versionen sind unveränderlich.")
            elif previous["state"] == self.State.DRAFT and self.state == self.State.SUPERSEDED:
                raise ValueError("Nur aktive Versionen können abgelöst werden.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.state != self.State.DRAFT or type(self).objects.filter(pk=self.pk).exclude(
            state=self.State.DRAFT,
        ).exists():
            raise ValueError("Aktive und abgelöste Jahresablauf-Versionen sind unveränderlich.")
        return super().delete(*args, **kwargs)


class AnnualCycleStepQuerySet(models.QuerySet):
    message = "Nur Entwürfe des Jahresablaufs können geändert werden."

    def update(self, **kwargs):
        if self.exclude(version__state=AnnualCycleVersion.State.DRAFT).exists():
            raise ValueError(self.message)
        target = kwargs.get("version_id", kwargs.get("version"))
        if target is not None:
            target_id = getattr(target, "pk", target)
            if not AnnualCycleVersion.objects.filter(
                pk=target_id, state=AnnualCycleVersion.State.DRAFT,
            ).exists():
                raise ValueError(self.message)
        return super().update(**kwargs)

    def delete(self):
        if self.exclude(version__state=AnnualCycleVersion.State.DRAFT).exists():
            raise ValueError(self.message)
        return super().delete()

    def bulk_update(self, objs, fields, batch_size=None):
        objs = list(objs)
        versions = {obj.version_id for obj in objs if obj.pk is not None}
        if AnnualCycleVersion.objects.filter(
            pk__in=versions,
        ).exclude(state=AnnualCycleVersion.State.DRAFT).exists():
            raise ValueError(self.message)
        if "version" in fields or "version_id" in fields:
            stored_versions = set(
                AnnualCycleStep.objects.filter(
                    pk__in=[obj.pk for obj in objs if obj.pk is not None],
                ).values_list("version_id", flat=True),
            )
            targets = stored_versions | {
                obj.version_id for obj in objs if obj.pk is not None
            }
            if AnnualCycleVersion.objects.filter(pk__in=targets).exclude(
                state=AnnualCycleVersion.State.DRAFT,
            ).exists():
                raise ValueError(self.message)
        return super().bulk_update(objs, fields, batch_size=batch_size)

    def bulk_create(self, objs, *args, **kwargs):
        if kwargs.get("update_conflicts"):
            raise ValueError(self.message)
        objects = list(objs)
        version_ids = {obj.version_id for obj in objects if obj.version_id is not None}
        if any(obj.version_id is None for obj in objects) or AnnualCycleVersion.objects.filter(
            pk__in=version_ids,
        ).exclude(state=AnnualCycleVersion.State.DRAFT).exists():
            raise ValueError(self.message)
        return super().bulk_create(objects, *args, **kwargs)


class AnnualCycleStep(models.Model):
    """Configured deadline and explicit responsible role/permission for one process."""

    version = models.ForeignKey(AnnualCycleVersion, on_delete=models.PROTECT, related_name="steps")
    process = models.CharField(max_length=40, choices=PROCESS_CHOICES)
    title = models.CharField(max_length=160)
    notes = models.TextField(blank=True, default="")
    opens_on = models.DateField(null=True, blank=True)
    due_on = models.DateField()
    reminder_on = models.DateField(null=True, blank=True)
    responsible_role = models.ForeignKey(
        "accounts.Role", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
    )
    responsible_code = models.CharField(
        max_length=64, choices=PermissionCode.choices, blank=True, default="",
    )
    objects = AnnualCycleStepQuerySet.as_manager()

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["version", "process"], name="annualcycle_step_once"),
            models.CheckConstraint(
                condition=models.Q(process__in=[choice[0] for choice in PROCESS_CHOICES]),
                name="annualcycle_step_process_valid",
            ),
            models.CheckConstraint(condition=~models.Q(title=""), name="annualcycle_step_title_nonblank"),
            models.CheckConstraint(
                condition=(
                    models.Q(opens_on__isnull=True) | models.Q(opens_on__lte=models.F("due_on"))
                ),
                name="annualcycle_step_opens_before_due",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(reminder_on__isnull=True) | models.Q(reminder_on__lte=models.F("due_on"))
                ),
                name="annualcycle_step_reminder_before_due",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(responsible_role__isnull=False) | ~models.Q(responsible_code="")
                ),
                name="annualcycle_step_responsible_required",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(responsible_code="")
                    | models.Q(responsible_code__in=PermissionCode.values)
                ),
                name="annualcycle_step_responsible_code_known",
            ),
        ]

    def __str__(self):
        return f"{self.get_process_display()} ({self.version})"

    def save(self, *args, **kwargs):
        self._require_draft()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        self._require_draft()
        return super().delete(*args, **kwargs)

    def _require_draft(self):
        if self.version_id is None:
            raise ValueError("Nur Entwürfe des Jahresablaufs können geändert werden.")
        state = AnnualCycleVersion.objects.filter(pk=self.version_id).values_list(
            "state", flat=True,
        ).first()
        if state != AnnualCycleVersion.State.DRAFT:
            raise ValueError("Nur Entwürfe des Jahresablaufs können geändert werden.")


class AnnualCycleReminderQuerySet(models.QuerySet):
    message = "Erinnerungen aktiver oder abgelöster Jahresabläufe sind unveränderlich."

    def update(self, **kwargs):
        if self.exclude(version__state=AnnualCycleVersion.State.DRAFT).exists():
            raise ValueError(self.message)
        return super().update(**kwargs)

    def delete(self):
        if self.exclude(version__state=AnnualCycleVersion.State.DRAFT).exists():
            raise ValueError(self.message)
        return super().delete()

    def bulk_update(self, objs, fields, batch_size=None):
        objs = list(objs)
        versions = {obj.version_id for obj in objs if obj.pk is not None}
        if AnnualCycleVersion.objects.filter(
            pk__in=versions,
        ).exclude(state=AnnualCycleVersion.State.DRAFT).exists():
            raise ValueError(self.message)
        return super().bulk_update(objs, fields, batch_size=batch_size)

    def bulk_create(self, objs, *args, **kwargs):
        if kwargs.get("update_conflicts"):
            raise ValueError(self.message)
        objs = list(objs)
        versions = {obj.version_id for obj in objs if obj.version_id is not None}
        if any(obj.version_id is None for obj in objs) or AnnualCycleVersion.objects.filter(
            pk__in=versions,
        ).exclude(state=AnnualCycleVersion.State.DRAFT).exists():
            raise ValueError(self.message)
        return super().bulk_create(objs, *args, **kwargs)


class AnnualCycleReminder(models.Model):
    """Idempotent in-app reminder marker; no automatic mail or external send."""

    message = "Erinnerungen aktiver oder abgelöster Jahresabläufe sind unveränderlich."
    step = models.OneToOneField(AnnualCycleStep, on_delete=models.PROTECT, related_name="reminder")
    version = models.ForeignKey(AnnualCycleVersion, on_delete=models.PROTECT, related_name="reminders")
    remind_on = models.DateField()
    created_at = models.DateTimeField(auto_now_add=True)
    objects = AnnualCycleReminderQuerySet.as_manager()

    def __str__(self):
        return f"Erinnerung {self.step_id} am {self.remind_on}"

    def save(self, *args, **kwargs):
        self._require_draft_version()
        self.clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        self._require_draft_version()
        return super().delete(*args, **kwargs)

    def clean(self):
        super().clean()
        if self.step_id is None or self.version_id is None:
            raise ValidationError("Erinnerung benötigt Schritt und Version.")
        if self.step.version_id != self.version_id:
            raise ValidationError("Erinnerung und Schritt müssen zur selben Jahresablauf-Version gehören.")
        if self.step.reminder_on is None or self.remind_on != self.step.reminder_on:
            raise ValidationError("Erinnerungsdatum muss zum Erinnerungsdatum des Schritts passen.")

    def _require_draft_version(self):
        if self.version_id is None:
            raise ValueError(self.message)
        state = AnnualCycleVersion.objects.filter(pk=self.version_id).values_list(
            "state", flat=True,
        ).first()
        if state != AnnualCycleVersion.State.DRAFT:
            raise ValueError(self.message)


class AnnualCycleAudit(models.Model):
    """Append-only audit for annual plan versions and configuration changes."""

    version = models.ForeignKey(AnnualCycleVersion, on_delete=models.PROTECT, related_name="audit_events")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    action = models.CharField(max_length=32)
    reason = models.CharField(max_length=300, blank=True, default="")
    details = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)
    objects = ImmutableAuditQuerySet.as_manager()

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(condition=~models.Q(action=""), name="annualcycle_audit_action"),
        ]

    def __str__(self):
        return f"Jahresablauf-Audit {self.action} ({self.pk})"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValueError("Jahresablauf-Protokolle sind unveränderlich.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Jahresablauf-Protokolle sind unveränderlich.")
