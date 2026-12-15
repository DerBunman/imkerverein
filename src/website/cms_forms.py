from django import forms
from django.core.exceptions import ValidationError
from django.templatetags.static import static
from django.urls import reverse

from . import cms, media, richtext
from .theme import (
    ASSETS,
    COLOR_FIELDS,
    FONTS,
    LABELS,
    MENU_LABELS,
    PRESETS,
    RADII,
    SECTIONS,
    resolve_theme,
)

COLOR_LABELS = {
    "paper": "Seitenhintergrund", "surface": "Karten und Formulare",
    "ink": "Text", "muted": "Sekundärer Text", "primary": "Primärfarbe",
    "on_primary": "Text auf Primärfarbe", "accent": "Akzentfarbe",
    "on_accent": "Text auf Akzentfarbe", "border": "Rahmen", "focus": "Tastaturfokus",
}
SECTION_LABELS = {"hero": "Einstieg", **MENU_LABELS}


class ImageSelect(forms.Select):
    """Native choice fallback, enhanced by the shared thumbnail picker."""

    def __init__(self, *, images=None, previews=None, attrs=None):
        super().__init__(attrs={"data-image-picker": "true", **(attrs or {})})
        self.previews = dict(previews or {})
        for asset in images or ():
            self.previews[str(asset.pk)] = reverse("website:media_editor", kwargs={
                "key": asset.document_id, "asset_id": asset.pk,
            })

    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(name, value, label, selected, index, subindex, attrs)
        if url := self.previews.get(str(value)):
            option["attrs"]["data-image-url"] = url
        return option


class RevisionForm(forms.Form):
    expected = forms.IntegerField(min_value=0, widget=forms.HiddenInput)


class ThemeForm(RevisionForm):
    preset = forms.ChoiceField(label="Designvorlage", choices=list(LABELS.items()))
    reset = forms.BooleanField(
        label="Individuelle öffentliche Designwerte auf die ausgewählte Vorlage zurücksetzen",
        required=False,
        help_text="Vereinsname, Untertitel, eigene Bilder und Seiteninhalte bleiben erhalten.",
    )

    def __init__(self, *args, payload, expected, **kwargs):
        super().__init__(*args, **kwargs)
        theme = resolve_theme(payload["preset"], payload["overrides"])
        self.initial.update({
            "expected": expected, "preset": theme.preset,
        })
        overrides = payload["overrides"]
        self.legacy_portal_nav = overrides.get("portal_nav")
        selected_preset = self.data.get("preset") if self.is_bound else theme.preset
        fallback = PRESETS.get(selected_preset, PRESETS[theme.preset])
        for name in COLOR_FIELDS:
            self.fields[name] = forms.CharField(
                label=COLOR_LABELS[name], required=False, max_length=7,
                help_text="Leer = Farbe der gewählten Vorlage.",
                widget=forms.TextInput(attrs={
                    "placeholder": getattr(fallback, name),
                    "spellcheck": "false",
                    "autocomplete": "off",
                    "data-theme-color": "",
                    **{f"data-preset-{key}": getattr(preset, name) for key, preset in PRESETS.items()},
                }),
            )
            self.initial[name] = overrides.get(name, "")
        for name, label, options in (
            ("heading_font", "Überschriftenschrift", FONTS),
            ("body_font", "Textschrift", FONTS),
            ("radius", "Rundung", RADII),
            ("portal_nav", "Portalnavigation", {"sidebar": "Seitenleiste", "top": "Oben"}),
            ("logo", "Logo-Platzhalter", ASSETS["logo"]),
            ("favicon", "Favicon-Platzhalter", ASSETS["favicon"]),
            ("hero_asset", "Titelbild-Platzhalter", ASSETS["hero_asset"]),
        ):
            labels = {
                "system": "Systemschrift", "serif": "Georgia",
                "compact": "Kompakt", "soft": "Weich", "round": "Rund",
                "sidebar": "Seitenleiste", "top": "Oben",
                "monogram": "Monogramm", "none": "Ausblenden", "illustration": "Illustration",
            }
            self.fields[name] = forms.ChoiceField(
                label=label, required=False,
                choices=[("", "Wie Vorlage")] + [(value, labels[value]) for value in options],
            )
            if name in ASSETS:
                preview = (static("website/landscape.svg") if name == "hero_asset"
                           else reverse("website:favicon"))
                option = "illustration" if name == "hero_asset" else "monogram"
                self.fields[name].widget = ImageSelect(previews={option: preview})
                self.fields[name].widget.choices = self.fields[name].choices
            self.initial[name] = overrides.get(name, "")
        self.fields["portal_nav"].disabled = True
        for prefix, values, labels in (
            ("section", theme.sections, SECTION_LABELS),
            ("menu", theme.menu, MENU_LABELS),
        ):
            for index in range(len(labels)):
                name = f"{prefix}_{index}"
                self.fields[name] = forms.ChoiceField(
                    label=f"{'Startseitenbereich' if prefix == 'section' else 'Menüpunkt'} {index + 1}",
                    required=False,
                    choices=[("", "Nicht anzeigen")] + list(labels.items()),
                )
                self.initial[name] = values[index] if index < len(values) else ""

    @property
    def typography_fields(self):
        return [self[name] for name in ("heading_font", "body_font", "radius", *ASSETS)]

    @property
    def section_fields(self):
        return [self[f"section_{index}"] for index in range(len(SECTIONS))]

    @property
    def menu_fields(self):
        return [self[f"menu_{index}"] for index in range(len(MENU_LABELS))]

    @property
    def color_fields(self):
        return [self[name] for name in COLOR_FIELDS]

    def clean(self):
        data = super().clean()
        if self.errors:
            return data
        # Historical portal overrides are inert, not deleted or changed by public design edits.
        overrides = {"portal_nav": self.legacy_portal_nav} if self.legacy_portal_nav is not None else {}
        if not data["reset"]:
            for name in (*COLOR_FIELDS, "heading_font", "body_font", "radius", *ASSETS):
                if data[name]:
                    overrides[name] = data[name]
            for prefix, name, size in (("section", "sections", len(SECTIONS)), ("menu", "menu", len(MENU_LABELS))):
                sequence = [data[f"{prefix}_{index}"] for index in range(size) if data[f"{prefix}_{index}"]]
                if tuple(sequence) != getattr(PRESETS[data["preset"]], name):
                    overrides[name] = sequence
        data["payload"] = cms.validate_theme_design({"preset": data["preset"], "overrides": overrides})
        return data


