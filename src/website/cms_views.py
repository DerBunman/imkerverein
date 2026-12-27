from contextlib import suppress
from pathlib import Path
from urllib.parse import urlencode

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import F, Q
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from accounts import mfa, role_admin
from events import links as event_links
from orders import links as order_links

from . import club_identity, cms, media, news, richtext
from .cms_forms import (
    BoundedJSONField,
    CreatePageForm,
    IdentityForm,
    NewsForm,
    PageForm,
    PublishForm,
    RestoreForm,
    ThemeForm,
)
from .context import PREVIEW_KEY, theme_context
from .models import Document, Publication, Revision
from .publication_status import publication_state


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


def editor_form(key, *args, **kwargs):
    if key != "theme":
        kwargs["key"] = key
    return form_class(key)(*args, **kwargs)


# Presentation metadata for typed, server-authorized internal references.
LINK_TARGET_TYPES = (
    {"kind": "page", "prefix": "Seite", "label": "Seiten", "icon": "pages"},
    {"kind": "news", "prefix": "News", "label": "News", "icon": "news"},
    {"kind": "event", "prefix": "Termin", "label": "Termine", "icon": "calendar"},
    {"kind": "equipment", "prefix": "Geräte", "label": "Geräteverleih", "icon": "wrench"},
    {"kind": "campaign", "prefix": "Bestellkampagne", "label": "Sammelbestellungen", "icon": "tag"},
    {"kind": "action", "prefix": "Funktion", "label": "Vereinsfunktionen", "icon": "dashboard"},
)


def group_editor_targets(targets):
    return [
        {**kind, "targets": [(value, label) for value, label in targets
                             if value.split(":", 1)[0] == kind["kind"]]}
        for kind in LINK_TARGET_TYPES
        if kind["kind"] not in {"equipment", "campaign"}
        or any(value.split(":", 1)[0] == kind["kind"] for value, _ in targets)
    ]


def list_editor_targets(request, current, search=""):
    audience = current.get("audience", "public")
    targets = [(target, cms.PAGES[target.split(":", 1)[1]] if target.startswith("page:") else richtext.ACTION_TARGETS[target][0])
               for target in sorted(richtext.TARGETS)
               if richtext.target_url(target, request=request, source_audience=audience)]
    targets.extend((f"page:{key}", payload["title"]) for key, payload in cms.public_custom_pages())
    if richtext.target_url(richtext.EQUIPMENT_TARGET, request=request, source_audience=audience):
        targets.append((richtext.EQUIPMENT_TARGET, "Geräteverleih und Reservierungen"))
    if audience in {"internal", "board"}:
        targets.extend(order_links.editor_targets(request, search))
    if search:
        targets = [(target, label) for target, label in targets if search.casefold() in label.casefold()]
    entries = news.visible(None, limit=30, search=search, summary=True)
    targets.extend((f'news:{entry["key"]}', entry["page"]["title"]) for entry in entries)
    targets.extend(event_links.public_targets(search))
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


@never_cache
@csrf_protect
@require_POST
def editor_link_check(request, key):
    # This endpoint does not resolve arbitrary submitted URLs, only bounded,
    # typed internal references under the same permissions as the editor.
    cms.require_access(request, key, write=True)
    if key in {"theme", "news"}:
        raise PermissionDenied
    audience = request.POST.get("audience", "public")
    if audience not in cms.AUDIENCES or (not cms.is_news(key) and audience != "public"):
        return JsonResponse({"error": "Ungültige Sichtbarkeit."}, status=400)
    cms.require_audience(request, key, audience, write=True)
    try:
        value = BoundedJSONField(required=True).clean(request.POST.get("rich"))
        value = richtext.validate_document(value)
        warnings = richtext.link_warnings(value, request=request, source_audience=audience)
    except ValidationError:
        return JsonResponse({"error": "Der Inhalt konnte nicht geprüft werden."}, status=400)
    return JsonResponse({"warnings": warnings})


