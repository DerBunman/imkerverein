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
from django.utils.cache import add_never_cache_headers, get_conditional_response
from django.utils.http import quote_etag
from django.utils.text import slugify
from PIL import Image, ImageOps, PngImagePlugin

from accounts import mfa, role_admin

from .models import Document, MediaAsset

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
INPUT_IMAGE_MIMES = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}
FILE_MIMES = {**MIMES, "pdf": "application/pdf"}
MAX_ATTACHMENTS = 10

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
            protected_upload = request.method == "POST" and (
                request.path_info.startswith("/konto/dokumente/verwaltung/")
                or request.path_info == "/konto/profil/oeffentlich/"
            )
            if raw:
                if not isinstance(raw, str) or not raw.isascii() or not raw.isdigit() or len(raw) > 10:
                    return HttpResponse("Ungültige Anfragegröße.", status=400)
                if request.path_info == "/verwaltung/mitglieder/import/":
                    # Confirmation transports the 256 KiB CSV as bounded base64.
                    limit = 448 * 1024
                elif protected_upload:
                    limit = MAX_INPUT + 65536
                else:
                    limit = 32 * 1024 if request.path_info in {"/kontakt/", "/mitglied-werden/", "/mitglied-werden/bestaetigen/"} else (MAX_INPUT + 65536 if upload else 2560 * 1024)
                if int(raw) > limit:
                    if request.path_info == "/konto/profil/oeffentlich/":
                        return HttpResponse(render_to_string("members/profile_upload_limit.html"), status=413)
                    if upload:
                        message = ("Die PDF-Datei überschreitet die Upload-Grenze von 4 MiB."
                                   if request.path_info.endswith("/anhaenge/hochladen/") else
                                   "Das Bild überschreitet die Upload-Grenze von 4 MiB. Bitte verkleinern oder die automatische Bildverkleinerung nutzen.")
                        if request.headers.get("Accept") == "application/json":
                            return JsonResponse({"error": message}, status=413)
                        if request.path_info == reverse("website:media_upload", kwargs={"key": "theme"}):
                            # Runs before session/auth/CSRF middleware: no protected context.
                            return HttpResponse(render_to_string("website/theme_upload_limit.html", {
                                "message": message,
                            }), status=413)
                    return HttpResponse("Anfrage zu groß.", status=413)
            elif upload or protected_upload or request.path_info == "/verwaltung/mitglieder/import/" or request.META.get("HTTP_TRANSFER_ENCODING"):
                return HttpResponse("Anfragegröße fehlt.", status=411)
        return self.get_response(request)


def theme_library():
    return MediaAsset.objects.filter(
        document_id="theme", audience="public", suffix__in=MIMES,
    ).order_by("-created_at", "-pk")[:MAX_DOCUMENT_ASSETS]


def content_image_library(key):
    return MediaAsset.objects.filter(document_id=key, suffix__in=MIMES).order_by(
        "-created_at", "-pk",
    )[:MAX_DOCUMENT_ASSETS]


def valid_id(value):
    if not isinstance(value, str) or ID.fullmatch(value) is None:
        raise ValidationError("Ungültige Bildreferenz.")
    return value


def theme_refs(value):
    if not isinstance(value, dict) or not set(value) <= THEME_FIELDS:
        raise ValidationError("Ungültige Gestaltungsmedien.")
    return {key: valid_id(asset_id) for key, asset_id in value.items()}


def attachment_ids(value):
    if not isinstance(value, list) or len(value) > MAX_ATTACHMENTS:
        raise ValidationError("Maximal zehn PDF-Anhänge sind zulässig.")
    ids = [valid_id(asset_id) for asset_id in value]
    if len(set(ids)) != len(ids):
        raise ValidationError("Doppelte Anhangsreferenz.")
    return ids


def attachment_library(key):
    return MediaAsset.objects.filter(document_id=key, suffix="pdf").order_by(
        "-created_at", "-pk",
    )[:MAX_DOCUMENT_ASSETS]


def image_reference_ids(payload):
    ids = set(payload.get("media", {}).values())
    if payload.get("cover_image"):
        ids.add(payload["cover_image"])

    def visit(node):
        if node["type"] == "mediaImage":
            ids.add(node["attrs"]["id"])
        for child in node.get("content", []):
            visit(child)
    if "rich" in payload:
        visit(payload["rich"])
    return ids


