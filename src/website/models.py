from typing import ClassVar
from uuid import uuid4

from django.conf import settings
from django.db import models


class Document(models.Model):
    """Stable CMS document key, with independent draft/publication pointers."""

    key = models.CharField(max_length=32, primary_key=True)
    draft = models.ForeignKey(
        "Revision", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
    )
    published = models.ForeignKey(
        "Revision", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
    )
    scheduled = models.ForeignKey(
        "Revision", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
    )
    scheduled_for = models.DateTimeField(null=True, blank=True)
    archived_at = models.DateTimeField(null=True, blank=True)
    publication_version = models.PositiveBigIntegerField(default=0)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(condition=(models.Q(scheduled__isnull=True, scheduled_for__isnull=True) | models.Q(scheduled__isnull=False, scheduled_for__isnull=False, archived_at__isnull=True)), name="website_schedule_pair"),
        ]


class Revision(models.Model):
    document = models.ForeignKey(Document, on_delete=models.PROTECT, related_name="revisions")
    payload = models.JSONField()
    # Derived validation evidence, not business revision content.
    news_validation = models.CharField(max_length=67, blank=True, default="", editable=False)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    restored_from = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT)


class Publication(models.Model):
    action = models.CharField(max_length=16, default="publish", choices=[("publish", "Veröffentlichung"), ("archive", "Archivierung"), ("cancel_schedule", "Termin aufgehoben"), ("unpublish", "Veröffentlichung zurückgenommen"), ("restore_page", "Seite wiederhergestellt")])
    effective_at = models.DateTimeField(null=True, blank=True)
    revision = models.ForeignKey(Revision, on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)


class MediaAsset(models.Model):
    """Immutable, validated media owned by one CMS document and audience. Images have pixel dimensions; PDF attachments use zero."""
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    document = models.ForeignKey(Document, on_delete=models.PROTECT, related_name="media_assets")
    audience = models.CharField(max_length=16)
    suffix = models.CharField(max_length=3)
    alt = models.CharField(max_length=240, blank=True)
    caption = models.CharField(max_length=240, blank=True)
    size = models.PositiveIntegerField()
    variants = models.JSONField(default=dict, blank=True, editable=False)
    variant_size = models.PositiveIntegerField(default=0, editable=False)
    width = models.PositiveIntegerField()
    height = models.PositiveIntegerField()
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)


class ClubIdentitySnapshot(models.Model):
    """Identity snapshot separate from the design, sharing its immutable audit revision."""

    revision = models.OneToOneField(
        Revision, primary_key=True, on_delete=models.CASCADE, related_name="identity_snapshot",
    )
    name = models.CharField(max_length=100)
    tagline = models.CharField(max_length=140, blank=True)
    media = models.JSONField(default=dict, blank=True)
