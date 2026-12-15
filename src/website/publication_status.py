"""Read-only publication projection shared by CMS list and detail views."""
from dataclasses import dataclass

from . import cms, news
from .models import Revision


@dataclass(frozen=True)
class PublicationState:
    draft: Revision | None = None
    effective: Revision | None = None
    planned: Revision | None = None
    draft_status: str = "draft"
    pending_publication: bool = False

    @staticmethod
    def audience(revision):
        return revision.payload.get("audience") if revision else None


def publication_state(key, document, now):
    if document is None:
        return PublicationState()
    draft = cms.checked_revision(document, document.draft)
    effective = (news.effective(document, now) if cms.is_news(key)
                 else None if document.archived_at else cms.checked_revision(document, document.published))
    planned = (cms.checked_revision(document, document.scheduled)
               if document.scheduled_for and document.scheduled_for > now else None)
    if draft and effective and draft.pk == effective.pk:
        status = "published"
    elif draft and planned and draft.pk == planned.pk:
        status = "scheduled"
    else:
        status = "changed" if effective or planned else "draft"
    pending = (cms.theme_draft_pending(document) if key == "theme" else bool(
        draft and (document.archived_at or draft.pk not in (document.published_id, document.scheduled_id))
    ))
    return PublicationState(draft, effective, planned, status, pending)
