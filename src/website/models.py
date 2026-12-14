from django.conf import settings
from django.db import models


class Document(models.Model):
    """Fixed server-owned document key, with independent draft/publication pointers."""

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


class Revision(models.Model):
    document = models.ForeignKey(Document, on_delete=models.PROTECT, related_name="revisions")
    payload = models.JSONField()
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    restored_from = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT)


class Publication(models.Model):
    action = models.CharField(max_length=16, default="publish", choices=[("publish", "Veröffentlichung"), ("archive", "Archivierung")])
    effective_at = models.DateTimeField(null=True, blank=True)
    revision = models.ForeignKey(Revision, on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
