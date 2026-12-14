from pathlib import Path

from django.core.exceptions import PermissionDenied, ValidationError
from django.http import FileResponse, Http404
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from accounts import mfa, role_admin

from . import cms, richtext
from .cms_forms import NewsForm, PageForm, PublishForm, RestoreForm, ThemeForm
from .context import PREVIEW_KEY, theme_context
from .models import Document, Publication, Revision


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
    return {
        "show_cms": True, "key": key, "heading": cms.heading(key), "is_news": cms.is_news(key), "document": doc,
        "draft": draft, "expected": expected, "history": history, "publications": publications,
        "can_edit": edit, "can_publish": publish, "restricted": key in cms.RESTRICTED,
        "form": form, "message": message,
        "editor_targets": [(target, cms.PAGES[target.split(":", 1)[1]] if target.startswith("page:") else "Mitgliederbereich")
                           for target in sorted(richtext.TARGETS) if richtext.target_url(target)],
    }


@never_cache
@require_safe
def overview(request):
    entries = []
    for key, label in cms.KEYS.items():
        edit = cms.authorized(request, key)
        publish = cms.authorized(request, key, publish=True)
        if edit or publish:
            entries.append({"key": key, "label": label})
    can_news = cms.authorized(request, "news") or cms.authorized(request, "news", publish=True)
    if not entries and not can_news:
        raise PermissionDenied
    docs = {doc.pk: doc for doc in Document.objects.filter(pk__in=[entry["key"] for entry in entries]).select_related("draft", "published")}
    for entry in entries:
        entry["document"] = docs.get(entry["key"])
    return render(request, "website/cms_overview.html", {"entries": entries, "show_cms": True, "can_news": can_news})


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
            try:
                cms.save_draft(request, key, form.cleaned_data["payload"], form.cleaned_data["expected"])
            except ValidationError as error:
                form.add_error(None, error)
            else:
                return redirect("website:cms_edit", key=key)
    return render(request, "website/cms_edit.html", editor_context(request, key, form=form))


@never_cache
@csrf_protect
@require_POST
def publish(request, key):
    cms.require_access(request, key, publish=True, write=True)
    form = PublishForm(request.POST)
    if form.is_valid():
        try:
            cms.publish_revision(request, key, form.cleaned_data["expected"], publish_at=form.cleaned_data["publish_at"])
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
        context = {
            **theme_context(payload, preview_id=revision.pk), "local_theme_preview": False, "draft_preview": True,
            "show_cms": True, "preview_revision": revision,
        }
        if layout == "public":
            context.update({
                "home_page": cms.published_payload("home"),
                "contact_page": cms.published_payload("contact"),
                "published_pages": [(page_key, page["title"]) for page_key in ("history", "goals", "join")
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
def editor_asset(request):
    actor = mfa.current_account(request)
    if not role_admin.local_enabled() or actor is None or not role_admin.eligible_account(actor) or not mfa.verified_for(request, actor):
        raise PermissionDenied
    path = Path("/opt/editor-assets/editor.js")
    try:
        stream = path.open("rb")
    except FileNotFoundError as error:
        raise Http404 from error
    return FileResponse(stream, content_type="text/javascript; charset=utf-8")


@never_cache
@require_safe
def news_admin(request):
    if not (cms.authorized(request, "news") or cms.authorized(request, "news", publish=True)):
        raise PermissionDenied
    documents = Document.objects.filter(key__startswith="news-").select_related(
        "draft", "published", "scheduled",
    ).order_by("-draft__created_at", "key")[:100]
    entries = []
    for doc in documents:
        if cms.authorized(request, doc.pk) or cms.authorized(request, doc.pk, publish=True):
            draft = cms.checked_revision(doc, doc.draft)
            entries.append({"document": doc, "title": draft.payload.get("title", "Nachricht") if draft else "Neuer Entwurf"})
    return render(request, "website/news_admin.html", {
        "entries": entries, "can_create": cms.authorized(request, "news"), "show_cms": True,
    })


@never_cache
@csrf_protect
@require_POST
def news_create(request):
    try:
        doc = cms.create_news(request)
    except ValidationError as error:
        return render(request, "website/news_admin.html", {
            "message": " ".join(error.messages), "show_cms": True,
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
            cms.archive_news(request, key, form.cleaned_data["expected"])
        except ValidationError as error:
            message = " ".join(error.messages)
        else:
            return redirect("website:cms_edit", key=key)
    else:
        message = "Bitte die Archivierung ausdrücklich bestätigen."
    return render(request, "website/cms_edit.html", editor_context(request, key, message=message), status=409)
