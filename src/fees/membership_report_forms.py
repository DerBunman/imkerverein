"""Forms for confirmed association membership reports and legacy attestations."""
from django import forms

from members import reporting_clock

from .forms import date_field
from .membership_report_constants import MAX_MEMBERS
from .models import AssociationReport


class ReportForm(forms.Form):
    reporting_date = date_field("Mitgliedschaftsstichtag", required=True)
    occurred_on = date_field("Datum der tatsächlichen Meldung", required=True)
    recipient = forms.CharField(label="Tatsächlicher Empfänger", max_length=180,
                                widget=forms.TextInput(attrs={"readonly": True}))
    kind = forms.ChoiceField(label="Meldeart", widget=forms.HiddenInput, choices=[
        (AssociationReport.Kind.FULL, "Vollmeldung"),
        (AssociationReport.Kind.PARTIAL, "Teilmeldung"),
    ])
    predecessor = forms.IntegerField(label="Basis-Meldung", required=False, min_value=1, widget=forms.HiddenInput)
    reference = forms.CharField(label="Externe Belegreferenz", max_length=160)
    original_reviewed = forms.BooleanField(
        label="Original der eingereichten Meldung geprüft", required=False,
    )
    digest = forms.CharField(widget=forms.HiddenInput)
    signature = forms.CharField(widget=forms.HiddenInput, required=False)
    confirm = forms.BooleanField(
        label="Ich bestätige, dass genau die angezeigten Daten tatsächlich gemeldet wurden.", required=False,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["reporting_date"].widget.attrs["readonly"] = True

    def clean(self):
        data = super().clean()
        if data.get("occurred_on") and data["occurred_on"] > reporting_clock.today():
            self.add_error("occurred_on", "Das Datum darf nicht in der Zukunft liegen.")
        return data


class LegacyAttestationForm(forms.Form):
    external_reference = forms.CharField(
        label="Referenz des externen Originals", max_length=160,
        help_text="Das Original bleibt außerhalb des Portals und wird hier nicht hochgeladen.",
    )
    external_count = forms.IntegerField(
        label="Im Original ausgewiesene Anzahl", min_value=0, max_value=MAX_MEMBERS,
    )
    confirm_all = forms.BooleanField(required=True)
