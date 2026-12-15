from typing import ClassVar

from django import forms
from django.utils import timezone

from . import import_csv
from .models import PERSON_KINDS, Member, MembershipType


class ContactForm(forms.ModelForm):
    expected = forms.CharField(max_length=64, widget=forms.HiddenInput)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.person_kind == "legal":
            self.fields["given_names"].disabled = True
            self.fields["family_name"].disabled = True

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
    decision_date = forms.DateField(label="Beschlussdatum",
                                    widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    resolution_reference = forms.CharField(label="Beschlussnachweis (z. B. Protokollreferenz)", max_length=200)
    person_kind = forms.ChoiceField(label="Geprüfte Personenart (bei Aufnahme)",
                                    choices=[("", "Bitte auswählen"), *PERSON_KINDS[1:]], required=False)
    organization_name = forms.CharField(label="Name der juristischen Person", max_length=200, required=False)
    representation_reference = forms.CharField(label="Nachweis gesetzliche Zustimmung / Vertretung",
                                               max_length=200, required=False)
    confirm = forms.BooleanField(label="Ich bestätige die Entscheidung des Vorstands.")

    def __init__(self, *args, application=None, **kwargs):
        super().__init__(*args, **kwargs)
        if application is not None and application.person_kind != "unknown":
            self.fields["person_kind"].initial = application.person_kind
            self.fields["person_kind"].disabled = True
            self.fields["organization_name"].initial = application.organization_name
            self.fields["organization_name"].disabled = True
        self.fields["membership_type"].queryset = MembershipType.objects.filter(is_active=True, statutory_class__in=("ordinary", "passive")).order_by("name")
        self.fields["membership_type"].label_from_instance = lambda kind: kind.name

    def clean(self):
        data = super().clean()
        if data.get("decision_date") and data["decision_date"] > timezone.localdate():
            self.add_error("decision_date", "Beschlussdatum darf nicht in der Zukunft liegen.")
        if data.get("outcome") == "approved":
            kind = data.get("person_kind")
            if kind not in {"adult", "minor", "legal"}:
                self.add_error("person_kind", "Personenart prüfen.")
            if kind == "legal" and not data.get("organization_name"):
                self.add_error("organization_name", "Name der juristischen Person angeben.")
            if kind in {"minor", "legal"} and not data.get("representation_reference"):
                self.add_error("representation_reference", "Zustimmungs- bzw. Vertretungsnachweis erforderlich.")
            if not data.get("membership_type"):
                self.add_error("membership_type", "Bitte auswählen.")
            day = data.get("entry_date")
            if not day or day > timezone.localdate():
                self.add_error("entry_date", "Gültiges Eintrittsdatum bis heute wählen.")
        return data
