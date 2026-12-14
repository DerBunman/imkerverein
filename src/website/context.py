"""One presentation context for both public and protected pages."""
import os

from django.conf import settings
from django.core.exceptions import ValidationError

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
        "show_cms": preview and request.user.is_authenticated and request.path.startswith("/konto/") and any(
            cms.authorized(request, key, publish=publish)
            for key in (*cms.KEYS, "news") for publish in (False, True)
        ),
        "show_internal_news": preview and request.user.is_authenticated and request.path.startswith("/konto/") and any(
            cms.has_permission(request, "news", code) for code in (news.read_code("internal"), news.read_code("board"))
        ),
    }