def reference_ids(payload):
    return image_reference_ids(payload) | set(payload.get("attachments", []))


def reference_types(payload):
    images = image_reference_ids(payload)
    attachments = set(payload.get("attachments", []))
    if images & attachments:
        raise ValidationError("Bild- und Anhangsreferenzen dürfen sich nicht überschneiden.")
    return images, attachments


def validate_references(key, payload):
    images, attachments = reference_types(payload)
    ids = images | attachments
    if not ids:
        return
    if len(ids) > MAX_DOCUMENT_ASSETS:
        raise ValidationError("Zu viele Medien.")
    audience = payload.get("audience", "public")
    assets = list(MediaAsset.objects.filter(
        pk__in=ids, document_id=key, audience=audience, suffix__in=FILE_MIMES,
    ))
    if len(assets) != len(ids) or any(
        (asset.suffix == "pdf") != (str(asset.pk) in attachments) for asset in assets
    ):
        raise ValidationError("Medium gehört nicht zu diesem Dokument, Dateityp oder dieser Sichtbarkeit.")
    backend = storage()
    try:
        if any(not backend.exists(storage_name(asset)) or backend.size(storage_name(asset)) != asset.size for asset in assets):
            raise ValidationError("Mindestens eine Mediendatei fehlt oder ist beschädigt.")
    except OSError as error:
        raise ValidationError("Mediendatei konnte nicht geprüft werden.") from error


def encode_clean_image(clean, suffix, max_output):
    """Bound retries; downsample again if a sanitized profile image exceeds its quota."""
    for attempt in range(8):
        buffer = BytesIO()
        if suffix == "png":
            clean.save(buffer, format="PNG")
        else:
            clean.save(buffer, format="JPEG", quality=max(70, 86 - attempt * 4))
        data = buffer.getvalue()
        if data and len(data) <= max_output:
            return suffix, clean.width, clean.height, data
        if max_output == MAX_OUTPUT:
            break
        clean.thumbnail((max(1, int(clean.width * .75)), max(1, int(clean.height * .75))))
    raise ValidationError("Das Bild konnte nicht ausreichend verkleinert werden.")


def encode_image(upload, *, max_output=MAX_OUTPUT):
    if upload.size > MAX_INPUT or upload.content_type not in INPUT_IMAGE_MIMES.values():
        raise ValidationError("Nur JPEG, PNG oder WebP bis 4 MiB sind zulässig.")
    raw = upload.read(MAX_INPUT + 1)
    if not raw or len(raw) > MAX_INPUT:
        raise ValidationError("Bilddatei zu groß oder leer.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(raw), formats=list(INPUT_IMAGE_MIMES)) as source:
                if INPUT_IMAGE_MIMES.get(source.format) != upload.content_type:
                    raise ValidationError("Dateiinhalt stimmt nicht mit dem Bildtyp überein.")
                if source.width * source.height > MAX_PIXELS or max(source.size) > 4096 or getattr(source, "is_animated", False):
                    raise ValidationError("Bildabmessungen zu groß oder Animation nicht zulässig.")
                source.verify()
            with Image.open(BytesIO(raw), formats=list(INPUT_IMAGE_MIMES)) as source:
                source.load()
                ImageOps.exif_transpose(source, in_place=True)
                alpha = "A" in source.getbands() or "transparency" in source.info
                source.thumbnail((1600, 1600))
                mode = "RGBA" if alpha else "RGB"
                with source.convert(mode) as converted, Image.new(mode, converted.size) as clean:
                    clean.paste(converted)
                    return encode_clean_image(clean, "png" if alpha else "jpg", max_output)
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError, Image.DecompressionBombWarning) as error:
        raise ValidationError("Ungültige oder beschädigte Bilddatei.") from error


def storage():
    return FileSystemStorage(location=settings.MEDIA_ROOT)


def storage_name(asset):
    if asset.suffix not in FILE_MIMES:
        raise Http404
    return f"cms/{asset.pk.hex}.{asset.suffix}"


VARIANT_WIDTHS = (320, 800)


def variant_name(asset, width):
    if asset.suffix not in MIMES or width not in VARIANT_WIDTHS:
        raise Http404
    return f"cms/{asset.pk.hex}-{width}.{asset.suffix}"


