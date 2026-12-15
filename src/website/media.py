"""Local CMS image pipeline: bounded decoding, metadata removal, scoped delivery."""
import logging
import re
import warnings
from io import BytesIO

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage
from django.db import transaction
from django.db.models import Sum
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.template.loader import render_to_string
from django.urls import reverse
from PIL import Image, ImageOps, PngImagePlugin

from accounts import mfa, role_admin

from .models import Document, MediaAsset, Revision

logger = logging.getLogger(__name__)

MAX_INPUT = 4 * 1024 * 1024
MAX_OUTPUT = 6 * 1024 * 1024
MAX_PIXELS = 4_000_000
MAX_ASSETS = 1000
MAX_DOCUMENT_ASSETS = 40
MAX_STORAGE = 512 * 1024 * 1024
ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
THEME_SLOTS = (("logo", "Logo"), ("favicon", "Favicon"), ("hero", "Titelbild"))
THEME_FIELDS = frozenset(slot for slot, _ in THEME_SLOTS)
MIMES = {"jpg": "image/jpeg", "png": "image/png"}

# Bounds apply before PNG text chunks or pixel buffers can be expanded.
Image.MAX_IMAGE_PIXELS = MAX_PIXELS
PngImagePlugin.MAX_TEXT_CHUNK = 64 * 1024
PngImagePlugin.MAX_TEXT_MEMORY = 256 * 1024


class UploadLimitMiddleware:
    """Reject oversized upload requests before CSRF/form parsing."""
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            raw = request.META.get("CONTENT_LENGTH", "")
            upload = request.method == "POST" and request.path_info.startswith("/verwaltung/medien/") and request.path_info.endswith("/hochladen/")
            if raw:
                if not isinstance(raw, str) or not raw.isascii() or not raw.isdigit() or len(raw) > 10:
                    return HttpResponse("Ungültige Anfragegröße.", status=400)
                if int(raw) > (MAX_INPUT + 65536 if upload else 2560 * 1024):
                    if upload:
                        message = "Das Bild überschreitet die Upload-Grenze von 4 MiB. Bitte verkleinern oder die automatische Bildverkleinerung nutzen."
                        if request.headers.get("Accept") == "application/json":
                            return JsonResponse({"error": message}, status=413)
                        if request.path_info == reverse("website:media_upload", kwargs={"key": "theme"}):
                            # Runs before session/auth/CSRF middleware: no protected context.
                            return HttpResponse(render_to_string("website/theme_upload_limit.html", {
                                "message": message,
                            }), status=413)
                    return HttpResponse("Anfrage zu groß.", status=413)
            elif upload or request.META.get("HTTP_TRANSFER_ENCODING"):
                return HttpResponse("Anfragegröße fehlt.", status=411)
        return self.get_response(request)


def theme_library():
    return MediaAsset.objects.filter(
        document_id="theme", audience="public", suffix__in=MIMES,
    ).order_by("-created_at", "-pk")[:MAX_DOCUMENT_ASSETS]


def valid_id(value):
    if not isinstance(value, str) or ID.fullmatch(value) is None:
        raise ValidationError("Ungültige Bildreferenz.")
    return value


def theme_refs(value):
    if not isinstance(value, dict) or not set(value) <= THEME_FIELDS:
        raise ValidationError("Ungültige Gestaltungsmedien.")
    return {key: valid_id(asset_id) for key, asset_id in value.items()}


def reference_ids(payload):
    ids = set(payload.get("media", {}).values())
    def visit(node):
        if node["type"] == "mediaImage":
            ids.add(node["attrs"]["id"])
        for child in node.get("content", []):
            visit(child)
    if "rich" in payload:
        visit(payload["rich"])
    return ids


def validate_references(key, payload):
    ids = reference_ids(payload)
    if not ids:
        return
    if len(ids) > MAX_DOCUMENT_ASSETS:
        raise ValidationError("Zu viele Bilder.")
    audience = payload.get("audience", "public")
    assets = list(MediaAsset.objects.filter(
        pk__in=ids, document_id=key, audience=audience, suffix__in=MIMES,
    ))
    if len(assets) != len(ids):
        raise ValidationError("Bild gehört nicht zu diesem Dokument oder dieser Sichtbarkeit.")
    backend = storage()
    try:
        if any(not backend.exists(storage_name(asset)) or backend.size(storage_name(asset)) != asset.size for asset in assets):
            raise ValidationError("Mindestens eine Bilddatei fehlt oder ist beschädigt.")
    except OSError as error:
        raise ValidationError("Bilddatei konnte nicht geprüft werden.") from error