def _editor_document_state(request, key):
    edit, publish = rights(request, key)
    doc = current_document(key)
    draft = cms.checked_revision(doc, doc.draft) if doc else None
    current = draft.payload if draft else cms.default_payload(key)
    archived_page = bool(doc and cms.is_page(key) and doc.archived_at)
    return edit and not archived_page, publish, doc, draft, current, archived_page


def _editor_form_state(key, current, expected, edit, form):
    if edit and form is None:
        return editor_form(key, payload=current, expected=expected)
    return form


def _editor_initial_rich(edit, current, form):
    initial_rich = current.get("rich")
    if edit and form is not None and form.is_bound:
        candidate = getattr(form, "cleaned_data", {}).get("rich")
        if candidate is not None:
            initial_rich = candidate
    if initial_rich is None:
        return None
    try:
        return richtext.validate_document(initial_rich, enforce_link_limit=False)
    except ValidationError:
        return None


def _configure_audience_options(request, key, form, current):
    field = form.fields["audience"]
    choices = [
        (audience, label) for audience, label in cms.AUDIENCES.items()
        if (audience not in cms.READ_CODES
            or cms.has_permission(request, key, cms.READ_CODES[audience]))
    ]
    field.choices = [("", "Bitte Sichtbarkeit wählen")] + choices
    available = {audience for audience, _ in choices}
    missing = [
        cms.READ_CODES[audience].label
        for audience in cms.READ_CODES
        if audience not in available
    ]
    field.help_text = "Nur Zielgruppen mit passendem Leserecht stehen zur Auswahl."
    if missing:
        field.help_text += (
            " Fehlende Rechte: " + ", ".join(missing)
            + ". Bitte über die Rollenverwaltung zuweisen lassen."
        )
    if not form.is_bound and current.get("audience") not in available:
        # Never silently change a private default to public.
        form.initial["audience"] = ""


def _editor_link_warnings(request, key, current, form, initial_rich):
    audience = current.get("audience", "public")
    if form is not None and form.is_bound and cms.is_news(key):
        audience = getattr(form, "cleaned_data", {}).get("audience", audience)
    if audience not in cms.AUDIENCES:
        audience = "public"
    return richtext.link_warnings(initial_rich, request=request, source_audience=audience)


def _editor_archive_flags(key, doc, publish, archived_page):
    archivable = publish and cms.can_archive_page(key)
    return {
        "can_archive_page": bool(archivable and not archived_page
                                 and not (doc and (doc.published_id or doc.scheduled_id))),
        "can_restore_page": bool(archivable and archived_page),
    }


def _editor_can_discard(key, doc, edit):
    return bool(
        doc and cms.is_news(key) and edit and not doc.draft_id and not doc.published_id
        and not doc.scheduled_id and not doc.revisions.exists() and not doc.media_assets.exists()
    )


def _editor_publication_context(key, doc, edit, publish, archived_page):
    state = publication_state(key, doc, timezone.now())
    archive_flags = _editor_archive_flags(key, doc, publish, archived_page)
    can_unpublish = bool(
        publish and cms.is_page(key) and key not in cms.RESTRICTED and state.effective
    )
    return {
        "can_unpublish": can_unpublish,
        "can_archive_page": archive_flags["can_archive_page"],
        "can_restore_page": archive_flags["can_restore_page"],
        "publication_version": doc.publication_version if doc else 0,
        "effective_revision": state.effective,
        "pending_schedule": state.planned is not None,
        "planned_revision": state.planned,
        "draft_status": state.draft_status,
        "can_discard": _editor_can_discard(key, doc, edit),
        "theme_pending": state.pending_publication if key == "theme" else False,
        "pending_publication": state.pending_publication,
    }


def _editor_can_manage_identity(request, key):
    return key == "theme" and cms.can_manage_identity(request)


