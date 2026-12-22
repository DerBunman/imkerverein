from django import forms


class NotificationPreferenceForm(forms.Form):
    expected = forms.IntegerField(widget=forms.HiddenInput, min_value=0)
    events_enabled = forms.BooleanField(
        label="Termine",
        required=False,
        initial=True,
        help_text="Optionale Erinnerungen an Termine, für die du angemeldet bist. Bestätigungen, Absagen und Änderungen bleiben unabhängig davon Pflichtmitteilungen.",
    )
    news_enabled = forms.BooleanField(
        label="News",
        required=False,
        initial=True,
        help_text="Optionale Hinweise zu neuen Vereinsnachrichten. Vorbereitet; die Zustellung wird erst mit dem späteren Nachrichtenversand aktiviert.",
    )
