"""One presentation context for both public and protected pages."""
import os

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError

from accounts import role_admin

from . import cms, media, news
from .theme import LABELS, MENU_LABELS, PRESETS, resolve_theme

PREVIEW_KEY = "local_design_preset"


def local_preview_enabled():
    db = settings.DATABASES["default"]
    return (
        settings.SETTINGS_MODULE == "config.settings_dev"
        and settings.DEBUG
        and os.environ.get("IMKERVEREIN_LOCAL_DEVELOPMENT") == "1"
        and db["HOST"] == "db"
        and db["NAME"] == "imkerverein_dev"
        and db["USER"] == "imkerverein_dev"
    )


def theme_context(payload, preset_override=None, *, preview_id=None):
    try:
        payload = cms.validate("theme", payload)
        theme = resolve_theme(
            preset_override or payload["preset"],
            {} if preset_override else payload["overrides"],
        )
    except ValidationError:
        payload = cms.DEFAULT_THEME
        theme = resolve_theme()
    return {
        "site_theme": theme,
        "site_name": payload["name"],
        "site_tagline": payload["tagline"],
        "theme_media": {} if preset_override else media.theme_assets(payload, preview_id=preview_id),
        "site_menu": [(key, MENU_LABELS[key]) for key in theme.menu],
    }


def portal_navigation(request):
    match = request.resolver_match
    is_portal = match and (
        match.namespace == "accounts"
        or (match.namespace == "website" and (
            match.url_name == "cms" or match.url_name.startswith("cms_")
            or match.url_name in {"news_admin", "news_create", "news_archive", "news_discard"}
            or match.url_name.startswith("news_internal")
        ))
    )
    if not is_portal or not request.user.is_authenticated:
        return {"show_role_admin": False, "show_cms": False, "show_internal_news": False}
    try:
        role_admin.current_authority(request)
        show_role_admin = True
    except PermissionDenied:
        show_role_admin = False
    show_pages = any(
        cms.authorized(request, key, publish=publish)
        for key in cms.PAGES for publish in (False, True)
    )
    show_theme = any(cms.authorized(request, "theme", publish=publish) for publish in (False, True))
    show_news_admin = (
        any(cms.authorized(request, "news", publish=publish) for publish in (False, True))
        or cms.editor_documents(request).exists()
    )
    name = match.url_name
    key = match.kwargs.get("key")
    active = ""
    if match.namespace == "accounts":
        if name.startswith("role_"):
            active = "roles"
        elif name == "home":
            active = "dashboard"
        elif name == "profile":
            active = "profile"
        elif name == "security" or name.startswith("mfa_"):
            active = "security"
    elif name.startswith("news_internal"):
        active = "internal"
    elif name == "cms":
        active = "pages"
    elif key == "theme":
        active = "theme"
    elif name.startswith("news_") or cms.is_news(key):
        active = "news"
    elif key in cms.PAGES:
        active = "pages"
    return {
        "show_role_admin": show_role_admin,
        "show_pages": show_pages,
        "show_theme": show_theme,
        "show_news_admin": show_news_admin,
        "show_cms": show_pages or show_theme or show_news_admin,
        "show_internal_news": news.has_reader_access(request),
        "portal_active": active,
    }


def design(request):
    preview = local_preview_enabled()
    payload = cms.published_payload("theme") or cms.DEFAULT_THEME
    preset = request.session.get(PREVIEW_KEY) if preview else None
    if not isinstance(preset, str) or preset not in PRESETS:
        preset = None
    return {
        **theme_context(payload, preset),
        "theme_options": tuple(LABELS.items()),
        "local_theme_preview": preview,
        "temporary_preset": preset,
        **portal_navigation(request),
    }
