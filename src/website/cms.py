"""Revision-based CMS; synthetic local adapter only until real membership/G1."""
import re
from types import MappingProxyType
from uuid import uuid4

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone
from django.utils.text import slugify

from accounts import mfa, role_admin
from accounts.permissions import PermissionCode
from accounts.policy import (
    AccessContext,
    allows_request,
    local_object_scopes_batch_request,
    object_scopes_batch_request,
)
from accounts.request_cache import read_cached

from . import media, news_projection, richtext
from .models import ClubIdentitySnapshot, Document, MediaAsset, Publication, Revision
from .theme import resolve_theme

INTERNAL_DOWNLOADS = "internal-downloads"
PAGES = MappingProxyType({
    "home": "Startseite", "about": "Unser Verein", "history": "Geschichte", "goals": "Ziele",
    "board": "Vorstand", "join": "Mitglied werden", "contact": "Kontakt",
    "downloads": "Downloads", INTERNAL_DOWNLOADS: "Interne Downloads", "imprint": "Impressum", "privacy": "Datenschutz",
})
NEWS_KEY = re.compile(r"news-[0-9a-f]{24}")
AUDIENCES = MappingProxyType({"public": "Öffentlich", "internal": "Mitglieder (intern)", "board": "Vorstand"})
NEWS_LIMIT = 500
CUSTOM_PAGE_LIMIT = 250
ARCHIVABLE_PAGES = frozenset({"about", "history", "goals", "join", "downloads"})
CUSTOM_PAGE_KEY = re.compile(r"page-[a-z0-9](?:[a-z0-9-]{0,25}[a-z0-9])?")
READ_CODES = MappingProxyType({
    "internal": PermissionCode.CONTENT_READ_INTERNAL,
    "board": PermissionCode.CONTENT_READ_BOARD,
})
KEYS = MappingProxyType({"theme": "Erscheinungsbild", **PAGES})
RESTRICTED = frozenset({"board", "imprint", "privacy"})
DEFAULT_IDENTITY = {"name": "Imkerverein Brohltal", "tagline": "Bienen · Natur · Gemeinschaft"}
DEFAULT_THEME = {"preset": "a", "overrides": {}, **DEFAULT_IDENTITY}


def is_news(key):
    return isinstance(key, str) and NEWS_KEY.fullmatch(key) is not None


def is_custom_page(key):
    return isinstance(key, str) and CUSTOM_PAGE_KEY.fullmatch(key) is not None


def known_key(key):
    return key in KEYS or ((is_news(key) or is_custom_page(key)) and Document.objects.filter(pk=key).exists())


def is_page(key):
    return key in PAGES or is_custom_page(key)


def can_archive_page(key):
    return key in ARCHIVABLE_PAGES or is_custom_page(key)


def heading(key):
    if is_custom_page(key):
        return "Eigene Seite bearbeiten"
    return "Nachricht bearbeiten" if is_news(key) else KEYS[key]


def permission(key, *, publish=False):
    if key not in KEYS and key != "news" and not (is_news(key) or is_custom_page(key)):
        raise PermissionDenied
    if key == "theme":
        return PermissionCode.WEBSITE_PUBLISH_THEME if publish else PermissionCode.WEBSITE_MANAGE_THEME
    return PermissionCode.CONTENT_PUBLISH if publish else PermissionCode.CONTENT_EDIT


def authorized(request, key, *, publish=False, write=False):
    if not role_admin.local_enabled() or not (key == "news" or known_key(key)):
        return False
    if not has_permission(request, key, permission(key, publish=publish), write=write):
        return False
    if key == INTERNAL_DOWNLOADS and not can_read_downloads(request):
        return False
    if is_news(key):
        # The editor exposes all revisions and its media library. Require access
        # to every protected audience ever present, not merely the current draft.
        for audience, code in READ_CODES.items():
            protected = (Revision.objects.filter(document_id=key, payload__audience=audience).exists()
                         or MediaAsset.objects.filter(document_id=key, audience=audience).exists())
            if protected and not has_permission(request, key, code, write=write):
                return False
    return True


def require_audience(request, key, audience, *, write=False):
    code = READ_CODES.get(audience)
    if code is not None and not has_permission(request, key, code, write=write):
        raise PermissionDenied


