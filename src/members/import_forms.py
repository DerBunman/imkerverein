from django import forms
from django.utils import timezone

from .import_csv import COLUMNS, MAX_BYTES
from .import_service import STATUS_LABELS
from .models import MembershipType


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
    default_type = forms.ChoiceField(label="Standard-Mitgliedschaftstyp für neue Mitglieder")
    default_status = forms.ChoiceField(label="Standardstatus", choices=list(STATUS_LABELS.items()), initial="active")
    default_day = forms.DateField(label="Gültig ab (Standard)", initial=timezone.localdate,
                                  widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
                                  help_text="Beginn der bestätigten Typ-/Statuszuordnung, nicht das historische Eintrittsdatum.")
    token = forms.CharField(required=False, max_length=2048, widget=forms.HiddenInput)
    confirm = forms.BooleanField(label="Neue Mitglieder und ausdrücklich ausgewählte Änderungen übernehmen", required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        kinds = list(MembershipType.objects.filter(is_active=True).order_by("name", "key").values_list("key", "name"))
        self.fields["default_type"].choices = [("", "Bitte auswählen"), *kinds]
        if any(key == "ORDINARY" for key, _ in kinds):
            self.fields["default_type"].initial = "ORDINARY"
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