def encode_image(upload):
    if upload.size > MAX_INPUT or upload.content_type not in MIMES.values():
        raise ValidationError("Nur JPEG/PNG bis 4 MiB sind zulässig.")
    raw = upload.read(MAX_INPUT + 1)
    if not raw or len(raw) > MAX_INPUT:
        raise ValidationError("Bilddatei zu groß oder leer.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(raw), formats=["JPEG", "PNG"]) as source:
                if MIMES["jpg" if source.format == "JPEG" else "png"] != upload.content_type:
                    raise ValidationError("Dateiinhalt stimmt nicht mit dem Bildtyp überein.")
                if source.width * source.height > MAX_PIXELS or max(source.size) > 4096 or getattr(source, "is_animated", False):
                    raise ValidationError("Bildabmessungen zu groß oder Animation nicht zulässig.")
                source.verify()
            with Image.open(BytesIO(raw), formats=["JPEG", "PNG"]) as source:
                source.load()
                ImageOps.exif_transpose(source, in_place=True)
                alpha = "A" in source.getbands() or "transparency" in source.info
                source.thumbnail((1600, 1600))
                mode = "RGBA" if alpha else "RGB"
                with source.convert(mode) as converted, Image.new(mode, converted.size) as clean:
                    clean.paste(converted)
                    buffer = BytesIO()
                    suffix = "png" if alpha else "jpg"
                    if alpha:
                        clean.save(buffer, format="PNG")
                    else:
                        clean.save(buffer, format="JPEG", quality=86)
                    data = buffer.getvalue()
                    if not data or len(data) > MAX_OUTPUT:
                        raise ValidationError("Aufbereitetes Bild ist zu groß.")
                    return suffix, clean.width, clean.height, data
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError, Image.DecompressionBombWarning) as error:
        raise ValidationError("Ungültige oder beschädigte Bilddatei.") from error


def storage():
    return FileSystemStorage(location=settings.MEDIA_ROOT)


def storage_name(asset):
    if asset.suffix not in MIMES:
        raise Http404
    return f"cms/{asset.pk.hex}.{asset.suffix}"


def check_quota(key, *, additional=0):
    total = MediaAsset.objects.aggregate(total=Sum("size"))["total"] or 0
    if (total + additional > MAX_STORAGE or total >= MAX_STORAGE
            or MediaAsset.objects.count() >= MAX_ASSETS
            or MediaAsset.objects.filter(document_id=key).count() >= MAX_DOCUMENT_ASSETS):
        raise ValidationError("Medienkontingent ausgeschöpft.")


def copy_for_audience(request, document, actor, payload, created_files):
    """Explicit, revision-safe copies. Caller owns the transaction and cleanup."""
    from . import cms

    audience = payload["audience"]
    ids = reference_ids(payload)
    if not ids:
        return
    if len(ids) > MAX_DOCUMENT_ASSETS:
        raise ValidationError("Zu viele Bilder.")
    assets = list(MediaAsset.objects.filter(pk__in=ids, document=document, suffix__in=MIMES))
    if len(assets) != len(ids):
        raise ValidationError("Bild gehört nicht zu diesem Dokument.")
    backend = storage()
    mapping = {}
    for asset in assets:
        if asset.audience == audience:
            continue
        if asset.audience not in cms.AUDIENCES:
            raise ValidationError("Ungültige Bildsichtbarkeit.")
        cms.require_audience(request, document.pk, asset.audience, write=True)
        cms.require_audience(request, document.pk, audience, write=True)
        check_quota(document.pk, additional=asset.size)
        if asset.size > MAX_OUTPUT:
            raise ValidationError("Bilddatei zu groß.")
        try:
            with backend.open(storage_name(asset), "rb") as stream:
                data = stream.read(MAX_OUTPUT + 1)
        except OSError as error:
            raise ValidationError("Bilddatei konnte nicht gelesen werden.") from error
        if len(data) != asset.size:
            raise ValidationError("Bilddatei fehlt oder ist beschädigt.")
        clone = MediaAsset(document=document, author=actor, audience=audience,
                           suffix=asset.suffix, size=asset.size, width=asset.width, height=asset.height,
                           alt=asset.alt, caption=asset.caption)
        expected = storage_name(clone)
        name = backend.save(expected, ContentFile(data))
        created_files.append(name)
        if name != expected:
            raise ValidationError("Bild konnte nicht eindeutig gespeichert werden.")
        clone.save(force_insert=True)
        mapping[str(asset.pk)] = str(clone.pk)

    def visit(node):
        if node["type"] == "mediaImage":
            attrs = node["attrs"]
            attrs["id"] = mapping.get(attrs["id"], attrs["id"])
        for child in node.get("content", []):
            visit(child)
    if "rich" in payload:
        visit(payload["rich"])


