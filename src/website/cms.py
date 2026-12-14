"""Revision-based CMS; synthetic local adapter only until real membership/G1."""
from types import MappingProxyType

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from accounts import mfa, role_admin
from accounts.permissions import PermissionCode
from accounts.policy import AccessContext, allows_request

from . import richtext
from .models import Document, Publication, Revision
from .theme import resolve_theme

PAGES = MappingProxyType({
    "home": "Startseite", "history": "Geschichte", "goals": "Ziele",
    "board": "Vorstand", "join": "Mitglied werden", "contact": "Kontakt",
    "imprint": "Impressum", "privacy": "Datenschutz",
})
KEYS = MappingProxyType({"theme": "Erscheinungsbild", **PAGES})
RESTRICTED = frozenset({"board", "imprint", "privacy"})
DEFAULT_IDENTITY = {"name": "Imkerverein Brohltal", "tagline": "Bienen · Natur · Gemeinschaft"}
DEFAULT_THEME = {"preset": "a", "overrides": {}, **DEFAULT_IDENTITY}


def permission(key, *, publish=False):
    if key not in KEYS:
        raise PermissionDenied
    if key == "theme":
        return PermissionCode.WEBSITE_PUBLISH_THEME if publish else PermissionCode.WEBSITE_MANAGE_THEME
    return PermissionCode.CONTENT_PUBLISH if publish else PermissionCode.CONTENT_EDIT


def authorized(request, key, *, publish=False, write=False):
    if not role_admin.local_enabled() or key not in KEYS:
        return False
    actor = mfa.current_account(request)
    if actor is None or not role_admin.eligible_account(actor):
        return False
    if write and not mfa.verified_for(request, actor, recent=True):
        return False
    # Deliberately synthetic: never substitute this for real membership.
    ctx = AccessContext(
        user_id=actor.pk, active_membership=True,
        resource="website" if key == "theme" else "content",
        object_id=key, object_allowed=True,
    )
    return allows_request(request, permission(key, publish=publish), context=ctx)


def require_access(request, key, *, publish=False, write=False):
    if not authorized(request, key, publish=publish, write=write):
        raise PermissionDenied


def text(value, maximum, *, required=False):
    if not isinstance(value, str) or len(value) > maximum or (required and not value.strip()):
        raise ValidationError("Ungültiger Text oder maximale Länge überschritten.")
    if any(ord(char) < 32 and char not in "\n\r\t" for char in value):
        raise ValidationError("Ungültige Steuerzeichen.")
    return value.strip()


def validate(key, payload):
    if not isinstance(payload, dict) or key not in KEYS:
        raise ValidationError("Ungültiges Dokument.")
    if key == "theme":
        if set(payload) != {"preset", "overrides", "name", "tagline"}:
            raise ValidationError("Unbekannte Gestaltungseinstellung.")
        if not isinstance(payload["preset"], str) or not isinstance(payload["overrides"], dict):
            raise ValidationError("Ungültiges Design.")
        resolve_theme(payload["preset"], payload["overrides"])
        return {
            "preset": payload["preset"], "overrides": payload["overrides"],
            "name": text(payload["name"], 100, required=True),
            "tagline": text(payload["tagline"], 140),
        }
    if set(payload) not in ({"title", "body", "description"}, {"title", "body", "description", "rich"}):
        raise ValidationError("Ungültige Seitenfelder.")
    result = {
        "title": text(payload["title"], 120, required=True),
        "body": text(payload["body"], 20000),
        "description": text(payload["description"], 160),
    }
    if "rich" in payload:
        result["rich"] = richtext.validate_document(payload["rich"])
        result["body"] = richtext.plain_text(result["rich"])
    return result


def default_payload(key):
    if key == "theme":
        return {**DEFAULT_THEME, "overrides": {}}
    return {"title": PAGES[key], "body": "", "description": ""}


def checked_revision(document, revision):
    if revision is None:
        return None
    if revision.document_id != document.pk:
        raise ValidationError("Ungültige Revisionsreferenz.")
    return revision


def published_payload(key):
    # Prevent any synthetic local publication from becoming production content.
    if not role_admin.local_enabled() or key in RESTRICTED:
        return None
    doc = Document.objects.filter(pk=key).select_related("published").first()
    if doc is None or doc.published is None:
        return None
    try:
        return validate(key, checked_revision(doc, doc.published).payload)
    except ValidationError:
        # Corrupt/untrusted stored data must not render.
        return None


def locked_document(request, key, *, publish=False):
    # Same lock order as role mutation, to serialize revocation and writes.
    role_admin.lock_control()
    require_access(request, key, publish=publish, write=True)
    actor = mfa.current_account(request, lock=True)
    if actor is None:
        raise PermissionDenied
    require_access(request, key, publish=publish, write=True)
    document, _ = Document.objects.get_or_create(key=key)
    return Document.objects.select_for_update().get(pk=document.pk), actor


def check_expected(document, expected):
    if expected != (document.draft_id or 0):
        raise ValidationError("Der Entwurf wurde inzwischen geändert. Bitte neu laden.")


@transaction.atomic
def save_draft(request, key, payload, expected, *, restore_id=None):
    doc, actor = locked_document(request, key)
    check_expected(doc, expected)
    restored = None
    if restore_id is not None:
        restored = Revision.objects.filter(document=doc, pk=restore_id).first()
        if restored is None:
            raise PermissionDenied
        payload = restored.payload
    revision = Revision.objects.create(
        document=doc, payload=validate(key, payload), author=actor, restored_from=restored,
    )
    doc.draft = revision
    doc.save(update_fields=["draft"])
    return revision


@transaction.atomic
def publish_revision(request, key, expected):
    doc, actor = locked_document(request, key, publish=True)
    check_expected(doc, expected)
    if key in RESTRICTED:
        raise ValidationError("Freigabe erst nach Amtsdaten-/Rechtstextprüfung (#39/#74).")
    draft = checked_revision(doc, doc.draft)
    if draft is None:
        raise ValidationError("Kein Entwurf vorhanden.")
    validate(key, draft.payload)
    if doc.published_id == draft.pk:
        raise ValidationError("Diese Version ist bereits veröffentlicht.")
    Publication.objects.create(revision=draft, actor=actor)
    doc.published = draft
    doc.save(update_fields=["published"])