def permission_scopes(request, code):
    return permission_scopes_many(request, code)[code]


def permission_scopes_many(request, *codes):
    if not role_admin.local_enabled() or request is None:
        return {code: frozenset() for code in codes}
    # Existing read-only list/navigation snapshot; never used by object authorization.
    cache = {}
    if request.method in {"GET", "HEAD"}:
        cache = getattr(request, "_cms_scope_cache", None)
        if cache is None:
            cache = request._cms_scope_cache = {}
    missing = tuple(code for code in codes if code not in cache)
    if missing and request.method in {"GET", "HEAD"}:
        cache.update(local_object_scopes_batch_request(request, missing, resource="content"))
    elif missing:
        actor = mfa.current_account(request)
        if actor is None or not role_admin.eligible_account(actor):
            cache.update({code: frozenset() for code in missing})
        else:
            cache.update(object_scopes_batch_request(request, missing, context=AccessContext(
                user_id=actor.pk, active_membership=True, resource="content", object_allowed=True,
            )))
    return {code: cache[code] for code in codes}


def editable_page_keys(request):
    """Read-only page navigation/list projection; never authorize a mutation."""
    if request.method not in {"GET", "HEAD"}:
        return tuple(key for key in (*PAGES, *custom_editor_documents(request).values_list("pk", flat=True)) if any(
            authorized(request, key, publish=publish) for publish in (False, True)
        ))
    projection = permission_scopes_many(request, PermissionCode.CONTENT_EDIT, PermissionCode.CONTENT_PUBLISH)
    edit, publish = projection[PermissionCode.CONTENT_EDIT], projection[PermissionCode.CONTENT_PUBLISH]
    static = tuple(key for key in PAGES
                   if (edit is None or publish is None or key in edit or key in publish)
                   and (key != INTERNAL_DOWNLOADS or can_read_downloads(request)))
    return static + tuple(custom_editor_documents(request).values_list("pk", flat=True))


def scope_q(scopes):
    return Q() if scopes is None else Q(pk__in=scopes)


def custom_editor_documents(request):
    projection = permission_scopes_many(request, PermissionCode.CONTENT_EDIT, PermissionCode.CONTENT_PUBLISH)
    edit, publish = projection[PermissionCode.CONTENT_EDIT], projection[PermissionCode.CONTENT_PUBLISH]
    docs = Document.objects.filter(key__regex=r"^page-[a-z0-9](?:[a-z0-9-]{0,25}[a-z0-9])?$")
    if edit is not None and publish is not None:
        docs = docs.filter(pk__in=edit | publish)
    return docs.order_by("key")


def can_create_page(request):
    # Creating arbitrary new object IDs requires an unscoped edit grant.
    return permission_scopes(request, PermissionCode.CONTENT_EDIT) is None


def editor_documents(request):
    projection = permission_scopes_many(
        request, PermissionCode.CONTENT_EDIT, PermissionCode.CONTENT_PUBLISH, *READ_CODES.values(),
    )
    edit, publish = projection[PermissionCode.CONTENT_EDIT], projection[PermissionCode.CONTENT_PUBLISH]
    docs = Document.objects.filter(key__startswith="news-")
    if edit is not None and publish is not None:
        docs = docs.filter(pk__in=edit | publish)
    for audience, code in READ_CODES.items():
        scopes = projection[code]
        if scopes is None:
            continue
        docs = docs.annotate(**{
            f"protected_{audience}": Exists(Revision.objects.filter(
                document_id=OuterRef("pk"), payload__audience=audience,
            )) | Exists(MediaAsset.objects.filter(document_id=OuterRef("pk"), audience=audience)),
        }).filter(Q(**{f"protected_{audience}": False}) | scope_q(scopes))
    return docs


def has_permission(request, key, code, *, write=False):
    if not role_admin.local_enabled() or not (key == "news" or known_key(key)):
        return False
    actor = mfa.current_account(request)
    if actor is None or not role_admin.eligible_account(actor):
        return False
    if write and not mfa.verified_for(request, actor):
        return False
    # Deliberately synthetic: never substitute this for real membership.
    ctx = AccessContext(
        user_id=actor.pk, active_membership=True,
        resource="website" if key == "theme" else "content",
        object_id=key, object_allowed=True,
    )
    return allows_request(request, code, context=ctx)


