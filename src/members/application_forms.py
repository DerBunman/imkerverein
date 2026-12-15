from django import forms

from notifications import mail


class ApplicationForm(forms.Form):
    given_names = forms.CharField(label="Vorname", max_length=150)
    family_name = forms.CharField(label="Nachname", max_length=150)
    email = forms.EmailField(label="E-Mail-Adresse", max_length=254)
    street = forms.CharField(label="Straße und Hausnummer (optional)", max_length=200, required=False)
    postal_code = forms.CharField(label="PLZ (optional)", max_length=20, required=False)
    locality = forms.CharField(label="Ort (optional)", max_length=160, required=False)
    phone = forms.CharField(label="Telefon (optional)", max_length=80, required=False)
    privacy = forms.BooleanField(label="Ich habe die Hinweise zur Datenverarbeitung zur Kenntnis genommen.")
    website = forms.CharField(required=False, max_length=200,
                               widget=forms.TextInput(attrs={"tabindex": "-1", "autocomplete": "off"}))

    def clean_email(self):
        value = self.cleaned_data["email"].lower()
        if not mail.synthetic_address(value):
            raise forms.ValidationError("Im lokalen Test sind nur @example.invalid-Adressen zulässig.")
        return value
