"""Equipment forms with Berlin wall-time resolution for reservation intervals."""
from datetime import datetime

from django import forms

from events.local_time import InvalidLocalTime, resolve_berlin_time

OCCURRENCE_CHOICES = [
    ("", "Keine doppelte Uhrzeit"),
    ("earlier", "Frühere Uhrzeit"),
    ("later", "Spätere Uhrzeit"),
]


def _clean_max_loan_days(value):
    if value in (None, ""):
        return None
    return value


def _resolve_berlin(date_value, time_value, occurrence):
    if not date_value or not time_value:
        return None
    try:
        return resolve_berlin_time(
            datetime.combine(date_value, time_value), occurrence=occurrence or None,
        )
    except InvalidLocalTime as error:
        raise forms.ValidationError(str(error)) from error


class TypeForm(forms.Form):
    name = forms.CharField(label="Name", max_length=120)
    description = forms.CharField(label="Beschreibung", required=False, widget=forms.Textarea(attrs={"rows": 3}))
    max_loan_days = forms.IntegerField(
        label="Höchstleihdauer in Tagen (leer: keine Begrenzung)", required=False, min_value=1, max_value=3650,
    )
    expected = forms.IntegerField(widget=forms.HiddenInput, required=False, min_value=0)

    def clean_max_loan_days(self):
        return _clean_max_loan_days(self.cleaned_data.get("max_loan_days"))