def can_read_downloads(request):
    return (has_permission(request, INTERNAL_DOWNLOADS, PermissionCode.DOWNLOADS_READ_INTERNAL)
            or has_permission(request, INTERNAL_DOWNLOADS, PermissionCode.CONTENT_READ_INTERNAL))


def require_access(request, key, *, publish=False, write=False):
    if not authorized(request, key, publish=publish, write=write):
        raise PermissionDenied


def content_navigation_permissions(request):
    """Menu visibility only, using the existing GET/HEAD content-scope projection."""
    download_codes = (PermissionCode.DOWNLOADS_READ_INTERNAL, PermissionCode.CONTENT_READ_INTERNAL)
    # The internal-news menu also needs the board audience. Group it here
    # rather than resolving the same principal again in the next adapter.
    scopes = permission_scopes_many(
        request, *download_codes, PermissionCode.CONTENT_EDIT, PermissionCode.CONTENT_PUBLISH,
        PermissionCode.CONTENT_READ_BOARD,
    )
    downloads = any(scopes[code] is None or INTERNAL_DOWNLOADS in scopes[code] for code in download_codes)
    edit, publish = scopes[PermissionCode.CONTENT_EDIT], scopes[PermissionCode.CONTENT_PUBLISH]
    news = any(value is None or "news" in value for value in (edit, publish))
    pages = any(
        (edit is None or publish is None or key in edit or key in publish)
        and (key != INTERNAL_DOWNLOADS or downloads) for key in PAGES
    )
    return {
        "downloads": downloads,
        "news": news or editor_documents(request).exists(),
        "pages": pages or custom_editor_documents(request).exists(),
    }


def theme_navigation_permissions(request):
    """Only for rendering theme/identity navigation; endpoint checks stay fresh."""
    if request.method not in {"GET", "HEAD"}:
        edit = authorized(request, "theme")
        publish = authorized(request, "theme", publish=True)
    else:
        codes = (PermissionCode.WEBSITE_MANAGE_THEME, PermissionCode.WEBSITE_PUBLISH_THEME)
        scopes = local_object_scopes_batch_request(request, codes, resource="website")
        edit, publish = (scopes[code] is None or "theme" in scopes[code] for code in codes)
    return {"theme": edit or publish, "identity": edit and publish}


def can_manage_identity(request, *, write=False):
    return authorized(request, "theme", write=write) and authorized(
        request, "theme", publish=True, write=write,
    )


def identity_values(payload):
    return {"name": payload["name"], "tagline": payload["tagline"],
            "media": dict(payload.get("media", {}))}


def design_values(payload):
    return {"preset": payload["preset"], "overrides": payload["overrides"]}


def theme_with_identity(design, identity):
    return {**design_values(design), **identity_values(identity)}


def validate_theme_design(payload):
    if (not isinstance(payload, dict) or set(payload) != {"preset", "overrides"}
            or not isinstance(payload["preset"], str) or not isinstance(payload["overrides"], dict)):
        raise ValidationError("Ungültiges Design.")
    resolve_theme(payload["preset"], payload["overrides"])
    return design_values(payload)


def theme_revision_payload(revision):
    """Hydrate a design revision; historical combined JSON remains immutable."""
    if revision.document_id != "theme":
        raise ValidationError("Ungültige Theme-Revision.")
    raw = revision.payload
    if not isinstance(raw, dict):
        raise ValidationError("Ungültiges Design.")
    snapshot = getattr(revision, "identity_snapshot", None)
    if "name" in raw or "tagline" in raw or "media" in raw:
        legacy = validate("theme", raw)
        if snapshot is not None and identity_values(raw) != {
            "name": snapshot.name, "tagline": snapshot.tagline, "media": snapshot.media,
        }:
            raise ValidationError("Widersprüchliche historische Vereinsidentität.")
        return legacy
    if snapshot is None:
        raise ValidationError("Vereinsidentität der Revision fehlt.")
    return validate("theme", {
        **validate_theme_design(raw), "name": snapshot.name, "tagline": snapshot.tagline,
        "media": snapshot.media,
    })


