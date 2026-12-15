from pathlib import Path

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import F
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from accounts import mfa, role_admin

from . import cms, news, richtext
from .cms_forms import IdentityForm, NewsForm, PageForm, PublishForm, RestoreForm, ThemeForm
from .context import PREVIEW_KEY, theme_context
from .models import Document, MediaAsset, Publication, Revision


def rights(request, key):
    if not cms.known_key(key):
        raise PermissionDenied
    edit = cms.authorized(request, key)
    publish = cms.authorized(request, key, publish=True)
    if not (edit or publish):
        raise PermissionDenied
    return edit, publish


def current_document(key):
    return Document.objects.filter(pk=key).select_related("draft", "published").first()


def form_class(key):
    return ThemeForm if key == "theme" else NewsForm if cms.is_news(key) else PageForm


def list_editor_targets(request, current, search=""):
    targets = [(target, cms.PAGES[target.split(":", 1)[1]] if target.startswith("page:") else "Mitgliederbereich")
               for target in sorted(richtext.TARGETS) if richtext.target_url(target)]
    if search:
        targets = [(target, label) for target, label in targets if search.casefold() in label.casefold()]
    entries = news.visible(None, limit=30, search=search, summary=True)
    targets.extend((f'news:{entry["key"]}', entry["page"]["title"]) for entry in entries)
    audience = current.get("audience", "public")
    if audience in cms.READ_CODES:
        entries = news.visible(request, internal=True, limit=30, search=search, summary=True)
        targets.extend((f'news:{entry["key"]}', entry["page"]["title"]) for entry in entries
                       if audience == "board" or entry["page"]["audience"] == "internal")
    return targets


@never_cache
@require_safe
def editor_targets(request, key):
    edit, _ = rights(request, key)
    if not edit or key == "theme":
        raise PermissionDenied
    doc = current_document(key)
    draft = cms.checked_revision(doc, doc.draft) if doc else None
    current = draft.payload if draft else cms.default_payload(key)
    return JsonResponse({"targets": list_editor_targets(request, current, request.GET.get("q", "")[:120].strip())})


def editor_context(request, key, *, form=None, message=None):
    edit, publish = rights(request, key)
    doc = current_document(key)
    draft = cms.checked_revision(doc, doc.draft) if doc else None
    current = draft.payload if draft else cms.default_payload(key)
    expected = draft.pk if draft else 0
    history = Revision.objects.filter(document_id=key).select_related("author").order_by("-pk")[:50]
    publications = Publication.objects.filter(revision__document_id=key).select_related("actor").order_by("-pk")[:50]
    if edit and form is None:
        form = form_class(key)(payload=current, expected=expected)
    initial_rich = current.get("rich")
    if edit and form is not None and form.is_bound:
        candidate = getattr(form, "cleaned_data", {}).get("rich")
        if candidate is not None:
            initial_rich = candidate
    try:
        initial_rich = richtext.validate_document(initial_rich, enforce_link_limit=False) if initial_rich is not None else None
    except ValidationError:
        initial_rich = None
    if edit and cms.is_news(key) and form is not None:
        field = form.fields["audience"]
        choices = [
            (audience, label) for audience, label in cms.AUDIENCES.items()
            if audience not in cms.READ_CODES or cms.has_permission(request, key, cms.READ_CODES[audience])
        ]
        field.choices = [("", "Bitte Sichtbarkeit wählen")] + choices
        available = {audience for audience, _ in choices}
        missing = [cms.READ_CODES[audience].label for audience in cms.READ_CODES if audience not in available]
        field.help_text = "Nur Zielgruppen mit passendem Leserecht stehen zur Auswahl."
        if missing:
            field.help_text += " Fehlende Rechte: " + ", ".join(missing) + ". Bitte über die Rollenverwaltung zuweisen lassen."
        if not form.is_bound and current.get("audience") not in available:
            # Never silently change a private default to public.
            form.initial["audience"] = ""
    targets = list_editor_targets(request, current) if edit and key != "theme" else []
    now = timezone.now()
    effective = news.effective(doc, now) if doc and cms.is_news(key) else (doc.published if doc else None)
    pending = bool(doc and doc.scheduled_for and doc.scheduled_for > now)
    planned = cms.checked_revision(doc, doc.scheduled) if pending else None
    if draft and effective and draft.pk == effective.pk:
        draft_status = "published"
    elif draft and planned and draft.pk == planned.pk:
        draft_status = "scheduled"
    else:
        draft_status = "changed" if effective or planned else "draft"
    return {
        "key": key, "heading": cms.heading(key), "is_news": cms.is_news(key), "document": doc,
        "draft": draft, "expected": expected, "history": history, "publications": publications,
        "publication_version": doc.publication_version if doc else 0,
        "effective_revision": effective,
        "pending_schedule": pending,
        "planned_revision": planned,
        "draft_status": draft_status,
        "can_discard": bool(doc and cms.is_news(key) and edit and not doc.draft_id and not doc.published_id
                            and not doc.scheduled_id and not doc.revisions.exists() and not doc.media_assets.exists()),
        "can_edit": edit, "can_publish": publish, "restricted": key in cms.RESTRICTED,
        "form": form, "message": message,
        "editor_targets": targets, "editor_initial": initial_rich,
        "theme_pending": cms.theme_draft_pending(doc) if key == "theme" else False,
        "pending_publication": (cms.theme_draft_pending(doc) if key == "theme" else bool(
            doc and draft and (doc.archived_at or draft.pk not in (doc.published_id, doc.scheduled_id))
        )),
        "can_manage_identity": key == "theme" and cms.can_manage_identity(request),
    }