def variant_payloads(data, suffix, width):
    """Derive bounded thumbnails once, never during a read request."""
    if suffix not in MIMES or width <= min(VARIANT_WIDTHS):
        return {}
    result = {}
    with Image.open(BytesIO(data)) as original:
        for target in VARIANT_WIDTHS:
            if target >= width:
                continue
            image = original.copy()
            image.thumbnail((target, original.height), Image.Resampling.LANCZOS)
            output = BytesIO()
            image.save(output, format="JPEG" if suffix == "jpg" else "PNG",
                       **({"quality": 82, "optimize": True} if suffix == "jpg" else {}))
            encoded = output.getvalue()
            if len(encoded) < len(data):
                result[str(target)] = (encoded, image.width, image.height)
    return result


def store_variants(asset, variants, backend, created_files):
    asset.variants = {}
    for key, (data, width, height) in variants.items():
        expected = variant_name(asset, int(key))
        actual = backend.save(expected, ContentFile(data))
        created_files.append(actual)
        if actual != expected:
            raise ValidationError("Bildvariante konnte nicht eindeutig gespeichert werden.")
        asset.variants[key] = {"size": len(data), "width": width, "height": height}
    asset.variant_size = sum(item["size"] for item in asset.variants.values())


def check_quota(key, *, additional=0):
    totals = MediaAsset.objects.aggregate(original=Sum("size"), variants=Sum("variant_size"))
    total = (totals["original"] or 0) + (totals["variants"] or 0)
    if (total + additional > MAX_STORAGE or total >= MAX_STORAGE
            or MediaAsset.objects.count() >= MAX_ASSETS
            or MediaAsset.objects.filter(document_id=key).count() >= MAX_DOCUMENT_ASSETS):
        raise ValidationError("Medienkontingent ausgeschöpft.")


def _clone_for_audience(asset, actor, audience, backend, created_files):
    maximum = MAX_INPUT if asset.suffix == "pdf" else MAX_OUTPUT
    if asset.size > maximum:
        raise ValidationError("Mediendatei zu groß.")
    try:
        with backend.open(storage_name(asset), "rb") as stream:
            data = stream.read(maximum + 1)
    except OSError as error:
        raise ValidationError("Mediendatei konnte nicht gelesen werden.") from error
    if len(data) != asset.size:
        raise ValidationError("Mediendatei fehlt oder ist beschädigt.")
    variants = variant_payloads(data, asset.suffix, asset.width)
    check_quota(asset.document_id, additional=asset.size + sum(len(item[0]) for item in variants.values()))
    clone = MediaAsset(document_id=asset.document_id, author=actor, audience=audience,
                       suffix=asset.suffix, size=asset.size, width=asset.width, height=asset.height,
                       alt=asset.alt, caption=asset.caption)
    expected = storage_name(clone)
    name = backend.save(expected, ContentFile(data))
    created_files.append(name)
    if name != expected:
        raise ValidationError("Medium konnte nicht eindeutig gespeichert werden.")
    store_variants(clone, variants, backend, created_files)
    clone.save(force_insert=True)
    return clone


def _rebind_media(payload, mapping):
    def visit(node):
        if node["type"] == "mediaImage":
            attrs = node["attrs"]
            attrs["id"] = mapping.get(attrs["id"], attrs["id"])
        for child in node.get("content", []):
            visit(child)
    if "rich" in payload:
        visit(payload["rich"])
    if payload.get("cover_image"):
        payload["cover_image"] = mapping.get(payload["cover_image"], payload["cover_image"])
    if "attachments" in payload:
        payload["attachments"] = [mapping.get(asset_id, asset_id) for asset_id in payload["attachments"]]


def copy_for_audience(request, document, actor, payload, created_files):
    """Explicit, revision-safe copies. Caller owns the transaction and cleanup."""
    from . import cms

    audience = payload["audience"]
    images, attachments = reference_types(payload)
    ids = images | attachments
    if not ids:
        return
    if len(ids) > MAX_DOCUMENT_ASSETS:
        raise ValidationError("Zu viele Medien.")
    assets = list(MediaAsset.objects.filter(pk__in=ids, document=document, suffix__in=FILE_MIMES))
    if len(assets) != len(ids) or any(
        (asset.suffix == "pdf") != (str(asset.pk) in attachments) for asset in assets
    ):
        raise ValidationError("Medium gehört nicht zu diesem Dokument oder Dateityp.")
    backend = storage()
    mapping = {}
    for asset in assets:
        if asset.audience == audience:
            continue
        if asset.audience not in cms.AUDIENCES:
            raise ValidationError("Ungültige Mediensichtbarkeit.")
        cms.require_audience(request, document.pk, asset.audience, write=True)
        cms.require_audience(request, document.pk, audience, write=True)
        clone = _clone_for_audience(asset, actor, audience, backend, created_files)
        mapping[str(asset.pk)] = str(clone.pk)

    _rebind_media(payload, mapping)