@transaction.atomic
def create_theme_revision(document, actor, payload, *, restored_from=None):
    """Persist validated identity separately, within the caller's document transaction."""
    if document.pk != "theme":
        raise ValidationError("Ungültiges Theme-Dokument.")
    payload = validate("theme", payload)
    revision = Revision.objects.create(
        document=document, author=actor, payload=design_values(payload), restored_from=restored_from,
    )
    ClubIdentitySnapshot.objects.create(revision=revision, **identity_values(payload))
    return revision


def theme_draft_pending(doc):
    return bool(doc and doc.draft_id and (
        not doc.published_id or design_values(doc.draft.payload) != design_values(doc.published.payload)
    ))


def text(value, maximum, *, required=False):
    if not isinstance(value, str) or len(value) > maximum or (required and not value.strip()):
        raise ValidationError("Ungültiger Text oder maximale Länge überschritten.")
    if any(ord(char) < 32 and char not in "\n\r\t" for char in value):
        raise ValidationError("Ungültige Steuerzeichen.")
    return value.strip()


def _validate_theme_payload(payload):
    required = {"preset", "overrides", "name", "tagline"}
    if set(payload) not in (required, required | {"media"}):
        raise ValidationError("Unbekannte Gestaltungseinstellung.")
    design = validate_theme_design(design_values(payload))
    return {
        **design,
        "name": text(payload["name"], 100, required=True),
        "tagline": text(payload["tagline"], 140),
        **({"media": media.theme_refs(payload["media"])} if "media" in payload else {}),
    }


def _validate_page_fields(key, payload):
    required = {"title", "body", "description"}
    if is_news(key):
        required.add("audience")
    if key == INTERNAL_DOWNLOADS:
        required.add("audience")
        if payload.get("audience") != "internal":
            raise ValidationError("Interne Downloads dürfen nicht öffentlich sein.")
    optional = {"rich", "cover_image", "attachments"}
    if is_custom_page(key):
        optional.add("show_in_menu")
    if not required <= set(payload) <= required | optional:
        raise ValidationError("Ungültige Seitenfelder.")


def _validate_page_payload(key, payload, enforce_link_limit):
    _validate_page_fields(key, payload)
    result = {
        "title": text(payload["title"], 120, required=True),
        "body": text(payload["body"], 20000),
        "description": text(payload["description"], 160),
    }
    if is_custom_page(key):
        menu = payload.get("show_in_menu", False)
        if type(menu) is not bool:
            raise ValidationError("Ungültige Menüeinstellung.")
        result["show_in_menu"] = menu
    if "attachments" in payload:
        result["attachments"] = media.attachment_ids(payload["attachments"])
    if "cover_image" in payload:
        result["cover_image"] = (None if payload["cover_image"] is None
                                 else media.valid_id(payload["cover_image"]))
    if "rich" in payload:
        result["rich"] = richtext.validate_document(payload["rich"], enforce_link_limit=enforce_link_limit)
        result["body"] = richtext.plain_text(result["rich"])
    if is_news(key):
        if not isinstance(payload["audience"], str) or payload["audience"] not in AUDIENCES:
            raise ValidationError("Ungültige Sichtbarkeit.")
        result["audience"] = payload["audience"]
    elif key == INTERNAL_DOWNLOADS:
        result["audience"] = "internal"
    return result


def validate(key, payload, *, enforce_link_limit=False):
    if not isinstance(payload, dict) or (key not in KEYS and not (is_news(key) or is_custom_page(key))):
        raise ValidationError("Ungültiges Dokument.")
    if key == "theme":
        return _validate_theme_payload(payload)
    return _validate_page_payload(key, payload, enforce_link_limit)


def default_payload(key):
    if key == "theme":
        return {**DEFAULT_THEME, "overrides": {}}
    if is_news(key):
        return {"title": "", "body": "", "description": "", "audience": "internal"}
    if is_custom_page(key):
        return {"title": key[5:].replace("-", " "), "body": "", "description": "", "show_in_menu": False}
    return {"title": PAGES[key], "body": "", "description": "",
            **({"audience": "internal"} if key == INTERNAL_DOWNLOADS else {})}


def checked_revision(document, revision):
    if revision is None:
        return None
    if revision.document_id != document.pk:
        raise ValidationError("Ungültige Revisionsreferenz.")
    return revision


