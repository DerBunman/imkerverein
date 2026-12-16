"""Read-only reconciliation of CMS metadata, historical references and storage."""
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.http import Http404

from website import cms, media
from website.models import Document, MediaAsset, Revision


class Command(BaseCommand):
    help = "Check CMS media references and files. Never deletes or changes data."

    def add_arguments(self, parser):
        parser.add_argument("--check", action="store_true", help="Fail on missing, inconsistent or invalid references.")

    def handle(self, *args, **options):
        backend = media.storage()
        assets = {}
        paths = set()
        missing = 0
        damaged = 0
        invalid = 0
        for asset in MediaAsset.objects.iterator(chunk_size=100):
            assets[str(asset.pk)] = (asset.document_id, asset.audience, asset.suffix)
            try:
                name = media.storage_name(asset)
            except Http404:
                invalid += 1
                continue
            files = [(name, asset.size)]
            try:
                files.extend((media.variant_name(asset, int(key)), item["size"])
                             for key, item in asset.variants.items())
                if sum(size for _, size in files[1:]) != asset.variant_size:
                    invalid += 1
            except (Http404, TypeError, ValueError, KeyError, AttributeError):
                invalid += 1
            for name, size in files:
                paths.add(name)
                try:
                    if not backend.exists(name):
                        missing += 1
                    elif backend.size(name) != size:
                        damaged += 1
                except OSError:
                    damaged += 1

        referenced = set()
        theme = Document.objects.filter(pk="theme").first()
        active_theme_revisions = {theme.published_id, theme.draft_id} if theme else set()
        for revision in Revision.objects.select_related("identity_snapshot").iterator(chunk_size=20):
            try:
                payload = (cms.theme_revision_payload(revision) if revision.document_id == "theme"
                           else cms.validate(revision.document_id, revision.payload))
                # Historical theme previews and restores use the live identity.
                # Historical image IDs are audit metadata, not required files.
                images, attachments = (
                    (set(), set()) if revision.document_id == "theme" and revision.pk not in active_theme_revisions
                    else media.reference_types(payload)
                )
                ids = images | attachments
            except (ValidationError, TypeError, KeyError):
                invalid += 1
                continue
            for asset_id in ids:
                referenced.add(asset_id)
                record = assets.get(asset_id)
                if (record is None or record[:2] != (revision.document_id, payload.get("audience", "public"))
                        or (record[2] == "pdf") != (asset_id in attachments)):
                    invalid += 1

        orphaned_files = 0
        if backend.exists("cms"):
            directories, files = backend.listdir("cms")
            orphaned_files = len(directories) + sum(f"cms/{name}" not in paths for name in files)
        unused_assets = len(assets.keys() - referenced)
        self.stdout.write(
            f"Assets: {len(assets)}; missing: {missing}; size mismatch: {damaged}; "
            f"invalid references: {invalid}; unused assets: {unused_assets}; "
            f"orphaned files/directories: {orphaned_files}"
        )
        if options["check"] and (missing or damaged or invalid):
            raise CommandError("CMS media consistency check failed. No data was changed.")
