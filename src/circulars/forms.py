"""Forms for club circular drafts, recipient selection and explicit send."""
from django import forms
from django.core.exceptions import ValidationError

from accounts.models import Role
from website.cms_forms import BoundedJSONField

from . import recipients, rendering
from .models import Circular


class CreateCircularForm(forms.Form):
    subject = forms.CharField(label="Betreff", max_length=160)

    def clean_subject(self):
        try:
            return rendering.validate_subject(self.cleaned_data["subject"])
        except ValidationError as error:
            raise forms.ValidationError(" ".join(error.messages)) from error


class CircularForm(forms.Form):
    expected = forms.IntegerField(widget=forms.HiddenInput, min_value=0)
    subject = forms.CharField(label="Betreff", max_length=160)
    body = forms.CharField(
        label="Inhalt (Textfassung)", required=False,
        widget=forms.Textarea(attrs={"rows": 12}),
        help_text="Einfacher Text, falls der formatierte Editor nicht geladen wird.",
    )
    rich = BoundedJSONField(required=False, widget=forms.HiddenInput)
    recipient_mode = forms.ChoiceField(
        label="Empfänger", choices=Circular.RecipientMode.choices, widget=forms.RadioSelect,
        help_text="Pflichtmitteilung an aktive Mitglieder mit E-Mail-Adresse; kein Opt-in, kein Briefversand.",
    )
    roles = forms.ModelMultipleChoiceField(
        label="Rollen (ODER-Verknüpfung)", queryset=Role.objects.none(), required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text="Nur aktive, nicht archivierte Rollen. Ein Mitglied mit mehreren Rollen erhält höchstens eine E-Mail.",
    )

    def __init__(self, *args, payload=None, **kwargs):
        super().__init__(*args, **kwargs)
        payload = payload or {}
        self.fields["roles"].queryset = recipients.active_roles()
        self.has_rich = payload.get("rich") is not None
        if payload.get("rich") is not None:
            self.fields["body"].widget.attrs["readonly"] = True
        self.order_fields([
            "subject", "recipient_mode", "roles", "body", "rich", "expected",
        ])

    def clean_subject(self):
        try:
            return rendering.validate_subject(self.cleaned_data["subject"])
        except ValidationError as error:
            raise forms.ValidationError(" ".join(error.messages)) from error

    def clean_rich(self):
        value = self.cleaned_data["rich"]
        if value is None:
            if self.has_rich:
                raise ValidationError("Formatierter Inhalt darf nicht unbeabsichtigt verloren gehen.")
            return None
        try:
            return rendering.validate_content(value)
        except ValidationError as error:
            raise forms.ValidationError(" ".join(error.messages)) from error

    def clean(self):
        data = super().clean()
        if self.errors:
            return data
        rich = data.get("rich")
        raw_body = data.get("body", "")
        if rich is None and len(raw_body) > rendering.MAX_BODY_LENGTH:
            self.add_error("body", "Der Inhalt darf höchstens 20000 Zeichen lang sein.")
            return data
        field = "rich" if rich is not None else "body"
        try:
            document = rich if rich is not None else rendering.content_document(
                None, raw_body,
            )
            _html, rendered_plain = rendering.render_bodies(
                document, origin=rendering.canonical_origin(),
            )
        except ValidationError as error:
            self.add_error(field, " ".join(error.messages))
            return data
        body = rendered_plain if rich is not None else data.get("body", "")
        mode = data["recipient_mode"]
        roles = list(data.get("roles") or ())
        if mode == Circular.RecipientMode.ROLES and not roles:
            self.add_error("roles", "Bitte mindestens eine aktive Rolle auswählen.")
            return data
        if mode == Circular.RecipientMode.ALL_ACTIVE:
            roles = []
        data["payload"] = {
            "subject": data["subject"], "rich": rich, "body": body,
            "recipient_mode": mode, "roles": roles,
        }
        return data


class CircularSendForm(forms.Form):
    expected = forms.IntegerField(widget=forms.HiddenInput, min_value=0)
    preview_token = forms.RegexField(
        regex=r"^[0-9a-f]{64}$", max_length=64, widget=forms.HiddenInput,
        error_messages={"invalid": "Die Vorschau ist ungültig. Bitte erneut öffnen."},
    )
    confirm = forms.BooleanField(
        label="Sofortversand an die geprüfte Empfängerauswahl ausdrücklich bestätigen",
        required=True,
    )