def identity_images(form, current):
    theme_images = []
    theme_image_fields = []
    assets = list(MediaAsset.objects.filter(
        document_id="theme", audience="public", suffix__in=("jpg", "png"),
    ).order_by("-created_at", "-pk")[:40])
    images_by_id = {str(asset.pk): asset for asset in assets}
    for name, label in (("logo", "Logo"), ("favicon", "Favicon"), ("hero", "Titelbild")):
        field = form[f"media_{name}"]
        theme_image_fields.append({
            "field": field, "selected": images_by_id.get(field.value()),
            "slot": name, "label": label,
        })
    published = cms.published_payload("theme") or {}
    active_ids = set(published.get("media", {}).values())
    for asset in assets:
        asset_id = str(asset.pk)
        roles = (("logo", "Logo"), ("favicon", "Favicon"), ("hero", "Titelbild"))
        theme_images.append({
            "asset": asset,
            "can_delete": asset_id not in active_ids,
            "draft_roles": [label for name, label in roles if current.get("media", {}).get(name) == asset_id],
            "published_roles": [label for name, label in roles if published.get("media", {}).get(name) == asset_id],
        })
    return {"theme_images": theme_images, "theme_image_fields": theme_image_fields}


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def identity(request):
    if not cms.can_manage_identity(request, write=request.method == "POST"):
        raise PermissionDenied
    doc = current_document("theme")
    draft = cms.checked_revision(doc, doc.draft) if doc else None
    published = cms.checked_revision(doc, doc.published) if doc else None
    live = published.payload if published else cms.DEFAULT_THEME
    current = draft.payload if draft else live
    expected = draft.pk if draft else 0
    version = doc.publication_version if doc else 0
    form = IdentityForm(
        request.POST if request.method == "POST" else None,
        payload=current, expected=expected, publication_version=version,
    )
    if request.method == "POST" and form.is_valid():
        try:
            cms.save_identity(request, expected=form.cleaned_data["expected"],
                              publication_version=form.cleaned_data["publication_version"],
                              values=form.cleaned_data["identity"])
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Vereinsidentität gespeichert. Die Änderungen sind direkt auf der öffentlichen Webseite sichtbar.")
            return redirect("website:identity")
    return render(request, "website/identity.html", {
        "form": form, "expected": expected, "publication_version": version,
        "pending_identity": cms.identity_values(current) != cms.identity_values(live),
        **identity_images(form, current),
    })