def published_payload(key, *, request=None):
    if key == INTERNAL_DOWNLOADS:
        return None
    return read_cached(request, ("published-payload", key), lambda: _published_payload(key))


def internal_downloads_payload(request):
    if not can_read_downloads(request):
        return None
    return read_cached(request, ("published-payload", INTERNAL_DOWNLOADS),
                       lambda: _published_payload(INTERNAL_DOWNLOADS))


def _published_payload(key):
    # Prevent any synthetic local publication from becoming production content.
    if not role_admin.local_enabled() or key in RESTRICTED or (key not in KEYS and not is_custom_page(key)):
        return None
    docs = Document.objects.filter(pk=key).select_related("published")
    if key == "theme":
        docs = docs.select_related("published__identity_snapshot")
    doc = docs.first()
    if doc is None or doc.published is None or doc.archived_at is not None:
        return None
    try:
        revision = checked_revision(doc, doc.published)
        return theme_revision_payload(revision) if key == "theme" else validate(key, revision.payload)
    except ValidationError:
        # Corrupt/untrusted stored data must not render.
        return None


def public_custom_pages(request=None):
    return read_cached(request, ("public-custom-pages",), _public_custom_pages)


def _public_custom_pages():
    if not role_admin.local_enabled():
        return []
    entries = []
    docs = Document.objects.filter(key__startswith="page-", published__isnull=False, archived_at__isnull=True).select_related("published").order_by("key")[:CUSTOM_PAGE_LIMIT]
    for doc in docs.iterator(chunk_size=10):
        if not is_custom_page(doc.pk):
            continue
        try:
            payload = validate(doc.pk, checked_revision(doc, doc.published).payload)
        except ValidationError:
            continue
        entries.append((doc.pk, {"title": payload["title"], "show_in_menu": payload["show_in_menu"]}))
    return entries


def about_page_links(request=None):
    links = [(key, payload["title"]) for key in ("history", "goals")
             if (payload := published_payload(key, request=request))]
    return links + [(key, payload["title"]) for key, payload in public_custom_pages(request)]


def locked_document(request, key, *, publish=False):
    if key == "news" or not known_key(key):
        raise PermissionDenied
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


def _draft_payload(doc, key, payload, restore_id):
    restored = None
    if restore_id is not None:
        restored = Revision.objects.filter(document=doc, pk=restore_id).first()
        if restored is None:
            raise PermissionDenied
        payload = restored.payload
    if key == "theme":
        # Restoring or editing design must not restore or edit the identity.
        current = checked_revision(doc, doc.draft or doc.published)
        payload = theme_with_identity(payload, theme_revision_payload(current) if current else DEFAULT_THEME)
    if key == INTERNAL_DOWNLOADS and restore_id is None and isinstance(payload, dict):
        payload = {"audience": "internal", **payload}
    payload = validate(key, payload, enforce_link_limit=restore_id is None)
    return payload, restored


def save_draft(request, key, payload, expected, *, restore_id=None, rebind_media=False):
    created_files = []
    try:
        with transaction.atomic():
            doc, actor = locked_document(request, key)
            if is_page(key) and doc.archived_at is not None:
                raise ValidationError("Archivierte Seiten zuerst wiederherstellen.")
            check_expected(doc, expected)
            payload, restored = _draft_payload(doc, key, payload, restore_id)
            if is_news(key):
                require_audience(request, key, payload["audience"], write=True)
                if rebind_media and restore_id is None:
                    media.copy_for_audience(request, doc, actor, payload, created_files)
            media.validate_references(key, payload)
            if key == "theme":
                revision = create_theme_revision(doc, actor, payload, restored_from=restored)
            else:
                revision = Revision.objects.create(
                    document=doc, payload=payload, author=actor, restored_from=restored,
                )
            doc.draft = revision
            doc.save(update_fields=["draft"])
            return revision
    except Exception:
        for name in created_files:
            media.storage().delete(name)
        raise


def check_publication_version(document, version):
    if version != document.publication_version:
        raise ValidationError("Der Veröffentlichungsstatus wurde inzwischen geändert. Bitte neu laden.")