def create(request, key, upload, *, alt, caption, audience, theme_slot=None, expected_revision=None,
           publication_version=None):
    from . import cms

    cms.require_access(request, key, write=True)
    if key == "news" or not cms.known_key(key) or audience not in cms.AUDIENCES:
        raise PermissionDenied
    if theme_slot is not None and (
        key != "theme" or theme_slot not in THEME_FIELDS or expected_revision is None or publication_version is None
    ):
        raise ValidationError("Ungültige Bildzuordnung oder fehlende Entwurfsversion.")
    if theme_slot is not None:
        cms.require_access(request, key, publish=True, write=True)
    if not cms.is_news(key) and audience != "public":
        raise ValidationError("Seitenbilder müssen ausdrücklich öffentlich vorgesehen sein.")
    if cms.is_news(key):
        cms.require_audience(request, key, audience, write=True)
    alt = cms.text(alt, 240)
    caption = cms.text(caption, 240)
    check_quota(key)
    suffix, width, height, data = encode_image(upload)
    backend = storage()
    name = None
    try:
        with transaction.atomic():
            role_admin.lock_control()
            actor = mfa.current_account(request, lock=True)
            if actor is None:
                raise PermissionDenied
            cms.require_access(request, key, write=True)
            if cms.is_news(key):
                cms.require_audience(request, key, audience, write=True)
            # A static CMS document may not exist yet (upload before first draft).
            # News keys must already exist and must never be recreated by upload.
            if key in cms.KEYS:
                Document.objects.get_or_create(key=key)
            doc = Document.objects.select_for_update().get(pk=key)
            if theme_slot is not None:
                cms.require_access(request, key, publish=True, write=True)
                cms.check_expected(doc, expected_revision)
                cms.check_publication_version(doc, publication_version)
            check_quota(key, additional=len(data))
            asset = MediaAsset(
                document=doc, author=actor, audience=audience, suffix=suffix,
                width=width, height=height, size=len(data), alt=alt, caption=caption,
            )
            expected = storage_name(asset)
            name = backend.save(expected, ContentFile(data))
            if name != expected:
                raise ValidationError("Bild konnte nicht eindeutig gespeichert werden.")
            asset.save(force_insert=True)
            if theme_slot is not None:
                cms.save_identity(request, expected=expected_revision, publication_version=publication_version,
                                  slot=theme_slot, asset_id=str(asset.pk))
            return asset
    except Exception:
        if name is not None:
            backend.delete(name)
        raise


@transaction.atomic
def delete_unused_theme_asset(request, asset_id):
    from . import cms

    # Same lock order as save/publish/upload: prevent concurrent assignment.
    doc, actor = cms.locked_document(request, "theme", publish=True)
    cms.require_access(request, "theme", write=True)
    asset = MediaAsset.objects.filter(
        pk=asset_id, document=doc, audience="public", suffix__in=MIMES,
    ).select_for_update().first()
    if asset is None:
        raise Http404
    live = cms.checked_revision(doc, doc.published)
    live_payload = cms.validate("theme", live.payload) if live else cms.DEFAULT_THEME
    active_media = live_payload.get("media", {})
    if str(asset.pk) in active_media.values():
        raise ValidationError("Dieses Bild wird aktuell verwendet. Bitte zuerst die Bildzuordnung ändern.")

    # Historic combined drafts may still contain an obsolete identity selection.
    # Preserve the design and other identity values in a new revision; never mutate history.
    draft = cms.checked_revision(doc, doc.draft)
    if draft and str(asset.pk) in draft.payload.get("media", {}).values():
        selected = dict(draft.payload["media"])
        for slot, selected_id in tuple(selected.items()):
            if selected_id == str(asset.pk):
                if slot in active_media:
                    selected[slot] = active_media[slot]
                else:
                    del selected[slot]
        payload = cms.validate("theme", {**draft.payload, "media": selected})
        validate_references("theme", payload)
        doc.draft = Revision.objects.create(document=doc, author=actor, payload=payload)
        doc.save(update_fields=["draft"])

    name = storage_name(asset)
    backend = storage()
    actor_id = actor.pk
    asset.delete()

    def cleanup():
        # Never remove the file before the database transaction has committed.
        # An I/O error leaves an orphan, not a broken revision.
        logger.info("Inactive theme asset deleted: asset=%s actor=%s", asset_id, actor_id)
        try:
            backend.delete(name)
        except OSError:
            logger.exception("Could not remove unused theme asset file: asset=%s", asset_id)

    transaction.on_commit(cleanup)


def url(key, asset_id, *, preview_id=None, internal=False):
    if preview_id is not None:
        return reverse("website:media_preview", kwargs={"key": key, "revision_id": preview_id, "asset_id": asset_id})
    return reverse("website:media_internal" if internal else "website:media_public", kwargs={"key": key, "asset_id": asset_id})


def theme_assets(payload, preview_id=None):
    if not role_admin.local_enabled() or not payload.get("media"):
        return {}
    assets = {str(asset.pk): asset for asset in MediaAsset.objects.filter(
        pk__in=payload["media"].values(), document_id="theme", audience="public", suffix__in=MIMES,
    )}
    return {
        name: {"url": url("theme", asset_id, preview_id=preview_id), "alt": assets[asset_id].alt, "mime": MIMES[assets[asset_id].suffix]}
        for name, asset_id in payload["media"].items() if asset_id in assets
    }


def file_response(asset):
    try:
        stream = storage().open(storage_name(asset), "rb")
    except FileNotFoundError as error:
        raise Http404 from error
    response = FileResponse(stream, content_type=MIMES[asset.suffix])
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Disposition"] = f'inline; filename="bild.{asset.suffix}"'
    return response
