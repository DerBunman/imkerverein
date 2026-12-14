"""Theme validation is independent of the database and request authorization."""
import pytest
from django.core.exceptions import ValidationError

from website.theme import LABELS, PRESETS, contrast, resolve_theme


@pytest.mark.parametrize("preset", ["a", "b", "c"])
def test_all_presets_meet_contrast_contract(preset):
    theme = resolve_theme(preset)
    assert theme.preset == preset
    assert preset in LABELS
    for background in (theme.paper, theme.surface):
        assert contrast(theme.ink, background) >= 4.5
        assert contrast(theme.muted, background) >= 4.5
        assert contrast(theme.primary, background) >= 4.5
        assert contrast(theme.border, background) >= 3
        assert contrast(theme.focus, background) >= 3
    assert contrast(theme.on_primary, theme.primary) >= 4.5
    assert contrast(theme.on_accent, theme.accent) >= 4.5
    assert contrast(theme.primary, theme.accent) >= 3
    assert contrast(theme.focus, theme.accent) >= 3


def test_default_and_navigation_presets():
    assert resolve_theme() == PRESETS["a"]
    assert resolve_theme("a").portal_nav == "sidebar"
    assert resolve_theme("b").portal_nav == "sidebar"
    assert resolve_theme("c").portal_nav == "top"


def test_valid_overrides_are_typed_and_do_not_mutate_presets():
    theme = resolve_theme("a", {
        "primary": "#294638",
        "heading_font": "system",
        "radius": "compact",
        "portal_nav": "top",
        "hero_asset": "none",
        "logo": "none",
        "favicon": "none",
        "sections": ["hero", "contact", "about"],
        "menu": ["contact", "about"],
    })
    assert theme.sections == ("hero", "contact", "about")
    assert theme.menu == ("contact", "about")
    assert theme.heading_css == "system-ui,sans-serif"
    assert theme.radius_css == "5px"
    assert PRESETS["a"].heading_font == "serif"
    assert PRESETS["a"].portal_nav == "sidebar"


@pytest.mark.parametrize("preset", ["missing", "", [], 42])
def test_invalid_preset_rejected(preset):
    with pytest.raises(ValidationError):
        resolve_theme(preset)


@pytest.mark.parametrize("overrides", [
    {"primary": "#fff"},
    {"primary": "#294638; background:red"},
    {"primary": "</style><script>alert(1)</script>"},
    {"primary": 42},
    {"ink": "#ffffff"},
    {"on_primary": "#294638"},
    {"border": "#f8f4e8"},
    {"focus": "#f8f4e8"},
    {"heading_font": "url(https://example.invalid/font)"},
    {"body_font": []},
    {"radius": "999px"},
    {"portal_nav": "javascript"},
    {"logo": "https://example.invalid/logo.svg"},
    {"favicon": "../private/file.svg"},
    {"hero_asset": "https://example.invalid/hero.jpg"},
    {"menu": ["about", "about"]},
    {"menu": ["javascript:alert(1)"]},
    {"menu": [1]},
    {"sections": ["news"]},
    {"sections": ["hero", "contact"], "menu": ["about"]},
    {"sections": ["hero", "hero"]},
    {"sections": "hero"},
    {"custom_css": "body { display:none }"},
    {"preset": "b"},
    [],
])
def test_unsafe_or_inaccessible_overrides_rejected(overrides):
    with pytest.raises(ValidationError):
        resolve_theme("a", overrides)


def test_reference_contrast_values():
    assert contrast("#000000", "#ffffff") == pytest.approx(21)
    assert contrast("#123456", "#123456") == pytest.approx(1)
