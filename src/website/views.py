from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST, require_safe

from accounts import mfa, portal_redirect

from . import cms, news
from .context import PREVIEW_KEY, local_preview_enabled
from .theme import PRESETS

# Code-owned SVG placeholder; not the club's approved logo.
FAVICON = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
<path fill="#294638" d="M16 4h32l16 28-16 28H16L0 32z"/>
<path fill="#e5ac36" d="M25 20h5v24h-5zM34 20h5v24h-5z"/></svg>"""


@never_cache
@require_safe
def home(request):
    pages = []
    for key in ("history", "goals"):
        payload = cms.published_payload(key)
        if payload:
            pages.append((key, payload["title"]))
    public_news, public_news_total = news.visible(request, limit=6, summary=True, teasers=True, include_total=True, full_first=2)
    return render(request, "website/home.html", {
        "home_page": cms.published_payload("home"),
        "about_page": cms.published_payload("about"),
        "contact_page": cms.published_payload("contact"),
        "join_page": cms.published_payload("join"),
        "published_pages": pages,
        "public_news": public_news, "public_news_total": public_news_total,
    })


@never_cache
@require_safe
def page(request, key):
    if key not in cms.PAGES or key == "home":
        raise Http404
    payload = cms.published_payload(key)
    if payload is None:
        raise Http404
    return render(request, "website/page.html", {"page": payload, "content_key": key})


@never_cache
@csrf_protect
@require_POST
def preview(request):
    if not local_preview_enabled():
        raise PermissionDenied
    preset = request.POST.get("preset")
    target = request.POST.get("return_to")
    if preset not in (*PRESETS, "published") or target not in ("public", "account", "theme"):
        return HttpResponse("Ungültige Designauswahl.", status=400)
    if target == "theme" and not (cms.authorized(request, "theme") or cms.authorized(request, "theme", publish=True)):
        raise PermissionDenied
    if preset == "published":
        request.session.pop(PREVIEW_KEY, None)
    else:
        request.session[PREVIEW_KEY] = preset
    if target == "theme":
        return redirect("website:cms_edit", key="theme")
    return redirect("accounts:home" if target == "account" else "website:home")


@require_safe
def favicon(request):
    return HttpResponse(FAVICON, content_type="image/svg+xml")


def internal_mfa_redirect(request):
    actor = mfa.current_account(request)
    if actor is not None and mfa.requires_mfa(actor) and not mfa.verified_for(request, actor):
        portal_redirect.remember_destination(request, request.get_full_path())
        return redirect("accounts:mfa_challenge" if mfa.has_device(actor) else "accounts:mfa_setup")
    return None


@never_cache
@require_safe
def news_list(request, internal=False):
    if internal:
        challenge = internal_mfa_redirect(request)
        if challenge is not None:
            return challenge
    if internal and not news.has_reader_access(request):
        raise Http404
    number = news.page_number(request)
    search = request.GET.get("q", "")[:120].strip()
    size = 10
    entries, total = news.visible(request, internal=internal, limit=size, offset=(number - 1) * size,
                                  search=search, summary=True, teasers=True, include_total=True)
    paging = news.pagination(number, total, size, search)
    if number > paging["page_count"]:
        return redirect(request.path + paging["last_page_url"])
    return render(request, "website/news_internal.html" if internal else "website/news_list.html", {
        "entries": entries, "show_internal_news": internal, "search": search,
        "can_create_internal": internal and cms.authorized(request, "news")
        and cms.has_permission(request, "news", cms.READ_CODES["internal"]),
        **paging,
    })


@never_cache
@require_safe
def news_detail(request, key, internal=False):
    if internal:
        challenge = internal_mfa_redirect(request)
        if challenge is not None:
            return challenge
    entries = news.visible(request, internal=internal, key=key, limit=1, teasers=True)
    if not entries:
        raise Http404
    return render(request, "website/news_internal_detail.html" if internal else "website/page.html", {
        "page": entries[0]["page"], "entry": entries[0], "published_at": entries[0]["published_at"],
        "show_internal_news": internal, "content_key": key, "internal_content": internal, "news_article": True,
    })


@never_cache
@require_safe
def internal_downloads(request):
    challenge = internal_mfa_redirect(request)
    if challenge is not None:
        return challenge
    if not cms.can_read_downloads(request):
        raise Http404
    return render(request, "website/internal_downloads.html", {
        "page": cms.internal_downloads_payload(request),
        "content_key": cms.INTERNAL_DOWNLOADS, "internal_content": True,
    })
