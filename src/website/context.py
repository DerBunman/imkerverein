"""One presentation context for both public and protected pages."""
import os

from django.conf import settings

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


def design(request):
    preview = local_preview_enabled()
    preset = request.session.get(PREVIEW_KEY, "a") if preview else "a"
    if not isinstance(preset, str) or preset not in PRESETS:
        preset = "a"
    theme = resolve_theme(preset)
    return {
        "site_theme": theme,
        "site_menu": [(key, MENU_LABELS[key]) for key in theme.menu],
        "theme_options": tuple(LABELS.items()),
        "local_theme_preview": preview,
    }
