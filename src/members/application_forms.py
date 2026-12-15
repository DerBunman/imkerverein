from django import forms
from django.utils import timezone

from notifications import mail

from .models import BEEKEEPING_KINDS, PERSON_KINDS


class ApplicationForm(forms.Form):
    person_kind = forms.ChoiceField(label="Wer beantragt die Mitgliedschaft?",
                                    choices=[("", "Bitte auswählen"), *PERSON_KINDS[1:]])
    organization_name = forms.CharField(label="Name der juristischen Person", max_length=200, required=False)
    salutation = forms.CharField(label="Anrede (optional)", max_length=80, required=False)
    given_names = forms.CharField(label="Vorname (bei juristischer Person: Vertretung)", max_length=150)
    family_name = forms.CharField(label="Nachname (bei juristischer Person: Vertretung)", max_length=150)
    birth_date = forms.DateField(label="Geburtsdatum (optional)", required=False,
                                 widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    street = forms.CharField(label="Straße und Hausnummer", max_length=200)
    postal_code = forms.CharField(label="PLZ", max_length=20)
    locality = forms.CharField(label="Ort / Ortsteil", max_length=160)
    email = forms.EmailField(label="E-Mail-Adresse", max_length=254)
    phone = forms.CharField(label="Telefon (optional)", max_length=80, required=False)
    mobile = forms.CharField(label="Mobiltelefon (optional)", max_length=80, required=False)
    beekeeping = forms.ChoiceField(label="Hältst du bereits Bienenvölker oder planst du deren Haltung?",
                                   choices=[("", "Bitte auswählen"), *BEEKEEPING_KINDS])
    colony_count = forms.IntegerField(label="Aktuelle Anzahl eigener Bienenvölker", min_value=1,
                                      max_value=1000000, required=False)
    applicant_message = forms.CharField(label="Mitteilung an den Vorstand (optional)", max_length=2000,
                                         required=False, widget=forms.Textarea(attrs={"rows": 4}))
    statute_acknowledged = forms.BooleanField(label="Ich erkenne die Satzung des Vereins an.")
    privacy = forms.BooleanField(label="Ich habe die Hinweise zur Datenverarbeitung zur Kenntnis genommen.")
    website = forms.CharField(required=False, max_length=200,
                               widget=forms.TextInput(attrs={"tabindex": "-1", "autocomplete": "off"}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["birth_date"].widget.attrs["max"] = timezone.localdate().isoformat()
        if self.is_bound:
            self.data = self.data.copy()
            kind = self.data.get(self.add_prefix("person_kind"))
            if kind in {"adult", "minor"}:
                self.data.pop(self.add_prefix("organization_name"), None)
            if kind == "legal":
                self.data.pop(self.add_prefix("birth_date"), None)
            if self.data.get(self.add_prefix("beekeeping")) != "keeping":
                self.data.pop(self.add_prefix("colony_count"), None)

    def clean_email(self):
        value = self.cleaned_data["email"].lower()
        if value and not mail.synthetic_address(value):
            raise forms.ValidationError("Im lokalen Test sind nur @example.invalid-Adressen zulässig.")
        return value

    def clean_birth_date(self):
        value = self.cleaned_data["birth_date"]
        if value and value > timezone.localdate():
            raise forms.ValidationError("Das Geburtsdatum darf nicht in der Zukunft liegen.")
        return value

    def clean(self):
        data = super().clean()
        if data.get("person_kind") == "legal" and not data.get("organization_name"):
            self.add_error("organization_name", "Name der juristischen Person angeben.")
        if data.get("beekeeping") == "keeping" and data.get("colony_count") is None:
            self.add_error("colony_count", "Bitte die aktuelle Völkerzahl angeben.")
        return data