class IdentityForm(RevisionForm):
    publication_version = forms.IntegerField(min_value=0, widget=forms.HiddenInput)
    name = forms.CharField(label="Vereinsname", max_length=100)
    tagline = forms.CharField(label="Untertitel", max_length=140, required=False)

    def __init__(self, *args, payload, expected, publication_version, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial.update({
            "expected": expected, "publication_version": publication_version,
            "name": payload["name"], "tagline": payload["tagline"],
        })
        self.assets = list(media.theme_library())
        choices = [("", "Standard / kein eigenes Bild")] + [
            (str(asset.pk), asset.alt or asset.caption or f"Bild {str(asset.pk)[:8]}")
            for asset in self.assets
        ]
        for name, label in media.THEME_SLOTS:
            self.fields[f"media_{name}"] = forms.ChoiceField(
                label=f"Eigenes {label}", choices=choices, required=False,
                widget=ImageSelect(images=self.assets),
            )
            self.initial[f"media_{name}"] = payload.get("media", {}).get(name, "")

    def clean(self):
        data = super().clean()
        if not self.errors:
            data["identity"] = {
                "name": data["name"], "tagline": data["tagline"],
                "media": {name: data[f"media_{name}"] for name, _ in media.THEME_SLOTS if data[f"media_{name}"]},
            }
        return data


class BoundedJSONField(forms.JSONField):
    def to_python(self, value):
        if isinstance(value, str) and len(value) > 256000:
            raise ValidationError("Formatierter Inhalt ist zu groß.")
        try:
            return super().to_python(value)
        except RecursionError as error:
            raise ValidationError("Formatierter Inhalt ist zu tief verschachtelt.") from error


class CreatePageForm(forms.Form):
    title = forms.CharField(label="Seitentitel", max_length=120)
    slug = forms.RegexField(label="Kurzadresse (optional)", regex=r"^[a-z0-9](?:[a-z0-9-]{0,25}[a-z0-9])?$",
                            max_length=27, required=False,
                            help_text="Bleibt dauerhaft gleich; leer = aus dem Titel erzeugen.")


class PageForm(RevisionForm):
    title = forms.CharField(label="Seitentitel", max_length=120)
    description = forms.CharField(label="SEO-Kurzbeschreibung", max_length=160, required=False)
    body = forms.CharField(
        label="Seiteninhalt", required=False, max_length=20000,
        widget=forms.Textarea(attrs={"rows": 12}),
        help_text="Einfacher Text, falls der formatierte Editor nicht geladen wird.",
    )

    rich = BoundedJSONField(required=False, widget=forms.HiddenInput)
    attachments = forms.MultipleChoiceField(label="PDF-Anhänge", required=False, widget=forms.CheckboxSelectMultiple)
    cover_image = forms.ChoiceField(label="Titelbild", required=False,
        help_text="Separat vom Inhalt. Änderungen werden mit dem Entwurf gespeichert.")

    def __init__(self, *args, payload, expected, key=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial.update({**payload, "expected": expected})
        if cms.is_custom_page(key):
            self.fields["show_in_menu"] = forms.BooleanField(
                label="Zusätzlich in der öffentlichen Hauptnavigation anzeigen", required=False,
                help_text="Wird erst bei Veröffentlichung wirksam. Veröffentlichte Seiten erscheinen auch unter Unser Verein.",
            )
        self.cover_selection = payload.get("cover_image", "auto")
        self.initial["cover_image"] = self.cover_selection if self.cover_selection is not None else "none"
        assets = list(media.content_image_library(key))
        self.fields["cover_image"].widget = ImageSelect(images=assets)
        self.fields["cover_image"].choices = [
            ("auto", "Automatisch (erstes Inhaltsbild als Vorschau)" if key and cms.is_news(key) else "Kein eigenes Titelbild"),
            ("none", "Kein Titelbild / Vorschaubild"),
            *[(str(asset.pk), asset.alt or asset.caption or f"Bild {str(asset.pk)[:8]}")
              for asset in assets],
        ]
        if key and cms.is_news(key):
            self.fields["cover_image"].help_text = (
                "Kleines Bild im Nachrichtenkopf neben Datum und Überschrift. "
                "Änderungen werden mit dem Entwurf gespeichert."
            )
        self.attachment_selection = payload.get("attachments", [])
        self.initial["attachments"] = self.attachment_selection
        self.fields["attachments"].choices = [
            (str(asset.pk), f"{asset.alt or 'PDF-Dokument'} ({asset.size / 1024:.0f} KiB)")
            for asset in media.attachment_library(key)
        ]
        self.has_rich = "rich" in payload
        if self.has_rich:
            self.fields["body"].widget.attrs["readonly"] = True

    def clean_rich(self):
        value = self.cleaned_data["rich"]
        if value is not None:
            return richtext.validate_document(value)
        if self.has_rich:
            raise ValidationError("Formatierter Inhalt darf nicht unbeabsichtigt verloren gehen.")
        return None

    def clean(self):
        data = super().clean()
        if not self.errors:
            payload = {name: data[name] for name in ("title", "body", "description")}
            selection = data["cover_image"]
            if "cover_image" not in self.data:
                selection = self.cover_selection if self.cover_selection is not None else "none"
            if selection == "none":
                payload["cover_image"] = None
            elif selection and selection != "auto":
                payload["cover_image"] = media.valid_id(selection)
            attachments = data["attachments"]
            if "attachments_present" not in self.data and "attachments" not in self.data:
                attachments = self.attachment_selection
            if attachments:
                payload["attachments"] = media.attachment_ids(attachments)
            if data["rich"] is not None:
                payload["rich"] = data["rich"]
            if "show_in_menu" in self.fields:
                payload["show_in_menu"] = data["show_in_menu"]
            data["payload"] = payload
        return data


class NewsForm(PageForm):
    audience = forms.ChoiceField(label="Sichtbarkeit", choices=list(cms.AUDIENCES.items()))
    rebind_media = forms.BooleanField(
        label="Bilder und Anhänge ausdrücklich für die neue Sichtbarkeit kopieren",
        required=False,
        help_text="Nur bei beabsichtigtem Zielgruppenwechsel aktivieren. Historische Medien bleiben unverändert.",
    )

    def clean(self):
        data = super().clean()
        if not self.errors:
            data["payload"]["audience"] = data["audience"]
        return data


class PublishForm(RevisionForm):
    publication_version = forms.IntegerField(min_value=0, widget=forms.HiddenInput)
    publish_at = forms.DateTimeField(
        label="Veröffentlichen am (optional, Ortszeit)", required=False,
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
    )
    confirm = forms.BooleanField(label="Diese gespeicherte Version ausdrücklich veröffentlichen")


class RestoreForm(RevisionForm):
    revision = forms.IntegerField(min_value=1)
