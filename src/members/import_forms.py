from django import forms

from .import_csv import COLUMNS, MAX_BYTES


class MemberImportForm(forms.Form):
    csv_file = forms.FileField(label="CSV-Datei", widget=forms.ClearableFileInput(attrs={"accept": ".csv,text/csv"}))
    delimiter = forms.ChoiceField(label="Trennzeichen", choices=[
        ("auto", "Automatisch"), (";", "Semikolon"), (",", "Komma"),
    ], initial="auto")
    source = forms.RegexField(
        label="Herkunft der Liste", regex=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,99}$",
        max_length=100, initial="Altbestand",
        help_text="Gleiche Herkunft bei Wiederholungen verwenden, z. B. Altbestand-2025. Keine persönlichen Daten.",
    )
    token = forms.CharField(required=False, max_length=2048, widget=forms.HiddenInput)
    confirm = forms.BooleanField(label="Neue Mitglieder und ausdrücklich ausgewählte Änderungen übernehmen", required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for key, label, _ in COLUMNS:
            self.fields["map_" + key] = forms.CharField(label=label, required=False, max_length=120,
                widget=forms.TextInput(attrs={"placeholder": "Automatisch", "autocomplete": "off"}))

    def clean_csv_file(self):
        upload = self.cleaned_data["csv_file"]
        if upload.size > MAX_BYTES:
            raise forms.ValidationError("Die CSV darf maximal 256 KiB groß sein.")
        return upload

    @property
    def mapping_fields(self):
        return [self["map_" + key] for key, _, _ in COLUMNS]

    def overrides(self):
        return {key: self.cleaned_data["map_" + key] for key, _, _ in COLUMNS}