def _publication_payload(doc, key, draft):
    if key == "theme" and not theme_draft_pending(doc):
        raise ValidationError("Keine ausstehenden Designänderungen.")
    payload = draft.payload
    draft_theme = None
    if key == "theme":
        # Old combined revisions may contain identity changes. Publishing design
        # only ever uses the already-live identity, never those pending values.
        live = checked_revision(doc, doc.published)
        draft_theme = theme_revision_payload(draft)
        live_theme = theme_revision_payload(live) if live else DEFAULT_THEME
        payload = theme_with_identity(draft_theme, live_theme)
    payload = validate(key, payload, enforce_link_limit=True)
    media.validate_references(key, payload)
    return payload, draft_theme


def _replace_previous_publication(doc, key, actor, now):
    if doc.archived_at is not None:
        if is_news(key) and Document.objects.filter(key__startswith="news-", archived_at__isnull=True).count() >= NEWS_LIMIT:
            raise ValidationError("Maximalzahl aktiver Nachrichten erreicht.")
        doc.published = None
    elif doc.scheduled_id and doc.scheduled_for:
        if doc.scheduled_for <= now:
            doc.published = checked_revision(doc, doc.scheduled)
        else:
            Publication.objects.create(revision=checked_revision(doc, doc.scheduled), actor=actor,
                                       action="cancel_schedule", effective_at=now)


@transaction.atomic
def publish_revision(request, key, expected, *, publication_version, publish_at=None):
    doc, actor = locked_document(request, key, publish=True)
    check_expected(doc, expected)
    check_publication_version(doc, publication_version)
    if key in RESTRICTED:
        raise ValidationError("Freigabe erst nach Amtsdaten-/Rechtstextprüfung (#39/#74).")
    if is_page(key) and doc.archived_at is not None:
        raise ValidationError("Archivierte Seiten zuerst wiederherstellen.")
    draft = checked_revision(doc, doc.draft)
    if draft is None:
        raise ValidationError("Kein Entwurf vorhanden.")
    payload, draft_theme = _publication_payload(doc, key, draft)
    now = timezone.now()
    if publish_at is not None and (not is_news(key) or timezone.is_naive(publish_at) or publish_at <= now):
        raise ValidationError("Bitte einen zukünftigen Veröffentlichungstermin auswählen.")
    if doc.archived_at is None and draft.pk in (doc.published_id, doc.scheduled_id):
        raise ValidationError("Diese Version ist bereits veröffentlicht oder eingeplant.")
    _replace_previous_publication(doc, key, actor, now)
    publication = draft
    if is_news(key) and not news_projection.stamp_validated(draft):
        raise ValidationError("Die Revision wurde inzwischen geändert.")
    if key == "theme" and identity_values(draft_theme) != identity_values(payload):
        publication = create_theme_revision(doc, actor, payload)
    Publication.objects.create(revision=publication, actor=actor, effective_at=publish_at or now)
    if publish_at is None:
        doc.published = publication
        doc.scheduled = None
        doc.scheduled_for = None
    else:
        doc.scheduled = draft
        doc.scheduled_for = publish_at
    doc.archived_at = None
    doc.publication_version += 1
    doc.save(update_fields=["published", "scheduled", "scheduled_for", "archived_at", "publication_version"])


@transaction.atomic
def create_page(request, *, title, slug=""):
    role_admin.lock_control()
    if not can_create_page(request):
        raise PermissionDenied
    actor = mfa.current_account(request, lock=True)
    if actor is None or not mfa.verified_for(request, actor) or not can_create_page(request):
        raise PermissionDenied
    title = text(title, 120, required=True)
    slug = slug or slugify(title)[:27].rstrip("-")
    key = f"page-{slug}"
    if not is_custom_page(key):
        raise ValidationError("Bitte eine gültige Kurzadresse aus Kleinbuchstaben, Zahlen und Bindestrichen angeben.")
    if Document.objects.filter(pk=key).exists():
        raise ValidationError("Diese Kurzadresse ist bereits vergeben.")
    if Document.objects.filter(key__startswith="page-", archived_at__isnull=True).count() >= CUSTOM_PAGE_LIMIT:
        raise ValidationError("Maximalzahl eigener Seiten erreicht.")
    doc = Document.objects.create(key=key)
    revision = Revision.objects.create(document=doc, author=actor, payload={
        "title": title, "body": "", "description": "", "show_in_menu": False,
    })
    doc.draft = revision
    doc.save(update_fields=["draft"])
    return doc