@never_cache
@require_safe
def overview(request):
    entries = []
    for key, label in cms.PAGES.items():
        edit = cms.authorized(request, key)
        publish = cms.authorized(request, key, publish=True)
        if edit or publish:
            entries.append({"key": key, "label": label})
    can_news = cms.authorized(request, "news") or cms.authorized(request, "news", publish=True) or cms.editor_documents(request).exists()
    if not entries:
        if cms.authorized(request, "theme") or cms.authorized(request, "theme", publish=True):
            return redirect("website:cms_edit", key="theme")
        if can_news:
            return redirect("website:news_admin")
        raise PermissionDenied
    docs = {doc.pk: doc for doc in Document.objects.filter(pk__in=[entry["key"] for entry in entries]).select_related("draft", "published")}
    for entry in entries:
        entry["document"] = docs.get(entry["key"])
    return render(request, "website/cms_overview.html", {"entries": entries})


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def edit(request, key):
    can_edit, _ = rights(request, key)
    form = None
    if request.method == "POST":
        if not can_edit:
            raise PermissionDenied
        doc = current_document(key)
        draft = cms.checked_revision(doc, doc.draft) if doc else None
        form = form_class(key)(
            request.POST, payload=draft.payload if draft else cms.default_payload(key),
            expected=draft.pk if draft else 0,
        )
        if form.is_valid():
            actor = mfa.current_account(request)
            if actor is None or not mfa.verified_for(request, actor):
                form.add_error(None, "Deine MFA-bestätigte Sitzung ist abgelaufen. Bitte erneut anmelden; der Entwurf wurde nicht gespeichert.")
                if request.headers.get("Accept") == "application/json":
                    return JsonResponse({"error": "Sitzung abgelaufen. Bitte im zweiten Fenster erneut anmelden und anschließend erneut speichern."}, status=403)
            else:
                try:
                    cms.save_draft(request, key, form.cleaned_data["payload"], form.cleaned_data["expected"],
                                   rebind_media=form.cleaned_data.get("rebind_media", False))
                except ValidationError as error:
                    form.add_error(None, error)
                else:
                    if request.headers.get("Accept") == "application/json":
                        return JsonResponse({"url": reverse("website:cms_edit", kwargs={"key": key})})
                    return redirect("website:cms_edit", key=key)
        if request.headers.get("Accept") == "application/json":
            return JsonResponse({"errors": form.errors.get_json_data()}, status=422)
    return render(request, "website/cms_edit.html", editor_context(request, key, form=form))


@never_cache
@csrf_protect
@require_POST
def publish(request, key):
    cms.require_access(request, key, publish=True, write=True)
    form = PublishForm(request.POST)
    if form.is_valid():
        try:
            cms.publish_revision(request, key, form.cleaned_data["expected"],
                                 publication_version=form.cleaned_data["publication_version"],
                                 publish_at=form.cleaned_data["publish_at"])
        except ValidationError as error:
            message = " ".join(error.messages)
        else:
            if key == "theme":
                request.session.pop(PREVIEW_KEY, None)
            return redirect("website:cms_edit", key=key)
    else:
        message = "Bitte die Veröffentlichung ausdrücklich bestätigen."
    return render(request, "website/cms_edit.html", editor_context(request, key, message=message), status=409)


@never_cache
@csrf_protect
@require_POST
def restore(request, key):
    cms.require_access(request, key, write=True)
    form = RestoreForm(request.POST)
    if form.is_valid():
        try:
            cms.save_draft(
                request, key, None, form.cleaned_data["expected"], restore_id=form.cleaned_data["revision"],
            )
        except ValidationError as error:
            message = " ".join(error.messages)
        else:
            return redirect("website:cms_edit", key=key)
    else:
        message = "Ungültige Revisionsauswahl."
    return render(request, "website/cms_edit.html", editor_context(request, key, message=message), status=409)


@never_cache
@require_safe
def preview(request, key, revision_id, layout="public"):
    rights(request, key)
    revision = Revision.objects.filter(document_id=key, pk=revision_id).first()
    if revision is None:
        raise Http404
    payload = cms.validate(key, revision.payload)
    if key == "theme":
        if layout not in ("public", "portal"):
            raise Http404
        payload = cms.theme_with_identity(payload, cms.published_payload("theme") or cms.DEFAULT_THEME)
        context = {
            **theme_context(payload, preview_id=revision.pk), "local_theme_preview": False, "draft_preview": True,
            "preview_revision": revision,
        }
        if layout == "public":
            context.update({
                "home_page": cms.published_payload("home"),
                "contact_page": cms.published_payload("contact"),
                "join_page": cms.published_payload("join"),
                "published_pages": [(page_key, page["title"]) for page_key in ("history", "goals")
                                    if (page := cms.published_payload(page_key))],
            })
        return render(
            request, "website/cms_portal_preview.html" if layout == "portal" else "website/home.html",
            context,
        )
    if layout != "public":
        raise Http404
    context = {"page": payload, "content_key": key, "local_theme_preview": False, "draft_preview": True,
               "preview_revision": revision}
    if key == "home":
        context["home_page"] = payload
        return render(request, "website/home.html", context)
    return render(request, "website/page.html", context)


