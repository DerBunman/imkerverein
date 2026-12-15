"""Guarded contact configuration with immediate save and revision audit."""
from dataclasses import dataclass

from django import forms
from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from accounts import mfa, policy, role_admin
from accounts.permissions import PermissionCode

from . import mail
from .models import ContactSettings, ContactSettingsAudit

DEFAULT_CONFIRMATION = "Vielen Dank. Deine Testnachricht wurde entgegengenommen."


@dataclass(frozen=True)
class Configuration:
    enabled: bool
    recipients: list
    confirmation: str
    revision: int = 0


def current():
    saved = ContactSettings.objects.filter(pk=1).first()
    if saved is not None:
        return Configuration(saved.enabled, saved.recipients, saved.confirmation, saved.revision)
    # Backward-compatible local default, superseded by the first saved configuration.
    return Configuration(settings.CONTACT_FORM_ENABLED, [settings.CONTACT_RECIPIENT], DEFAULT_CONFIRMATION)


def valid(config):
    return (
        mail.valid_recipients(config.recipients)
        and isinstance(config.confirmation, str)
        and 0 < len(config.confirmation.strip()) <= 500
    )


def available():
    if not mail.transport_ready():
        return False
    if not settings.CONTACT_FORM_ENABLED and not role_admin.local_enabled():
        return False
    config = current()
    return config.enabled and valid(config)


def actor_for(request, *, lock=False):
    if not role_admin.local_enabled():
        raise PermissionDenied
    actor = mfa.current_account(request, lock=lock)
    if actor is None or not role_admin.eligible_account(actor) or not mfa.verified_for(request, actor):
        raise PermissionDenied
    if not policy.allows_request(request, PermissionCode.WEBSITE_MANAGE_CONTACT,
                                 context=policy.AccessContext(user_id=actor.pk, active_membership=True)):
        raise PermissionDenied
    return actor


def can_manage(request):
    try:
        actor_for(request)
    except PermissionDenied:
        return False
    return True


class ContactSettingsForm(forms.Form):
    enabled = forms.BooleanField(label="Kontaktformular aktiv", required=False)
    recipients = forms.CharField(
        label="Empfänger", required=False, max_length=2600,
        widget=forms.Textarea(attrs={"rows": 4}),
        help_text="Eine E-Mail-Adresse pro Zeile, maximal 10. Derzeit ausschließlich Testadressen.",
    )
    confirmation = forms.CharField(label="Bestätigung nach Annahme der Nachricht", max_length=500,
                                   widget=forms.Textarea(attrs={"rows": 3}))
    expected = forms.IntegerField(min_value=0, widget=forms.HiddenInput)

    def clean_recipients(self):
        values = [value.strip().lower() for value in self.cleaned_data["recipients"].splitlines() if value.strip()]
        if values and not mail.valid_recipients(values):
            raise forms.ValidationError("Nur unterschiedliche gültige @example.invalid-Adressen sind zulässig.")
        return values

    def clean(self):
        data = super().clean()
        if data.get("enabled") and not data.get("recipients"):
            self.add_error("recipients", "Für ein aktives Formular mindestens einen Empfänger angeben.")
        return data


@transaction.atomic
def save(request, data):
    role_admin.lock_control()
    actor = actor_for(request, lock=True)
    previous = current()
    if previous.revision != data["expected"]:
        raise ValidationError("Einstellungen wurden zwischenzeitlich geändert. Bitte neu laden.")
    new = Configuration(data["enabled"], data["recipients"], data["confirmation"], previous.revision + 1)
    if not isinstance(new.confirmation, str) or not new.confirmation.strip() or len(new.confirmation) > 500:
        raise ValidationError("Ungültiger Bestätigungstext.")
    if (new.enabled or new.recipients) and not valid(new):
        raise ValidationError("Ungültige Kontakteinstellungen.")
    fields = [key for key in ("enabled", "recipients", "confirmation")
              if getattr(previous, key) != getattr(new, key)]
    ContactSettings.objects.update_or_create(pk=1, defaults={
        "enabled": new.enabled, "recipients": new.recipients, "confirmation": new.confirmation,
        "revision": new.revision, "updated_by": actor,
    })
    ContactSettingsAudit.objects.create(actor=actor, revision=new.revision, changed_fields=fields,
                                        recipient_count=len(new.recipients), enabled=new.enabled)


@never_cache
@sensitive_post_parameters()
@csrf_protect
@require_http_methods(["GET", "POST"])
def edit(request):
    actor_for(request)
    config = current()
    recipients = config.recipients if isinstance(config.recipients, list) else []
    form = ContactSettingsForm(request.POST if request.method == "POST" else None, initial={
        "enabled": config.enabled, "recipients": "\n".join(str(value) for value in recipients),
        "confirmation": config.confirmation, "expected": config.revision,
    })
    if request.method == "POST" and form.is_valid():
        try:
            save(request, form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            return redirect("website:contact_settings")
    return render(request, "notifications/contact_settings.html", {
        "form": form, "available": available(),
        "history": ContactSettingsAudit.objects.order_by("-revision")[:20],
    }, status=400 if request.method == "POST" else 200)