def _check_upload_access(request, key, audience, attachment, theme_slot):
    from . import cms

    cms.require_access(request, key, write=True)
    if key == "news" or not cms.known_key(key) or audience not in cms.AUDIENCES:
        raise PermissionDenied
    if attachment and (key == "theme" or theme_slot is not None):
        raise PermissionDenied


def _check_upload_theme_slot(request, key, theme_slot, expected_revision, publication_version):
    from . import cms

    if theme_slot is not None and (
        key != "theme" or theme_slot not in THEME_FIELDS or expected_revision is None or publication_version is None
    ):
        raise ValidationError("Ungültige Bildzuordnung oder fehlende Entwurfsversion.")
    if theme_slot is not None:
        cms.require_access(request, key, publish=True, write=True)


def _check_upload_audience(request, key, audience):
    from . import cms

    if not cms.is_news(key) and audience != ("internal" if key == cms.INTERNAL_DOWNLOADS else "public"):
        raise ValidationError("Ungültige Mediensichtbarkeit für diese Seite.")
    if cms.is_news(key):
        cms.require_audience(request, key, audience, write=True)


def _locked_upload_document(request, key, audience):
    from . import cms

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
    if cms.is_page(key) and doc.archived_at is not None:
        raise ValidationError("Archivierte Seiten zuerst wiederherstellen.")
    return doc, actor


def create(request, key, upload, *, alt, caption, audience, theme_slot=None, expected_revision=None,
           publication_version=None, attachment=False):
    from . import club_identity, cms

    _check_upload_access(request, key, audience, attachment, theme_slot)
    _check_upload_theme_slot(request, key, theme_slot, expected_revision, publication_version)
    _check_upload_audience(request, key, audience)
    alt = cms.text(alt, 240)
    caption = cms.text(caption, 240)
    check_quota(key)
    if attachment:
        from .pdf_validation import validate_pdf

        data = validate_pdf(upload)
        suffix, width, height = "pdf", 0, 0
    else:
        suffix, width, height, data = encode_image(upload)
    variants = variant_payloads(data, suffix, width)
    backend = storage()
    created_files = []
    try:
        with transaction.atomic():
            doc, actor = _locked_upload_document(request, key, audience)
            if theme_slot is not None:
                cms.require_access(request, key, publish=True, write=True)
                cms.check_expected(doc, expected_revision)
                cms.check_publication_version(doc, publication_version)
            check_quota(key, additional=len(data) + sum(len(item[0]) for item in variants.values()))
            asset = MediaAsset(
                document=doc, author=actor, audience=audience, suffix=suffix,
                width=width, height=height, size=len(data), alt=alt, caption=caption,
            )
            expected = storage_name(asset)
            name = backend.save(expected, ContentFile(data))
            created_files.append(name)
            if name != expected:
                raise ValidationError("Bild konnte nicht eindeutig gespeichert werden.")
            store_variants(asset, variants, backend, created_files)
            asset.save(force_insert=True)
            if theme_slot is not None:
                club_identity.save(request, expected=expected_revision, publication_version=publication_version,
                                  slot=theme_slot, asset_id=str(asset.pk))
            return asset
    except Exception:
        for name in created_files:
            backend.delete(name)
        raise


@transaction.atomic
def delete_unused_theme_asset(request, asset_id):
    from . import club_identity, cms

    # Same lock order as save/publish/upload: prevent concurrent assignment.
    doc, actor = cms.locked_document(request, "theme", publish=True)
    cms.require_access(request, "theme", write=True)
    asset = MediaAsset.objects.filter(
        pk=asset_id, document=doc, audience="public", suffix__in=MIMES,
    ).select_for_update().first()
    if asset is None:
        raise Http404
    club_identity.prepare_image_removal(doc, actor, str(asset.pk))

    names = [storage_name(asset), *(variant_name(asset, int(key)) for key in asset.variants)]
    backend = storage()
    actor_id = actor.pk
    asset.delete()

    def cleanup():
        # Never remove the file before the database transaction has committed.
        # An I/O error leaves an orphan, not a broken revision.
        logger.info("Inactive theme asset deleted: asset=%s actor=%s", asset_id, actor_id)
        try:
            for name in names:
                backend.delete(name)
        except OSError:
            logger.exception("Could not remove unused theme asset file: asset=%s", asset_id)

    transaction.on_commit(cleanup)