@transaction.atomic
def unpublish_page(request, key, expected, *, publication_version):
    if not is_page(key) or key in RESTRICTED:
        raise PermissionDenied
    doc, actor = locked_document(request, key, publish=True)
    check_expected(doc, expected)
    check_publication_version(doc, publication_version)
    if not doc.published_id:
        raise ValidationError("Die Seite ist nicht veröffentlicht.")
    revision = checked_revision(doc, doc.published)
    Publication.objects.create(revision=revision, actor=actor, action="unpublish", effective_at=timezone.now())
    doc.published = None
    doc.publication_version += 1
    doc.save(update_fields=["published", "publication_version"])


@transaction.atomic
def set_page_archived(request, key, expected, *, publication_version, archived):
    if not can_archive_page(key):
        raise PermissionDenied
    doc, actor = locked_document(request, key, publish=True)
    check_expected(doc, expected)
    check_publication_version(doc, publication_version)
    if doc.published_id or doc.scheduled_id:
        raise ValidationError("Zuerst die Veröffentlichung zurücknehmen.")
    if archived == (doc.archived_at is not None):
        raise ValidationError("Der Archivstatus wurde bereits geändert.")
    if not archived and is_custom_page(key) and Document.objects.filter(
        key__startswith="page-", archived_at__isnull=True,
    ).count() >= CUSTOM_PAGE_LIMIT:
        raise ValidationError("Maximalzahl aktiver eigener Seiten erreicht.")
    revision = checked_revision(doc, doc.draft)
    if revision is None:
        # Fixed optional pages may never have been edited. Preserve a safe
        # default snapshot for the lifecycle audit without publishing it.
        revision = Revision.objects.create(document=doc, author=actor,
                                           payload=validate(key, default_payload(key)))
        doc.draft = revision
    now = timezone.now()
    Publication.objects.create(revision=revision, actor=actor,
                               action="archive" if archived else "restore_page", effective_at=now)
    doc.archived_at = now if archived else None
    doc.publication_version += 1
    doc.save(update_fields=["draft", "archived_at", "publication_version"])


@transaction.atomic
def create_news(request, *, audience=None):
    role_admin.lock_control()
    require_access(request, "news", write=True)
    actor = mfa.current_account(request, lock=True)
    if actor is None:
        raise PermissionDenied
    require_access(request, "news", write=True)
    if audience is not None:
        if audience not in AUDIENCES:
            raise PermissionDenied
        require_audience(request, "news", audience, write=True)
    if Document.objects.filter(key__startswith="news-", archived_at__isnull=True).count() >= NEWS_LIMIT:
        raise ValidationError("Maximalzahl der Nachrichten erreicht.")
    return Document.objects.create(key=f"news-{uuid4().hex[:24]}")


@transaction.atomic
def archive_news(request, key, expected, *, publication_version):
    if not is_news(key):
        raise PermissionDenied
    doc, actor = locked_document(request, key, publish=True)
    check_expected(doc, expected)
    check_publication_version(doc, publication_version)
    if not (doc.scheduled_id or doc.published_id) or doc.archived_at is not None:
        raise ValidationError("Keine aktive oder geplante Veröffentlichung.")
    now = timezone.now()
    active = doc.published
    if doc.scheduled_id and doc.scheduled_for:
        if doc.scheduled_for <= now:
            active = doc.scheduled
        else:
            Publication.objects.create(revision=checked_revision(doc, doc.scheduled), actor=actor,
                                       action="cancel_schedule", effective_at=now)
    revision = checked_revision(doc, active or doc.scheduled)
    Publication.objects.create(revision=revision, actor=actor, action="archive", effective_at=now)
    doc.archived_at = now
    doc.scheduled = None
    doc.scheduled_for = None
    doc.publication_version += 1
    doc.save(update_fields=["archived_at", "scheduled", "scheduled_for", "publication_version"])


@transaction.atomic
def discard_empty_news(request, key):
    if not is_news(key):
        raise PermissionDenied
    doc, _ = locked_document(request, key)
    if doc.draft_id or doc.published_id or doc.scheduled_id or doc.revisions.exists() or doc.media_assets.exists():
        raise ValidationError("Nur vollständig leere, nie verwendete Entwürfe können verworfen werden.")
    doc.delete()
