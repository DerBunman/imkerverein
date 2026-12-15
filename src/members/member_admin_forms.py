from typing import ClassVar

from django import forms
from django.utils import timezone

from . import import_csv
from .models import Member, MembershipType


class ContactForm(forms.ModelForm):
    expected = forms.CharField(max_length=64, widget=forms.HiddenInput)

    class Meta:
        model = Member
        fields = import_csv.CONTACT_FIELDS
        labels: ClassVar[dict[str, str]] = {key: import_csv.LABELS[key] for key in import_csv.CONTACT_FIELDS}


class DecisionForm(forms.Form):
    outcome = forms.ChoiceField(label="Entscheidung", choices=[
        ("approved", "Aufnehmen"), ("rejected", "Ablehnen"),
    ], widget=forms.RadioSelect)
    membership_type = forms.ModelChoiceField(label="Mitgliedschaftstyp", required=False,
                                             queryset=MembershipType.objects.none())
    entry_date = forms.DateField(label="Eintrittsdatum", required=False, initial=timezone.localdate,
                                 widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    decision_date = forms.DateField(label="Beschlussdatum", initial=timezone.localdate,
                                    widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    resolution_reference = forms.CharField(label="Beschlussnachweis (z. B. Protokollreferenz)", max_length=200)
    confirm = forms.BooleanField(label="Ich bestätige die Entscheidung des Vorstands.")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["membership_type"].queryset = MembershipType.objects.filter(is_active=True, key__in=("ORDINARY", "PASSIVE")).order_by("name")
        self.fields["membership_type"].label_from_instance = lambda kind: kind.name

    def clean(self):
        data = super().clean()
        if data.get("decision_date") and data["decision_date"] > timezone.localdate():
            self.add_error("decision_date", "Beschlussdatum darf nicht in der Zukunft liegen.")
        if data.get("outcome") == "approved":
            if not data.get("membership_type"):
                self.add_error("membership_type", "Bitte auswählen.")
            day = data.get("entry_date")
            if not day or day > timezone.localdate():
                self.add_error("entry_date", "Gültiges Eintrittsdatum bis heute wählen.")
        return data
