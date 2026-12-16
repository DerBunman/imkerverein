from django import forms

from .models import MembershipType
from .type_admin import FLAGS


class TypeCreateForm(forms.Form):
    name = forms.CharField(label="Bezeichnung", max_length=120)
    statutory_class = forms.ChoiceField(label="Satzungszuordnung", required=False,
                                        choices=MembershipType.StatutoryClass.choices,
                                        help_text="Nach Festlegung unveränderlich; offene Typen nicht für reguläre Aufnahme.")
    description = forms.CharField(label="Beschreibung", max_length=2000, required=False,
                                  widget=forms.Textarea(attrs={"rows": 3}))


class MetadataForm(TypeCreateForm):
    colony_reporting_default = forms.TypedChoiceField(
        label="Völkermeldepflicht (Grundregel)", required=False,
        choices=[("", "Ungeklärt"), ("yes", "Ja"), ("no", "Nein")],
        coerce=lambda value: value == "yes", empty_value=None,
        help_text="Gilt, sofern keine ausdrücklich freigegebene Regelversion am Stichtag greift.",
    )
    is_active = forms.BooleanField(label="Für neue Zuordnungen aktiv", required=False)
    expected = forms.IntegerField(min_value=0, widget=forms.HiddenInput)


def yes_no(value):
    return {"yes": True, "no": False}[value]


class PolicyDraftForm(forms.Form):
    expected = forms.IntegerField(min_value=0, widget=forms.HiddenInput)
    valid_from = forms.DateField(label="Gültig ab (heutiges Datum = sofort)", required=False,
                                 widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    valid_until = forms.DateField(label="Gültig bis (exklusiv, optional)", required=False,
                                  widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    default_association_fee_group = forms.CharField(
        label="Standard-Verbandsgruppe (Vorschlag)", max_length=80, required=False,
        help_text="Nur Vorschlagsschlüssel. Die tatsächliche Verbandsgruppe folgt mit der Finanzbasis.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for key, label in FLAGS:
            self.fields[key] = forms.TypedChoiceField(
                label=label, choices=[("", "Bitte auswählen"), ("yes", "Ja"), ("no", "Nein")],
                coerce=yes_no,
            )

    def clean(self):
        data = super().clean()
        start, end = data.get("valid_from"), data.get("valid_until")
        if end and (not start or end <= start):
            self.add_error("valid_until", "Das Ende muss nach dem Beginn liegen.")
        return data


class DemoApprovalForm(forms.Form):
    expected = forms.IntegerField(min_value=0, widget=forms.HiddenInput)
    version = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    confirm = forms.BooleanField(label="Regelversion ausdrücklich freigeben")


class CancelScheduledForm(DemoApprovalForm):
    confirm = forms.BooleanField(label="Geplante Änderung ausdrücklich aufheben")
    reason = forms.CharField(label="Grund der Aufhebung", max_length=300)
