from uuid import uuid4

from django.contrib.auth import get_user_model
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

from website import cms
from website.models import Document, Publication

OLD = ("website", "0006_publication_cancel_action")
NEW = ("website", "0007_club_identity_snapshot")
LATEST = ("website", "0009_news_validation")


def migrate(target):
    executor = MigrationExecutor(connection)
    executor.migrate([target])
    return executor.loader.project_state([target]).apps


class ClubIdentityMigrationTests(TransactionTestCase):
    def test_existing_and_new_revisions_survive_forward_reverse_forward(self):
        self.assertEqual(connection.vendor, "postgresql")
        user = get_user_model().objects.create_user("migration-identity@example.invalid")
        try:
            old = migrate(OLD)
            OldDocument = old.get_model("website", "Document")
            OldRevision = old.get_model("website", "Revision")
            OldPublication = old.get_model("website", "Publication")
            OldMedia = old.get_model("website", "MediaAsset")
            doc, _ = OldDocument.objects.get_or_create(key="theme")
            asset = OldMedia.objects.create(document=doc, author_id=user.pk, audience="public",
                suffix="png", alt="Bestandslogo", size=100, width=30, height=20)
            old_history = OldRevision.objects.create(document=doc, author_id=user.pk, payload={
                "preset": "a", "overrides": {}, "name": "Historischer Verein", "tagline": "",
                "media": {"logo": str(uuid4())},  # intentionally deleted historical image
            })
            live = OldRevision.objects.create(document=doc, author_id=user.pk, payload={
                "preset": "b", "overrides": {}, "name": "Aktueller Verein",
                "tagline": "Aktuell", "media": {"logo": str(asset.pk)},
            })
            draft = OldRevision.objects.create(document=doc, author_id=user.pk, restored_from=old_history,
                payload={"preset": "c", "overrides": {}, "name": "Ausstehender Vereinsname", "tagline": ""})
            doc.published, doc.draft, doc.publication_version = live, draft, 7
            doc.save(update_fields=["published", "draft", "publication_version"])
            publication = OldPublication.objects.create(revision=live, actor_id=user.pk)
            page, _ = OldDocument.objects.get_or_create(key="history")
            page_revision = OldRevision.objects.create(document=page, author_id=user.pk,
                payload={"title": "Geschichte", "body": "Text", "description": ""})
            fields = ("pk", "document_id", "payload", "author_id", "created_at", "restored_from_id")
            before = list(OldRevision.objects.order_by("pk").values_list(*fields))
            before_publications = list(OldPublication.objects.order_by("pk").values())
            before_media = list(OldMedia.objects.order_by("pk").values())
            new = migrate(NEW)
            NewRevision = new.get_model("website", "Revision")
            Snapshot = new.get_model("website", "ClubIdentitySnapshot")
            self.assertEqual(list(NewRevision.objects.order_by("pk").values_list(*fields)), before)
            self.assertEqual(Snapshot.objects.count(), 3)
            self.assertFalse(Snapshot.objects.filter(revision_id=page_revision.pk).exists())
            self.assertEqual(Snapshot.objects.get(pk=live.pk).media, {"logo": str(asset.pk)})
            self.assertEqual(Snapshot.objects.get(pk=draft.pk).name, "Ausstehender Vereinsname")
            self.assertEqual(Snapshot.objects.get(pk=old_history.pk).media, old_history.payload["media"])
            migrate(LATEST)
            current = Document.objects.get(pk="theme")
            self.assertEqual((current.published_id, current.draft_id, current.publication_version),
                             (live.pk, draft.pk, 7))
            self.assertEqual(cms.theme_revision_payload(current.draft), draft.payload)
            # Exercise the actual new write adapter; the rollback must join its snapshot.
            combined = {"preset": "a", "overrides": {}, "name": "Neuer Verein",
                        "tagline": "Neu", "media": {"logo": str(asset.pk)}}
            split = cms.create_theme_revision(current, user, combined, restored_from=current.draft)
            self.assertEqual(split.payload, {"preset": "a", "overrides": {}})
            self.assertEqual(cms.theme_revision_payload(split), combined)
            current.draft = split
            current.published = split
            current.publication_version = 8
            current.save(update_fields=["draft", "published", "publication_version"])
            new_publication = Publication.objects.create(revision=split, actor=user)
            new_publication_data = Publication.objects.filter(pk=new_publication.pk).values().get()
            old = migrate(OLD)
            OldRevision = old.get_model("website", "Revision")
            OldPublication = old.get_model("website", "Publication")
            OldDocument = old.get_model("website", "Document")
            OldMedia = old.get_model("website", "MediaAsset")
            self.assertEqual(list(OldRevision.objects.exclude(pk=split.pk).order_by("pk").values_list(*fields)), before)
            recovered = OldRevision.objects.get(pk=split.pk)
            self.assertEqual(recovered.payload, combined)
            self.assertEqual((recovered.author_id, recovered.created_at, recovered.restored_from_id),
                             (user.pk, split.created_at, draft.pk))
            self.assertEqual(list(OldPublication.objects.exclude(pk=new_publication.pk).order_by("pk").values()),
                             before_publications)
            self.assertEqual(OldPublication.objects.filter(pk=new_publication.pk).values().get(), new_publication_data)
            self.assertTrue(OldPublication.objects.filter(pk=publication.pk).exists())
            self.assertEqual(list(OldMedia.objects.order_by("pk").values()), before_media)
            rolled_back = OldDocument.objects.get(pk="theme")
            self.assertEqual((rolled_back.published_id, rolled_back.draft_id, rolled_back.publication_version),
                             (split.pk, split.pk, 8))
            new = migrate(NEW)
            self.assertEqual(new.get_model("website", "ClubIdentitySnapshot").objects.count(), 4)
            migrate(LATEST)
            self.assertEqual(cms.theme_revision_payload(Document.objects.get(pk="theme").published), combined)
        finally:
            # Restore the complete schema even when an assertion fails.
            migrate(LATEST)
