from django import forms

from .public_profiles import LABELS, TEXT_FIELDS


class PublicProfileForm(forms.Form):
    expected = forms.IntegerField(min_value=0, widget=forms.HiddenInput)
    enabled = forms.BooleanField(label="Öffentliches Profil aktivieren", required=False)
    share_name = forms.BooleanField(label="Name freigeben", required=False)
    share_locality = forms.BooleanField(label="Ort freigeben (keine Anschrift)", required=False)
    share_colonies = forms.BooleanField(label="Letzte gemeldete Völkerzahl mit Meldejahr freigeben", required=False)
    share_email = forms.BooleanField(label="Öffentliche E-Mail freigeben", required=False)
    email = forms.EmailField(label="E-Mail für die öffentliche Kontaktaufnahme", required=False)
    share_phone = forms.BooleanField(label="Öffentliche Telefonnummer freigeben", required=False)
    phone = forms.CharField(label="Telefonnummer für die öffentliche Kontaktaufnahme", max_length=80, required=False)
    share_function = forms.BooleanField(label="Funktion freigeben", required=False)
    function = forms.CharField(label="Eigene Funktionsbeschreibung (keine amtliche Bestätigung)", max_length=120, required=False)
    share_honey = forms.BooleanField(label="Honigangebot freigeben", required=False)
    honey = forms.CharField(label="Honigangebot", max_length=300, required=False, widget=forms.Textarea(attrs={"rows": 2}))
    share_description = forms.BooleanField(label="Beschreibung freigeben", required=False)
    description = forms.CharField(label="Beschreibung", max_length=1000, required=False, widget=forms.Textarea(attrs={"rows": 4}))
    share_website = forms.BooleanField(label="Website freigeben", required=False)
    website = forms.URLField(label="Website (HTTP/HTTPS)", max_length=250, required=False, assume_scheme="https")
    share_image = forms.BooleanField(label="Profilbild freigeben", required=False)
    upload = forms.FileField(label="Eigenes Profilbild (JPEG/PNG/WebP)", required=False,
                             help_text="Große Bilder werden vor dem Upload automatisch verkleinert (bis 20 MiB und 40 Megapixel).",
                             widget=forms.FileInput(attrs={"accept": "image/jpeg,image/png,image/webp"}))
    remove_image = forms.BooleanField(label="Gespeichertes Bild entfernen", required=False)
    confirm = forms.BooleanField(label="Ich stimme der Veröffentlichung der ausgewählten Angaben im Internet ausdrücklich zu.",
                                 required=False)

    def clean(self):
        data = super().clean()
        for field in TEXT_FIELDS:
            if data.get("share_" + field) and not data.get(field):
                self.add_error(field, f"{LABELS[field]} angeben oder die Feldfreigabe abwählen.")
        if data.get("website") and not data["website"].startswith(("http://", "https://")):
            self.add_error("website", "Nur HTTP- oder HTTPS-Adressen sind zulässig.")
        return data


def initial_values(item):
    fields = item.fields if item else {}
    return {"expected": item.generation if item else 0, "enabled": item.enabled if item else False,
            **{"share_" + key: key in fields for key in LABELS},
            **{key: fields.get(key, "") for key in TEXT_FIELDS}}
