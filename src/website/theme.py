"""Typed, validated theme contract; no arbitrary CSS, HTML, paths or URLs."""
import re
from dataclasses import dataclass, fields, replace
from types import MappingProxyType

from django.core.exceptions import ValidationError

HEX = re.compile(r"#[0-9a-fA-F]{6}")
FONTS = MappingProxyType({"system": "system-ui,sans-serif", "serif": "Georgia,serif"})
RADII = MappingProxyType({"compact": "5px", "soft": "14px", "round": "20px"})
NAVIGATION = ("sidebar", "top")
SECTIONS = ("hero", "news", "events", "about", "contact")
MENU_LABELS = MappingProxyType({
    "about": "Unser Verein", "news": "Aktuelles", "events": "Termine", "contact": "Kontakt",
})
ASSETS = MappingProxyType({
    "logo": ("monogram", "none"), "favicon": ("monogram", "none"),
    "hero_asset": ("illustration", "none"),
})


@dataclass(frozen=True)
class Theme:
    preset: str
    paper: str
    surface: str
    ink: str
    muted: str
    primary: str
    on_primary: str
    accent: str
    on_accent: str
    border: str
    focus: str
    heading_font: str
    body_font: str
    radius: str
    portal_nav: str
    logo: str = "monogram"
    favicon: str = "monogram"
    hero_asset: str = "illustration"
    menu: tuple[str, ...] = ("about", "news", "events", "contact")
    sections: tuple[str, ...] = SECTIONS

    @property
    def heading_css(self):
        return FONTS[self.heading_font]

    @property
    def body_css(self):
        return FONTS[self.body_font]

    @property
    def radius_css(self):
        return RADII[self.radius]


PRESETS = MappingProxyType({
    "a": Theme(
        "a", "#f8f4e8", "#fffdf6", "#24382c", "#4b5c4d", "#294638",
        "#ffffff", "#e5ac36", "#24382c", "#788477", "#1656a1",
        "serif", "system", "soft", "sidebar",
    ),
    "b": Theme(
        "b", "#fff8df", "#fffdfa", "#2e271b", "#5e5140", "#32291d",
        "#ffffff", "#f4bd38", "#2e271b", "#88794f", "#1656a1",
        "system", "system", "compact", "sidebar",
    ),
    "c": Theme(
        "c", "#f1f5f2", "#ffffff", "#1d342a", "#4a6054", "#174b39",
        "#ffffff", "#c6dccf", "#1d342a", "#73867a", "#1656a1",
        "system", "system", "round", "top",
    ),
})
LABELS = MappingProxyType({"a": "Natur & Heimat", "b": "Honig & Charakter", "c": "Klar & digital"})
COLOR_FIELDS = (
    "paper", "surface", "ink", "muted", "primary", "on_primary",
    "accent", "on_accent", "border", "focus",
)
CONTRAST_PAIRS = (
    ("ink", "paper", 4.5), ("ink", "surface", 4.5),
    ("muted", "paper", 4.5), ("muted", "surface", 4.5),
    ("primary", "paper", 4.5), ("primary", "surface", 4.5),
    ("on_primary", "primary", 4.5), ("on_accent", "accent", 4.5),
    ("primary", "accent", 3.0),
    ("border", "paper", 3.0), ("border", "surface", 3.0),
    ("focus", "paper", 3.0), ("focus", "surface", 3.0), ("focus", "accent", 3.0),
)


def luminance(color):
    if not isinstance(color, str) or not HEX.fullmatch(color):
        raise ValidationError("Ungültiger Farbwert.")
    channels = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in channels]
    return sum(v * w for v, w in zip(linear, (0.2126, 0.7152, 0.0722), strict=True))


def contrast(first, second):
    light, dark = sorted((luminance(first), luminance(second)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def valid_sequence(value, allowed, *, required=()):
    if not isinstance(value, (tuple, list)) or not all(isinstance(item, str) for item in value):
        raise ValidationError("Ungültige Reihenfolge.")
    if len(value) != len(set(value)) or not set(value) <= set(allowed) or not set(required) <= set(value):
        raise ValidationError("Unzulässige oder doppelte Einträge.")
    return tuple(value)


def _validated_overrides(overrides):
    values = overrides.copy()
    for name in COLOR_FIELDS:
        if name in values:
            if not isinstance(values[name], str) or not HEX.fullmatch(values[name]):
                raise ValidationError(f"Ungültige Farbe: {name}.")
            values[name] = values[name].lower()
    for name, allowed in (
        ("heading_font", FONTS), ("body_font", FONTS), ("radius", RADII),
        ("portal_nav", NAVIGATION), *ASSETS.items(),
    ):
        if name in values and (not isinstance(values[name], str) or values[name] not in allowed):
            raise ValidationError(f"Ungültige Auswahl: {name}.")
    if "sections" in values:
        values["sections"] = valid_sequence(values["sections"], SECTIONS, required=("hero",))
    if "menu" in values:
        values["menu"] = valid_sequence(values["menu"], MENU_LABELS)
    return values


def resolve_theme(preset=None, overrides=None):
    """Missing configuration means A. Invalid explicit values are rejected.

    #31 will validate persisted drafts using this function before publication.
    Only fixed built-in asset keys exist today; approved media references need
    a separate typed adapter, never a free URL or template path.
    """
    if preset is None:
        preset = "a"
    if not isinstance(preset, str) or preset not in PRESETS:
        raise ValidationError("Unbekanntes Design.")
    if overrides is None:
        overrides = {}
    if not isinstance(overrides, dict) or not set(overrides) <= {f.name for f in fields(Theme)} - {"preset"}:
        raise ValidationError("Unbekannte Gestaltungseinstellung.")
    values = _validated_overrides(overrides)
    theme = replace(PRESETS[preset], **values)
    if not set(theme.menu) <= set(theme.sections):
        raise ValidationError("Menüpunkte benötigen einen vorhandenen Seitenbereich.")
    for first, second, minimum in CONTRAST_PAIRS:
        if contrast(getattr(theme, first), getattr(theme, second)) < minimum:
            raise ValidationError(f"Kontrast zu gering: {first} / {second}.")
    return theme
