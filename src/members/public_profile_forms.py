from django import forms

from .public_profiles import TEXT_FIELDS


class PublicProfileForm(forms.Form):
    expected = forms.IntegerField(min_value=0, widget=forms.HiddenInput)
    enabled = forms.BooleanField(label="Öffentliches Profil aktivieren", required=False)
    name = forms.CharField(label="Öffentlicher Name", max_length=180, required=False)
    locality = forms.CharField(label="Öffentlicher Ort (keine Anschrift)", max_length=120, required=False)
    colonies = forms.ChoiceField(label="Letzte gemeldete Völkerzahl", required=False, choices=())
    email = forms.EmailField(label="E-Mail für die öffentliche Kontaktaufnahme", required=False)
    phone = forms.CharField(label="Telefonnummer für die öffentliche Kontaktaufnahme", max_length=80, required=False)
    function = forms.CharField(label="Eigene Funktionsbeschreibung (keine amtliche Bestätigung)", max_length=120, required=False)
    honey = forms.CharField(label="Honigangebot", max_length=300, required=False, widget=forms.Textarea(attrs={"rows": 2}))
    description = forms.CharField(label="Beschreibung", max_length=1000, required=False, widget=forms.Textarea(attrs={"rows": 4}))
    website = forms.URLField(label="Website (HTTP/HTTPS)", max_length=250, required=False, assume_scheme="https")
    upload = forms.FileField(label="Eigenes Profilbild (JPEG/PNG/WebP)", required=False,
                             help_text="Große Bilder werden vor dem Upload automatisch verkleinert (bis 20 MiB und 40 Megapixel).",
                             widget=forms.FileInput(attrs={"accept": "image/jpeg,image/png,image/webp"}))
    remove_image = forms.BooleanField(label="Gespeichertes Bild entfernen", required=False)
    confirm = forms.BooleanField(label="Ich stimme der Veröffentlichung aller ausgefüllten Profilangaben und des Profilbildes im Internet ausdrücklich zu.",
                                 required=False)

    def __init__(self, *args, colony_value="", **kwargs):
        super().__init__(*args, **kwargs)
        choices = [("", "Nicht anzeigen")]
        if colony_value:
            choices.append((colony_value, colony_value))
        self.fields["colonies"].choices = choices

    def clean(self):
        data = super().clean()
        if data.get("website") and not data["website"].startswith(("http://", "https://")):
            self.add_error("website", "Nur HTTP- oder HTTPS-Adressen sind zulässig.")
        return data


def initial_values(item):
    fields = item.fields if item else {}
    return {"expected": item.generation if item else 0, "enabled": item.enabled if item else False,
            "colonies": fields.get("colonies", ""),
            **{key: fields.get(key, "") for key in TEXT_FIELDS}}
