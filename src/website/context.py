"""One presentation context for both public and protected pages."""
from django.core.exceptions import ValidationError

from config.environment import isolated_local_development
from members import applications, reporting_clock

from . import cms, contact, media, portal
from .theme import LABELS, MENU_LABELS, PRESETS, resolve_theme

PREVIEW_KEY = "local_design_preset"
SOURCE_CODE_URL = "https://github.com/DerBunman/imkerverein"
LICENSE_NAME = "AGPL-3.0-or-later"
LICENSE_URL = f"{SOURCE_CODE_URL}/blob/main/LICENSE"
COPYRIGHT_NOTICE = "© 2026 Imkerverein Brohltal und Lorenz Werner"


def local_preview_enabled():
    return isolated_local_development()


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
        "theme_media": media.theme_assets(payload, preview_id=preview_id),
        "site_menu": [(key, MENU_LABELS[key]) for key in theme.menu],
    }


def design(request):
    preview = local_preview_enabled()
    payload = cms.published_payload("theme", request=request) or cms.DEFAULT_THEME
    preset = request.session.get(PREVIEW_KEY) if preview else None
    if not isinstance(preset, str) or preset not in PRESETS:
        preset = None
    return {
        **theme_context(payload, preset),
        "theme_options": tuple(LABELS.items()),
        "local_theme_preview": preview,
        "contact_form_available": contact.available(),
        "member_application_available": applications.available(),
        "temporary_preset": preset,
        "annual_simulation_date": reporting_clock.simulated_date(),
        "copyright_notice": COPYRIGHT_NOTICE,
        "source_code_url": SOURCE_CODE_URL,
        "license_name": LICENSE_NAME,
        "license_url": LICENSE_URL,
        **portal.navigation_context(request),
    }