@never_cache
@require_safe
def editor_asset(request, licenses=False):
    actor = mfa.current_account(request)
    if not role_admin.local_enabled() or actor is None or not role_admin.eligible_account(actor) or not mfa.verified_for(request, actor):
        raise PermissionDenied
    if not (any(cms.authorized(request, key) for key in (*cms.PAGES, "news"))
            or cms.editor_documents(request).exists()):
        raise PermissionDenied
    path = Path("/opt/editor-assets/LICENSES.txt" if licenses else "/opt/editor-assets/editor.js")
    try:
        stream = path.open("rb")
    except FileNotFoundError as error:
        raise Http404 from error
    return FileResponse(stream, content_type="text/plain; charset=utf-8" if licenses else "text/javascript; charset=utf-8")


@never_cache
@require_safe
def news_admin(request):
    documents = cms.editor_documents(request)
    can_create = cms.authorized(request, "news")
    if not (can_create or cms.authorized(request, "news", publish=True) or documents.exists()):
        raise PermissionDenied
    search = request.GET.get("q", "")[:120].strip()
    if search:
        documents = documents.filter(draft__payload__title__icontains=search)
    page_number = news.page_number(request)
    size = 25
    paging = news.pagination(page_number, documents.count(), size, search)
    if page_number > paging["page_count"]:
        return redirect(request.path + paging["last_page_url"])
    offset = (page_number - 1) * size
    documents = documents.select_related("draft", "published", "scheduled").order_by(
        F("draft__created_at").desc(nulls_last=True), "key",
    )
    batch = list(documents[offset:offset + size])
    entries = []
    now = timezone.now()
    for doc in batch[:size]:
        try:
            draft = cms.checked_revision(doc, doc.draft)
            title = cms.validate(doc.pk, draft.payload)["title"] if draft else "Neuer Entwurf"
        except ValidationError:
            title = "Ungültiger Entwurf"
        effective = news.effective(doc, now)
        pending = bool(doc.scheduled_for and doc.scheduled_for > now)
        planned = doc.scheduled if pending else None

        entries.append({
            "document": doc, "title": title, "effective": effective, "pending": pending,
            "live_audience": effective.payload.get("audience") if effective else None,
            "planned_audience": planned.payload.get("audience") if planned else None,
            "draft_audience": doc.draft.payload.get("audience") if doc.draft else None,
            "has_new_draft": bool(doc.draft_id and doc.draft_id not in (
                effective.pk if effective else None, planned.pk if planned else None,
            )),
        })
    return render(request, "website/news_admin.html", {
        "entries": entries, "can_create": can_create, "search": search,
        **paging,
    })


@never_cache
@csrf_protect
@require_POST
def news_create(request):
    try:
        doc = cms.create_news(request, audience=request.POST.get("audience") or None)
    except ValidationError as error:
        return render(request, "website/news_admin.html", {
            "message": " ".join(error.messages),
        }, status=409)
    return redirect("website:cms_edit", key=doc.pk)


@never_cache
@csrf_protect
@require_POST
def news_archive(request, key):
    cms.require_access(request, key, publish=True, write=True)
    form = PublishForm(request.POST)
    if form.is_valid():
        try:
            cms.archive_news(request, key, form.cleaned_data["expected"],
                             publication_version=form.cleaned_data["publication_version"])
        except ValidationError as error:
            message = " ".join(error.messages)
        else:
            return redirect("website:cms_edit", key=key)
    else:
        message = "Bitte die Archivierung ausdrücklich bestätigen."
    return render(request, "website/cms_edit.html", editor_context(request, key, message=message), status=409)


@never_cache
@csrf_protect
@require_POST
def news_discard(request, key):
    if request.POST.get("confirm") != "on":
        raise PermissionDenied
    try:
        cms.discard_empty_news(request, key)
    except ValidationError as error:
        return render(request, "website/cms_edit.html", editor_context(request, key, message=" ".join(error.messages)), status=409)
    return redirect("website:news_admin")