def editor_context(request, key, *, form=None, message=None):
    edit, publish, doc, draft, current, archived_page = _editor_document_state(request, key)
    expected = draft.pk if draft else 0
    history = Revision.objects.filter(document_id=key).select_related("author").order_by("-pk")[:50]
    publications = Publication.objects.filter(revision__document_id=key).select_related("actor").order_by("-pk")[:50]
    form = None if archived_page else _editor_form_state(key, current, expected, edit, form)
    initial_rich = _editor_initial_rich(edit, current, form)
    if edit and cms.is_news(key) and form is not None:
        _configure_audience_options(request, key, form, current)
    targets = list_editor_targets(request, current) if edit and key != "theme" else []
    warnings = _editor_link_warnings(request, key, current, form, initial_rich)
    publication = _editor_publication_context(key, doc, edit, publish, archived_page)
    return {
        "key": key, "heading": cms.heading(key), "is_news": cms.is_news(key), "document": doc,
        "can_unpublish": publication["can_unpublish"],
        "archived_page": archived_page,
        "can_archive_page": publication["can_archive_page"],
        "can_restore_page": publication["can_restore_page"],
        "draft": draft, "expected": expected, "history": history, "publications": publications,
        "publication_version": publication["publication_version"],
        "effective_revision": publication["effective_revision"],
        "pending_schedule": publication["pending_schedule"],
        "planned_revision": publication["planned_revision"],
        "draft_status": publication["draft_status"],
        "can_discard": publication["can_discard"],
        "can_edit": edit, "can_publish": publish, "restricted": key in cms.RESTRICTED,
        "form": form, "message": message,
        "editor_targets": targets, "editor_target_groups": group_editor_targets(targets),
        "editor_initial": initial_rich, "link_warnings": warnings,
        "theme_pending": publication["theme_pending"],
        "pending_publication": publication["pending_publication"],
        "can_manage_identity": _editor_can_manage_identity(request, key),
    }


def identity_images(form, current, published):
    theme_images = []
    theme_image_fields = []
    assets = form.assets
    images_by_id = {str(asset.pk): asset for asset in assets}
    for name, label in media.THEME_SLOTS:
        field = form[f"media_{name}"]
        theme_image_fields.append({
            "field": field, "selected": images_by_id.get(field.value()),
            "slot": name, "label": label,
        })
    active_ids = set(published.get("media", {}).values())
    for asset in assets:
        asset_id = str(asset.pk)
        theme_images.append({
            "asset": asset,
            "can_delete": asset_id not in active_ids,
            "draft_roles": [label for name, label in media.THEME_SLOTS if current.get("media", {}).get(name) == asset_id],
            "published_roles": [label for name, label in media.THEME_SLOTS if published.get("media", {}).get(name) == asset_id],
        })
    return {"theme_images": theme_images, "theme_image_fields": theme_image_fields}


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def identity(request):
    if not cms.can_manage_identity(request, write=request.method == "POST"):
        raise PermissionDenied
    state = club_identity.read_state()
    form = IdentityForm(
        request.POST if request.method == "POST" else None,
        payload=state.selected, expected=state.expected, publication_version=state.publication_version,
    )
    if request.method == "POST" and form.is_valid():
        try:
            club_identity.save(request, expected=form.cleaned_data["expected"],
                              publication_version=form.cleaned_data["publication_version"],
                              values=form.cleaned_data["identity"])
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Vereinsidentität gespeichert. Die Änderungen sind direkt auf der öffentlichen Webseite sichtbar.")
            return redirect("website:identity")
    return render(request, "website/identity.html", {
        "form": form, "expected": state.expected, "publication_version": state.publication_version,
        "pending_identity": state.has_legacy_selection,
        **identity_images(form, state.selected, state.live),
    })


