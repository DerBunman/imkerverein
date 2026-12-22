"""Refresh only derived news validation metadata in the synthetic local stack."""
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts import role_admin
from website import cms, news_projection
from website.models import Document


class Command(BaseCommand):
    help = __doc__

    @transaction.atomic
    def handle(self, *args, **options):
        if not role_admin.operations_enabled():
            raise CommandError("Only isolated local development is supported.")
        role_admin.lock_control()
        stamped = rejected = 0
        docs = Document.objects.filter(key__startswith="news-", archived_at__isnull=True).select_related(
            "published", "scheduled",
        )
        for doc in docs.iterator(chunk_size=10):
            for revision in (doc.published, doc.scheduled):
                if revision is None:
                    continue
                try:
                    cms.checked_revision(doc, revision)
                    cms.validate(doc.pk, revision.payload)
                except ValidationError:
                    rejected += 1
                    continue
                stamped += news_projection.stamp_validated(revision)
        self.stdout.write(f"News validation metadata: {stamped} verified, {rejected} rejected")
