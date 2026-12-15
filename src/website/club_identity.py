"""Club identity application service.

Identity snapshots have their own physical storage. The existing document
pointers provide atomic publication, optimistic locking and a shared audit
history without duplicating identity values in new design payloads.
"""
from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from . import cms, media
from .models import Document, Publication


@dataclass(frozen=True)
class IdentityState:
    live: dict
    selected: dict
    expected: int
    publication_version: int

    @property
    def has_legacy_selection(self):
        return self.live != self.selected


def read_state():
    """Read the identity editor state, including any pre-split selection."""
    doc = Document.objects.filter(pk="theme").select_related("draft__identity_snapshot", "published__identity_snapshot").first()
    draft = cms.checked_revision(doc, doc.draft) if doc else None
    published = cms.checked_revision(doc, doc.published) if doc else None
    live = cms.theme_revision_payload(published) if published else cms.DEFAULT_THEME
    return IdentityState(
        live=cms.identity_values(live),
        selected=cms.identity_values(cms.theme_revision_payload(draft) if draft else live),
        expected=draft.pk if draft else 0,
        publication_version=doc.publication_version if doc else 0,
    )


def with_current_identity(design):
    """Theme previews never restore historical identity values."""
    return cms.theme_with_identity(design, cms.published_payload("theme") or cms.DEFAULT_THEME)


@transaction.atomic
def save(request, *, expected, publication_version, values=None, slot=None, asset_id=None):
    """Apply identity changes without publishing pending design values."""
    doc, actor = cms.locked_document(request, "theme", publish=True)
    cms.require_access(request, "theme", write=True)
    cms.check_expected(doc, expected)
    cms.check_publication_version(doc, publication_version)
    live = cms.checked_revision(doc, doc.published)
    pending = cms.checked_revision(doc, doc.draft)
    live_payload = cms.theme_revision_payload(live) if live else cms.DEFAULT_THEME
    draft_payload = cms.theme_revision_payload(pending) if pending else live_payload
    if slot is not None:
        if slot not in media.THEME_FIELDS or values is not None:
            raise ValidationError("Ungültige Bildzuordnung.")
        def updated(payload):
            identity = cms.identity_values(payload)
            identity["media"][slot] = media.valid_id(asset_id)
            return identity
        live_identity, draft_identity = updated(live_payload), updated(draft_payload)
    else:
        if values is None:
            raise ValidationError("Vereinsidentität fehlt.")
        live_identity = draft_identity = cms.identity_values(values)
    new_live = cms.validate("theme", cms.theme_with_identity(live_payload, live_identity))
    new_draft = cms.validate("theme", cms.theme_with_identity(draft_payload, draft_identity))
    media.validate_references("theme", new_live)
    media.validate_references("theme", new_draft)
    published = cms.create_theme_revision(doc, actor, new_live)
    draft = published if new_draft == new_live else cms.create_theme_revision(doc, actor, new_draft)
    Publication.objects.create(revision=published, actor=actor, effective_at=timezone.now())
    doc.published = published
    doc.draft = draft
    doc.publication_version += 1
    doc.save(update_fields=["published", "draft", "publication_version"])
    return published


def prepare_image_removal(doc, actor, asset_id):
    """Protect live selections and repair legacy selections under caller's lock.

    The caller holds the role, account and theme document locks and owns the
    transaction; this function does not remove any files or media rows.
    """
    live = cms.checked_revision(doc, doc.published)
    live_payload = cms.theme_revision_payload(live) if live else cms.DEFAULT_THEME
    active_media = live_payload.get("media", {})
    if asset_id in active_media.values():
        raise ValidationError("Dieses Bild wird aktuell verwendet. Bitte zuerst die Bildzuordnung ändern.")

    # Historic combined drafts may still contain an obsolete identity selection.
    # Preserve the design and other identity values in a new revision; never mutate history.
    draft = cms.checked_revision(doc, doc.draft)
    draft_payload = cms.theme_revision_payload(draft) if draft else None
    if draft_payload and asset_id in draft_payload.get("media", {}).values():
        selected = dict(draft_payload["media"])
        for slot, selected_id in tuple(selected.items()):
            if selected_id == asset_id:
                if slot in active_media:
                    selected[slot] = active_media[slot]
                else:
                    del selected[slot]
        payload = cms.validate("theme", {**draft_payload, "media": selected})
        media.validate_references("theme", payload)
        doc.draft = cms.create_theme_revision(doc, actor, payload)
        doc.save(update_fields=["draft"])