class AssetForm(forms.Form):
    equipment_type_id = forms.ChoiceField(label="Gerätetyp")
    inventory_number = forms.CharField(label="Inventarnummer", max_length=120)
    description = forms.CharField(label="Beschreibung", required=False, widget=forms.Textarea(attrs={"rows": 3}))
    condition = forms.CharField(label="Zustand", required=False, max_length=300)
    accessories = forms.CharField(label="Zubehör", required=False, widget=forms.Textarea(attrs={"rows": 2}))
    storage_location = forms.CharField(label="Standort (nur Inventarverwaltung)", required=False, max_length=200)
    public_location = forms.CharField(
        label="Öffentlicher Standort (Mitgliederansicht, optional)", required=False, max_length=200,
    )
    max_loan_days = forms.IntegerField(
        label="Höchstleihdauer in Tagen (leer: Typwert)", required=False, min_value=1, max_value=3650,
    )
    expected = forms.IntegerField(widget=forms.HiddenInput, required=False, min_value=0)

    def __init__(self, *args, type_choices=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["equipment_type_id"].choices = type_choices

    def clean_max_loan_days(self):
        return _clean_max_loan_days(self.cleaned_data.get("max_loan_days"))


class AssetStatusForm(forms.Form):
    status = forms.ChoiceField(label="Status", choices=[
        ("available", "Verfügbar"), ("maintenance", "Wartung"), ("retired", "Ausgemustert"),
    ])
    reason = forms.CharField(label="Grund (bei Wartung/Ausmusterung erforderlich)", required=False, max_length=300)
    condition = forms.CharField(label="Zustand", required=False, max_length=300)
    expected = forms.IntegerField(widget=forms.HiddenInput, required=False, min_value=0)


class RequestForm(forms.Form):
    asset = forms.UUIDField(label="Gerät")
    start_date = forms.DateField(label="Beginn am", widget=forms.DateInput(attrs={"type": "date"}))
    start_time = forms.TimeField(label="Beginn um", widget=forms.TimeInput(attrs={"type": "time"}))
    start_occurrence = forms.ChoiceField(label="Beginn bei doppelter Uhrzeit", required=False,
                                         choices=OCCURRENCE_CHOICES)
    end_date = forms.DateField(label="Ende am", widget=forms.DateInput(attrs={"type": "date"}))
    end_time = forms.TimeField(label="Ende um", widget=forms.TimeInput(attrs={"type": "time"}))
    end_occurrence = forms.ChoiceField(label="Ende bei doppelter Uhrzeit", required=False,
                                       choices=OCCURRENCE_CHOICES)

    def clean(self):
        data = super().clean()
        data["starts_at"] = _resolve_berlin(data.get("start_date"), data.get("start_time"),
                                            data.get("start_occurrence"))
        data["ends_at"] = _resolve_berlin(data.get("end_date"), data.get("end_time"),
                                          data.get("end_occurrence"))
        if data["starts_at"] is not None and data["ends_at"] is not None and data["ends_at"] <= data["starts_at"]:
            raise forms.ValidationError("Das Ende muss nach dem Beginn liegen.")
        return data


class OfflineRequestForm(RequestForm):
    member = forms.UUIDField(label="Mitglied")


class RevisionForm(forms.Form):
    expected = forms.IntegerField(widget=forms.HiddenInput, min_value=0)


class ExtensionForm(RevisionForm):
    end_date = forms.DateField(label="Neues Ende am", widget=forms.DateInput(attrs={"type": "date"}))
    end_time = forms.TimeField(label="Neues Ende um", widget=forms.TimeInput(attrs={"type": "time"}))
    end_occurrence = forms.ChoiceField(label="Ende bei doppelter Uhrzeit", required=False,
                                       choices=OCCURRENCE_CHOICES)

    def clean(self):
        data = super().clean()
        data["proposed_end"] = _resolve_berlin(data.get("end_date"), data.get("end_time"),
                                               data.get("end_occurrence"))
        return data


class DecisionReasonForm(RevisionForm):
    reason = forms.CharField(label="Grund", max_length=300, widget=forms.Textarea(attrs={"rows": 2}))
    confirm = forms.BooleanField(label="Entscheidung ausdrücklich bestätigen")


class ExtensionDecisionForm(RevisionForm):
    extension = forms.UUIDField(widget=forms.HiddenInput)
    outcome = forms.ChoiceField(choices=(("approve", "Genehmigen"), ("reject", "Ablehnen")))
    reason = forms.CharField(label="Grund (bei Ablehnung erforderlich)", required=False, max_length=300)


class ManualNoticeForm(RevisionForm):
    notice = forms.UUIDField()
    decision = forms.UUIDField(required=False)
    note = forms.CharField(label="Nachweis / Hinweis", max_length=300, widget=forms.Textarea(attrs={"rows": 2}))


class InventoryCommunicationForm(forms.Form):
    change_id = forms.UUIDField()
    note = forms.CharField(max_length=300)


class IssueLoanForm(forms.Form):
    asset = forms.UUIDField(label="Gerät")
    member = forms.UUIDField(label="Mitglied")
    reservation = forms.UUIDField(label="Bestätigte Reservierung (optional)", required=False)
    due_date = forms.DateField(label="Fällig am", widget=forms.DateInput(attrs={"type": "date"}))
    due_time = forms.TimeField(label="Fällig um", widget=forms.TimeInput(attrs={"type": "time"}))
    due_occurrence = forms.ChoiceField(label="Fälligkeit bei doppelter Uhrzeit", required=False,
                                       choices=OCCURRENCE_CHOICES)
    condition = forms.CharField(label="Zustand bei Ausgabe", required=False, max_length=300)
    accessories = forms.CharField(label="Zubehör bei Ausgabe", required=False, max_length=1000,
                                  widget=forms.Textarea(attrs={"rows": 2}))
    note = forms.CharField(label="Notiz zur Ausgabe", required=False, max_length=300,
                           widget=forms.Textarea(attrs={"rows": 2}))
    confirm_reservation_overlap = forms.BooleanField(
        label="Konflikt mit bestätigter Reservierung ausdrücklich bestätigen", required=False,
    )

    def clean(self):
        data = super().clean()
        starts_at = _resolve_berlin(data.get("due_date"), data.get("due_time"), data.get("due_occurrence"))
        data["due_at"] = starts_at
        return data


class ReturnLoanForm(RevisionForm):
    condition = forms.CharField(label="Zustand bei Rückgabe", required=False, max_length=300)
    accessories = forms.CharField(label="Zubehör bei Rückgabe", required=False, max_length=1000,
                                  widget=forms.Textarea(attrs={"rows": 2}))
    note = forms.CharField(label="Notiz zur Rückgabe", required=False, max_length=300,
                           widget=forms.Textarea(attrs={"rows": 2}))
    location = forms.CharField(label="Standort / Verbleib (Freitext, optional)", required=False,
                               max_length=200)


class LoanTransferForm(RevisionForm):
    to_member = forms.UUIDField(label="Neues Mitglied", widget=forms.Select())
    note = forms.CharField(
        label="Notiz (optional)", required=False, max_length=300,
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    confirm = forms.BooleanField(label="Weiterverleihung ausdrücklich melden")

    def __init__(self, *args, target_choices=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["to_member"].widget.choices = target_choices


class LoanTransferPhoneForm(RevisionForm):
    to_member = forms.UUIDField(label="Neues Mitglied", widget=forms.Select())
    note = forms.CharField(
        label="Notiz zur telefonischen Meldung (optional)", required=False, max_length=300,
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    confirm = forms.BooleanField(label="Telefonische Meldung ausdrücklich dokumentieren")

    def __init__(self, *args, target_choices=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["to_member"].widget.choices = target_choices


class LoanTransferOfflineConfirmForm(RevisionForm):
    transfer = forms.UUIDField(widget=forms.HiddenInput)
    note = forms.CharField(
        label="Nachweis der Übernahme (z. B. Telefonat, Rückruf, Zustimmung)",
        max_length=300, widget=forms.Textarea(attrs={"rows": 2}),
    )
    confirm = forms.BooleanField(
        label="Offline-Übernahme ausdrücklich dokumentieren",
    )


class LoanTransferDecisionForm(RevisionForm):
    transfer = forms.UUIDField(widget=forms.HiddenInput)
    outcome = forms.ChoiceField(
        label="Entscheidung", choices=(("approve", "Bestätigen"), ("reject", "Ablehnen")),
    )
    reason = forms.CharField(
        label="Grund (bei Ablehnung erforderlich)", required=False, max_length=300,
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    confirm = forms.BooleanField(label="Entscheidung ausdrücklich bestätigen")


class LoanTransferCancelForm(RevisionForm):
    transfer = forms.UUIDField(widget=forms.HiddenInput)
    reason = forms.CharField(
        label="Grund (optional)", required=False, max_length=300,
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    confirm = forms.BooleanField(label="Abbruch ausdrücklich bestätigen")


class ReminderSettingsForm(forms.Form):
    due_soon_hours = forms.IntegerField(
        label="Vorlauf vor Fälligkeit (Stunden)", min_value=1, max_value=168,
        help_text="Erinnerung einmalig innerhalb dieses Zeitraums vor der Fälligkeit (1 bis 168 Stunden).",
    )
    overdue_repeat_days = forms.IntegerField(
        label="Wiederholung bei Überfälligkeit (Tage)", min_value=1, max_value=30,
        help_text="Erinnerung ab Fälligkeit und danach in diesem Abstand, solange die Ausleihe aktiv ist (1 bis 30 Tage).",
    )
    expected = forms.IntegerField(widget=forms.HiddenInput, min_value=0)
