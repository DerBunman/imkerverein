from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST, require_safe

from accounts import role_admin

from . import club_identity, cms, media, news
from .models import MediaAsset, Revision

THEME_SLOT_LABELS = dict(media.THEME_SLOTS)


class UploadForm(forms.Form):
    image = forms.FileField()
    alt = forms.CharField(max_length=240, required=False)
    caption = forms.CharField(max_length=240, required=False)
    audience = forms.ChoiceField(choices=list(cms.AUDIENCES.items()))
    theme_slot = forms.ChoiceField(choices=list(THEME_SLOT_LABELS.items()), required=False)
    expected_revision = forms.IntegerField(min_value=0, required=False)
    browser_optimized = forms.BooleanField(required=False)
    publication_version = forms.IntegerField(min_value=0, required=False)


def asset_for(key, asset_id):
    asset = MediaAsset.objects.filter(pk=asset_id, document_id=key, suffix__in=media.FILE_MIMES).first()
    if asset is None:
        raise Http404
    return asset


@never_cache
@csrf_protect
@require_POST
def upload(request, key):
    cms.require_access(request, key, write=True)
    if key == "news":
        raise PermissionDenied
    form = UploadForm(request.POST, request.FILES)
    if form.is_valid() and len(request.FILES) == 1 and len(request.FILES.getlist("image")) == 1:
        slot = form.cleaned_data["theme_slot"] or None
        try:
            asset = media.create(request, key, form.cleaned_data["image"],
                alt=form.cleaned_data["alt"], caption=form.cleaned_data["caption"],
                audience=form.cleaned_data["audience"], theme_slot=slot,
                expected_revision=form.cleaned_data["expected_revision"],
                publication_version=form.cleaned_data["publication_version"])
        except ValidationError as error:
            message = " ".join(error.messages)
        except OSError:
            message = "Bild konnte nicht gespeichert werden. Bitte prüfe den Medienspeicher."
        else:
            if request.headers.get("Accept") == "application/json":
                return JsonResponse({"id": str(asset.pk), "alt": asset.alt, "caption": asset.caption}, status=201)
            if key == "theme":
                if slot:
                    messages.success(request, f"{THEME_SLOT_LABELS[slot]} erfolgreich hochgeladen und direkt auf der öffentlichen Webseite übernommen.")
                    # Browser flag is informational only; never used for validation or access.
                    if form.cleaned_data["browser_optimized"]:
                        messages.info(request, f"Das Bild wurde im Browser automatisch verkleinert bzw. komprimiert. Gespeichert: {asset.width} × {asset.height} Pixel, {asset.size / 1024:.0f} KiB.")
                    return redirect(reverse("website:identity") + "#eigene-vereinsbilder")
                messages.success(request, "Bild erfolgreich hochgeladen. Du kannst es jetzt als Logo, Favicon oder Titelbild auswählen.")
                if cms.can_manage_identity(request):
                    return redirect(reverse("website:identity") + "#vereinsbilder")
                return redirect("website:cms_edit", key=key)
            return redirect("website:cms_edit", key=key)
    else:
        message = "Bitte genau ein JPEG/PNG und die Sichtbarkeit angeben."
    if request.headers.get("Accept") == "application/json":
        return JsonResponse({"error": message}, status=400)
    return render(request, "website/media_error.html", {"message": message, "key": key}, status=400)


class AttachmentUploadForm(forms.Form):
    file = forms.FileField()
    label = forms.CharField(max_length=120, required=False)
    audience = forms.ChoiceField(choices=list(cms.AUDIENCES.items()))


@never_cache
@csrf_protect
@require_POST
def upload_attachment(request, key):
    cms.require_access(request, key, write=True)
    if key in {"theme", "news"}:
        raise PermissionDenied
    form = AttachmentUploadForm(request.POST, request.FILES)
    if not form.is_valid() or len(request.FILES) != 1 or len(request.FILES.getlist("file")) != 1:
        return JsonResponse({"error": "Bitte genau eine PDF-Datei angeben."}, status=400)
    try:
        asset = media.create(request, key, form.cleaned_data["file"],
                             alt=form.cleaned_data["label"] or "PDF-Dokument", caption="",
                             audience=form.cleaned_data["audience"], attachment=True)
    except ValidationError as error:
        return JsonResponse({"error": " ".join(error.messages)}, status=400)
    except OSError:
        return JsonResponse({"error": "Datei konnte nicht gespeichert werden."}, status=400)
    return JsonResponse({"id": str(asset.pk), "label": asset.alt, "size": asset.size}, status=201)


@never_cache
@csrf_protect
@require_POST
def delete_theme_asset(request, asset_id):
    if not cms.can_manage_identity(request, write=True):
        raise PermissionDenied
    if request.POST.get("confirm") != "on":
        raise PermissionDenied
    try:
        media.delete_unused_theme_asset(request, asset_id)
    except ValidationError as error:
        return render(request, "website/media_error.html", {
            "message": " ".join(error.messages), "key": "theme",
            "heading": "Bild konnte nicht gelöscht werden",
        }, status=409)
    messages.success(request, "Nicht verwendetes Bild aus der Bildbibliothek gelöscht.")
    return redirect(reverse("website:identity") + "#vereinsbilder")


@never_cache
@require_safe
def editor(request, key, asset_id):
    if not cms.known_key(key) or not (cms.authorized(request, key) or cms.authorized(request, key, publish=True)):
        raise Http404
    return media.file_response(asset_for(key, asset_id), request)


@never_cache
@require_safe
def preview(request, key, revision_id, asset_id):
    if not cms.known_key(key) or not (cms.authorized(request, key) or cms.authorized(request, key, publish=True)):
        raise Http404
    revision = Revision.objects.filter(pk=revision_id, document_id=key).first()
    if revision is None:
        raise Http404
    try:
        payload = cms.theme_revision_payload(revision) if key == "theme" else cms.validate(key, revision.payload)
        if key == "theme":
            payload = club_identity.with_current_identity(payload)
    except ValidationError as error:
        raise Http404 from error
    return referenced_asset(key, asset_id, payload, request)


def referenced_asset(key, asset_id, payload, request=None, *, public=False):
    if not payload or str(asset_id) not in media.reference_ids(payload):
        raise Http404
    asset = asset_for(key, asset_id)
    try:
        images, attachments = media.reference_types(payload)
    except ValidationError as error:
        raise Http404 from error
    expected = attachments if asset.suffix == "pdf" else images
    if asset.audience != payload.get("audience", "public") or str(asset_id) not in expected:
        raise Http404
    return media.file_response(asset, request, public=public)


@require_safe
def published(request, key, asset_id, internal=False):
    if not role_admin.local_enabled():
        raise Http404
    if cms.is_news(key):
        entries = news.visible(request, internal=internal, key=key, limit=1)
        payload = entries[0]["page"] if entries else None
    elif key == cms.INTERNAL_DOWNLOADS:
        payload = cms.internal_downloads_payload(request) if internal else None
    elif internal:
        raise Http404
    else:
        payload = cms.published_payload(key, request=request)
    return referenced_asset(key, asset_id, payload, request, public=not internal)