def url(key, asset_id, *, preview_id=None, internal=False):
    if preview_id is not None:
        return reverse("website:media_preview", kwargs={"key": key, "revision_id": preview_id, "asset_id": asset_id})
    return reverse("website:media_internal" if internal else "website:media_public", kwargs={"key": key, "asset_id": asset_id})


def image_info(asset, *, preview_id=None, internal=False):
    base = url(asset.document_id, asset.pk, preview_id=preview_id, internal=internal)
    sources = [f"{base}?w={key} {item['width']}w" for key, item in asset.variants.items()]
    if sources:
        sources.append(f"{base} {asset.width}w")
    return {"url": base, "srcset": ", ".join(sources), "width": asset.width,
            "height": asset.height, "alt": asset.alt, "caption": asset.caption,
            "mime": MIMES[asset.suffix]}


def rich_image_info(key, document, *, audience, preview_id=None, internal=False):
    ids = reference_types({"rich": document})[0]
    if not ids:
        return {}
    return {str(asset.pk): image_info(asset, preview_id=preview_id, internal=internal)
            for asset in MediaAsset.objects.filter(pk__in=ids, document_id=key, audience=audience,
                                                  suffix__in=MIMES)}


def theme_assets(payload, preview_id=None):
    if not role_admin.local_enabled() or not payload.get("media"):
        return {}
    assets = {str(asset.pk): asset for asset in MediaAsset.objects.filter(
        pk__in=payload["media"].values(), document_id="theme", audience="public", suffix__in=MIMES,
    )}
    return {
        name: image_info(assets[asset_id], preview_id=preview_id)
        for name, asset_id in payload["media"].items() if asset_id in assets
    }


def cover_asset(key, payload, *, preview_id=None, internal=False):
    asset_id = payload.get("cover_image")
    if not asset_id or not role_admin.local_enabled():
        return None
    asset = MediaAsset.objects.filter(pk=asset_id, document_id=key,
        audience=payload.get("audience", "public"), suffix__in=MIMES).first()
    if asset is None:
        return None
    return image_info(asset, preview_id=preview_id, internal=internal)


def file_response(asset, request=None, *, public=False):
    backend = storage()
    name = storage_name(asset)
    expected_size = asset.size
    width = request.GET.get("w") if request is not None else None
    if width is not None:
        if width not in {"320", "800"} or width not in asset.variants:
            raise Http404
        name = variant_name(asset, int(width))
        expected_size = asset.variants[width]["size"]
    try:
        if backend.size(name) != expected_size:
            raise Http404
        if public and asset.suffix in MIMES:
            # Authorization/publication checks have already succeeded.
            etag = quote_etag(f"{asset.pk.hex}-{width or 'original'}-{expected_size}-{backend.get_modified_time(name).timestamp()}")
            response = get_conditional_response(request, etag=etag)
            if response is not None:
                response["ETag"] = etag
                response["Cache-Control"] = "private, no-cache, max-age=0, must-revalidate"
                return response
        else:
            etag = None
        stream = backend.open(name, "rb")
    except FileNotFoundError as error:
        raise Http404 from error
    if asset.suffix == "pdf":
        label = asset.alt.removesuffix(".pdf").removesuffix(".PDF")
        filename = (slugify(label)[:100] or "dokument") + ".pdf"
        response = FileResponse(stream, content_type=FILE_MIMES[asset.suffix],
                                as_attachment=True, filename=filename)
        response["Content-Security-Policy"] = "sandbox; default-src 'none'"
    else:
        response = FileResponse(stream, content_type=MIMES[asset.suffix])
        response["Content-Disposition"] = f'inline; filename="bild.{asset.suffix}"'
    response["X-Content-Type-Options"] = "nosniff"
    if etag:
        response["ETag"] = etag
        response["Cache-Control"] = "private, no-cache, max-age=0, must-revalidate"
    else:
        add_never_cache_headers(response)
    return response
