from typing import ClassVar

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
