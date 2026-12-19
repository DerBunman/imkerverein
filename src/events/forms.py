from django import forms

from .local_time import InvalidLocalTime, resolve_berlin_time


class ManualNoticeForm(forms.Form):
    method = forms.ChoiceField(label="Zustellweg", choices=[
        ("personal", "Persönlich"), ("phone", "Telefonisch"), ("post", "Brief"),
    ])
    note = forms.CharField(label="Nachweis / Hinweis", max_length=300)
    occurred_on = forms.DateField(label="Datum der Zustellung", widget=forms.DateInput(attrs={"type": "date"}))


class ManualNoticeCorrectionForm(ManualNoticeForm):
    reason = forms.CharField(
        label="Grund der Korrektur", max_length=300,
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    expected_method = forms.ChoiceField(widget=forms.HiddenInput, choices=[
        ("personal", "Persönlich"), ("phone", "Telefonisch"), ("post", "Brief"),
    ])
    expected_note = forms.CharField(max_length=300, widget=forms.HiddenInput)
    expected_occurred_on = forms.DateField(widget=forms.HiddenInput)


def _clean_reminder(data):
    """Validate the optional reminder pairing: enabled implies a bounded lead time."""
    enabled = bool(data.get("reminder_enabled"))
    hours = data.get("reminder_hours")
    if enabled and hours is None:
        raise forms.ValidationError("Bitte einen Vorlauf in Stunden angeben, wenn die Erinnerung aktiviert ist.")
    if not enabled and hours is not None:
        raise forms.ValidationError("Bitte die Erinnerung aktivieren oder den Vorlauf leeren.")
    return data


class EventCreateForm(forms.Form):
    title = forms.CharField(label="Titel", max_length=200)
    date = forms.DateField(label="Datum", widget=forms.DateInput(attrs={"type": "date"}))
    start = forms.TimeField(label="Beginn", widget=forms.TimeInput(attrs={"type": "time"}))
    end = forms.TimeField(label="Ende", widget=forms.TimeInput(attrs={"type": "time"}))
    start_occurrence = forms.ChoiceField(label="Beginn bei doppelter Uhrzeit", required=False, choices=[
        ("", "Keine doppelte Uhrzeit"), ("earlier", "Frühere Uhrzeit"), ("later", "Spätere Uhrzeit"),
    ])
    end_occurrence = forms.ChoiceField(label="Ende bei doppelter Uhrzeit", required=False, choices=[
        ("", "Keine doppelte Uhrzeit"), ("earlier", "Frühere Uhrzeit"), ("later", "Spätere Uhrzeit"),
    ])
    audience = forms.ChoiceField(label="Zielgruppe", choices=[
        ("public", "Öffentlich"), ("member", "Mitglieder"), ("board", "Vorstand"),
    ])
    capacity = forms.IntegerField(label="Teilnahmeplätze", min_value=1)
    reminder_enabled = forms.BooleanField(label="Erinnerung an bestätigte Teilnehmende aktivieren", required=False)
    reminder_hours = forms.IntegerField(
        label="Vorlauf in Stunden vor Beginn", min_value=1, max_value=168, required=False,
    )

    def clean(self):
        from datetime import datetime

        data = super().clean()
        data = _clean_reminder(data)
        if not all(data.get(field) for field in ("date", "start", "end")):
            return data
        try:
            data["starts_at"] = resolve_berlin_time(
                datetime.combine(data["date"], data["start"]), occurrence=data.get("start_occurrence") or None,
            )
            data["ends_at"] = resolve_berlin_time(
                datetime.combine(data["date"], data["end"]), occurrence=data.get("end_occurrence") or None,
            )
        except InvalidLocalTime as error:
            raise forms.ValidationError(str(error)) from error
        if data["ends_at"] <= data["starts_at"]:
            raise forms.ValidationError("Das Ende muss nach dem Beginn am selben Tag liegen.")
        return data


class GuestForm(forms.Form):
    name = forms.CharField(label="Name des Gastes", max_length=200)
    email = forms.EmailField(
        label="E-Mail des Gastes (optional, nur für sichere Testzustellung)", required=False,
    )
    guest_id = forms.UUIDField(widget=forms.HiddenInput)
    allow_overbooking = forms.BooleanField(
        label="Überbuchung ausdrücklich bestätigen, falls kein Platz frei ist", required=False,
    )


class ReminderForm(forms.Form):
    reminder_enabled = forms.BooleanField(label="Erinnerung an bestätigte Teilnehmende aktivieren", required=False)
    reminder_hours = forms.IntegerField(
        label="Vorlauf in Stunden vor Beginn", min_value=1, max_value=168, required=False,
    )

    def clean(self):
        return _clean_reminder(super().clean())


class MemberRegistrationForm(forms.Form):
    member = forms.UUIDField()
    allow_overbooking = forms.BooleanField(required=False)


class CapacityForm(forms.Form):
    capacity = forms.IntegerField(label="Teilnahmeplätze", min_value=1)


class SeriesCreateForm(EventCreateForm):
    frequency = forms.ChoiceField(label="Wiederholung", choices=[
        ("daily", "Täglich"), ("weekly", "Wöchentlich"), ("monthly", "Monatlich"), ("yearly", "Jährlich"),
    ])
    count = forms.IntegerField(label="Anzahl Termine", min_value=1, max_value=100, required=False)
    until = forms.DateField(label="Oder Enddatum", required=False, widget=forms.DateInput(attrs={"type": "date"}))

    def clean(self):
        data = _clean_reminder(forms.Form.clean(self))
        if (data.get("count") is None) == (data.get("until") is None):
            raise forms.ValidationError("Bitte genau eine Anzahl oder ein Enddatum angeben.")
        return data


class SeriesChangeForm(forms.Form):
    scope = forms.ChoiceField(label="Änderungsbereich", choices=[
        ("single", "Nur dieser Termin"), ("following", "Dieser und folgende"), ("future", "Alle zukünftigen"),
    ])
    title = forms.CharField(label="Titel", max_length=200)
    audience = forms.ChoiceField(label="Zielgruppe", required=False, choices=[
        ("", "Je Termin beibehalten"), ("public", "Öffentlich"), ("member", "Mitglieder"), ("board", "Vorstand"),
    ])
    capacity = forms.IntegerField(label="Teilnahmeplätze (leer: beibehalten)", required=False, min_value=1)
    start_time = forms.TimeField(label="Beginn (leer: beibehalten)", required=False,
                                 widget=forms.TimeInput(attrs={"type": "time"}))
    end_time = forms.TimeField(label="Ende (leer: beibehalten)", required=False,
                               widget=forms.TimeInput(attrs={"type": "time"}))
    day_shift = forms.IntegerField(label="Datum um Tage verschieben", min_value=-366, max_value=366, initial=0)
    start_occurrence = forms.ChoiceField(label="Beginn bei doppelter Uhrzeit", required=False, choices=[
        ("", "Keine Auswahl"), ("earlier", "Frühere Uhrzeit"), ("later", "Spätere Uhrzeit"),
    ])
    end_occurrence = forms.ChoiceField(label="Ende bei doppelter Uhrzeit", required=False, choices=[
        ("", "Keine Auswahl"), ("earlier", "Frühere Uhrzeit"), ("later", "Spätere Uhrzeit"),
    ])
    expected_audit = forms.IntegerField(widget=forms.HiddenInput, min_value=0)
    confirm = forms.BooleanField(label="Änderung für den gewählten Bereich ausdrücklich bestätigen")


class SeriesScopeForm(forms.Form):
    scope = forms.ChoiceField(label="Bereich", choices=[
        ("single", "Nur dieser Termin"), ("following", "Dieser und folgende"), ("future", "Alle zukünftigen"),
    ])
    expected_audit = forms.IntegerField(widget=forms.HiddenInput, min_value=0)
    confirm = forms.BooleanField(label="Aktion für den gewählten Bereich ausdrücklich bestätigen")