@never_cache
@require_safe
def overview(request):
    entries = [{"key": key, "label": cms.PAGES.get(key, key)} for key in cms.editable_page_keys(request)]
    can_news = cms.authorized(request, "news") or cms.authorized(request, "news", publish=True) or cms.editor_documents(request).exists()
    if not entries:
        if cms.authorized(request, "theme") or cms.authorized(request, "theme", publish=True):
            return redirect("website:cms_edit", key="theme")
        if can_news:
            return redirect("website:news_admin")
        raise PermissionDenied
    archived_keys = set(Document.objects.filter(
        pk__in=[entry["key"] for entry in entries], archived_at__isnull=False,
    ).values_list("pk", flat=True))
    show_archive = request.GET.get("archived") == "1"
    if show_archive:
        entries = [entry for entry in entries if entry["key"] in archived_keys]
    else:
        # Stable partition before pagination: every active page precedes the archive.
        entries.sort(key=lambda entry: entry["key"] in archived_keys)
    search = request.GET.get("q", "")[:120].strip()
    if search:
        title_keys = set(Document.objects.filter(
            pk__in=[entry["key"] for entry in entries], draft__payload__title__icontains=search,
        ).values_list("pk", flat=True))
        entries = [entry for entry in entries if search.casefold() in entry["label"].casefold()
                   or entry["key"] in title_keys]
    page = Paginator(entries, 25).get_page(request.GET.get("page"))
    docs = {doc.pk: doc for doc in Document.objects.filter(pk__in=[entry["key"] for entry in page]).select_related("draft", "published")}
    for entry in page:
        doc = docs.get(entry["key"])
        entry["document"] = doc
        if cms.is_custom_page(entry["key"]) and doc and doc.draft_id:
            with suppress(ValidationError):
                entry["label"] = cms.validate(doc.pk, cms.checked_revision(doc, doc.draft).payload)["title"]
    return render(request, "website/cms_overview.html", {
        "entries": page.object_list, "paging": page, "show_archive": show_archive,
        "archived_count": len(archived_keys), "can_create": cms.can_create_page(request),
        "search": search, "filter_query": urlencode({
            **({"archived": "1"} if show_archive else {}), **({"q": search} if search else {}),
        }),
    })


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def page_create(request):
    if not cms.can_create_page(request):
        raise PermissionDenied
    form = CreatePageForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        try:
            doc = cms.create_page(request, **form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            return redirect("website:cms_edit", key=doc.pk)
    return render(request, "website/cms_page_create.html", {"form": form})


@never_cache
@csrf_protect
@require_POST
def page_unpublish(request, key):
    cms.require_access(request, key, publish=True, write=True)
    form = PublishForm(request.POST)
    if form.is_valid() and form.cleaned_data["publish_at"] is None:
        try:
            cms.unpublish_page(request, key, form.cleaned_data["expected"],
                               publication_version=form.cleaned_data["publication_version"])
        except ValidationError as error:
            message = " ".join(error.messages)
        else:
            return redirect("website:cms_edit", key=key)
    else:
        message = "Bitte die Rücknahme ausdrücklich bestätigen."
    return render(request, "website/cms_edit.html", editor_context(request, key, message=message), status=409)


@never_cache
@csrf_protect
@require_POST
def page_archive(request, key, archived=True):
    cms.require_access(request, key, publish=True, write=True)
    form = PublishForm(request.POST)
    if form.is_valid() and form.cleaned_data["publish_at"] is None:
        try:
            cms.set_page_archived(request, key, form.cleaned_data["expected"],
                                  publication_version=form.cleaned_data["publication_version"],
                                  archived=archived)
        except ValidationError as error:
            message = " ".join(error.messages)
        else:
            return redirect(reverse("website:cms") + ("?archived=1" if archived else ""))
    else:
        message = "Bitte die Aktion ausdrücklich bestätigen."
    return render(request, "website/cms_edit.html", editor_context(request, key, message=message), status=409)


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
        form = editor_form(
            key, request.POST, payload=draft.payload if draft else cms.default_payload(key),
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
    payload = cms.theme_revision_payload(revision) if key == "theme" else cms.validate(key, revision.payload)
    if key == "theme":
        if layout not in ("public", "portal"):
            raise Http404
        payload = club_identity.with_current_identity(payload)
        context = {
            **theme_context(payload, preview_id=revision.pk), "local_theme_preview": False, "draft_preview": True,
            "preview_revision": revision,
        }
        if layout == "public":
            context.update({
                "home_page": cms.published_payload("home", request=request),
                "about_page": cms.published_payload("about", request=request),
                "contact_page": cms.published_payload("contact", request=request),
                "join_page": cms.published_payload("join", request=request),
                "published_pages": cms.about_page_links(request),
            })
        return render(
            request, "website/cms_portal_preview.html" if layout == "portal" else "website/home.html",
            context,
        )
    if layout != "public":
        raise Http404
    context = {"page": payload, "content_key": key, "local_theme_preview": False, "draft_preview": True,
               "preview_revision": revision, "news_article": cms.is_news(key),
               "link_warnings": richtext.link_warnings(payload.get("rich"), request=request,
                                                       source_audience=payload.get("audience", "public"))}
    if cms.is_news(key):
        excerpt, candidate = news.teaser(payload)
        entry = {"page": payload, "key": key, "excerpt": excerpt}
        if candidate:
            image = media.cover_asset(key, {**payload, "cover_image": candidate["id"]}, preview_id=revision.pk)
            if image:
                entry["image"] = {**image, "alt": candidate.get("alt", image["alt"])}
        context["entry"] = entry
    if key in {"home", "about"}:
        context.update({
            "home_page": payload if key == "home" else cms.published_payload("home", request=request),
            "about_page": payload if key == "about" else cms.published_payload("about", request=request),
            "contact_page": cms.published_payload("contact", request=request),
            "join_page": cms.published_payload("join", request=request),
            "published_pages": cms.about_page_links(request),
        })
        return render(request, "website/home.html", context)
    return render(request, "website/page.html", context)


@never_cache
@require_safe
def editor_asset(request, licenses=False):
    actor = mfa.current_account(request)
    if not role_admin.operations_enabled() or actor is None or not role_admin.eligible_account(actor) or not mfa.verified_for(request, actor):
        raise PermissionDenied
    if not (any(cms.authorized(request, key) for key in (*cms.PAGES, "news"))
            or cms.editor_documents(request).exists()
            or cms.custom_editor_documents(request).exists()):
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
    now = timezone.now()
    status_choices = (
        ("active", "Nicht archiviert"), ("published", "Mit veröffentlichter Fassung"),
        ("scheduled", "Mit zukünftigem Termin"), ("draft", "Nur Entwurf"), ("archived", "Archiviert"),
    )
    status = request.GET.get("status", "")
    if status not in dict(status_choices):
        status = ""
    active = Q(archived_at__isnull=True)
    due = Q(scheduled__isnull=False, scheduled_for__lte=now)
    future = Q(scheduled__isnull=False, scheduled_for__gt=now)
    published = due | Q(published__isnull=False)
    states = {
        "active": active, "published": active & published, "scheduled": active & future,
        "draft": active & ~published & ~future, "archived": ~active,
    }
    if status:
        documents = documents.filter(states[status])
    page_number = news.page_number(request)
    size = 25
    paging = news.pagination(page_number, documents.count(), size, search, filters={"status": status} if status else None)
    if page_number > paging["page_count"]:
        return redirect(request.path + paging["last_page_url"])
    offset = (page_number - 1) * size
    documents = documents.select_related("draft", "published", "scheduled").order_by(
        F("draft__created_at").desc(nulls_last=True), "key",
    )
    batch = list(documents[offset:offset + size])
    entries = []
    for doc in batch[:size]:
        try:
            draft = cms.checked_revision(doc, doc.draft)
            title = cms.validate(doc.pk, draft.payload)["title"] if draft else "Neuer Entwurf"
        except ValidationError:
            title = "Ungültiger Entwurf"
        state = publication_state(doc.pk, doc, now)
        entries.append({
            "document": doc, "title": title, "effective": state.effective, "pending": state.planned is not None,
            "live_audience": state.audience(state.effective),
            "planned_audience": state.audience(state.planned),
            "draft_audience": state.audience(state.draft),
            "has_new_draft": state.pending_publication,
        })
    return render(request, "website/news_admin.html", {
        "entries": entries, "can_create": can_create, "search": search,
        "status": status, "status_choices": status_choices, **paging,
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
