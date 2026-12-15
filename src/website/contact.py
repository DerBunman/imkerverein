"""Bounded public contact form; no production delivery until the mail gate."""
from uuid import uuid4

from django import forms
from django.core.exceptions import ValidationError
from django.db import DatabaseError
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from accounts import rate_limits
from notifications import contact_settings, mail, outbox

from . import cms

synthetic_address = mail.synthetic_address


def available():
    return contact_settings.available()


class ContactForm(forms.Form):
    submission_id = forms.UUIDField(initial=uuid4, widget=forms.HiddenInput)
    name = forms.CharField(label="Name (optional)", max_length=120, required=False,
                           widget=forms.TextInput(attrs={"autocomplete": "name"}))
    email = forms.EmailField(label="E-Mail-Adresse", max_length=254,
                             widget=forms.EmailInput(attrs={"autocomplete": "email"}))
    subject = forms.CharField(label="Betreff (optional)", max_length=160, required=False)
    message = forms.CharField(label="Nachricht", max_length=4000,
                               widget=forms.Textarea(attrs={"rows": 7}))
    website = forms.CharField(required=False, max_length=200,
                               widget=forms.TextInput(attrs={"tabindex": "-1", "autocomplete": "off"}))


def deliver(data):
    """Acknowledge durable queue acceptance, not SMTP delivery."""
    try:
        outbox.enqueue_contact(data)
    except (ValidationError, DatabaseError):
        return False
    return True


@never_cache
@sensitive_post_parameters()
@csrf_protect
@require_http_methods(["GET", "HEAD", "POST"])
def contact_form(request):
    if not available():
        raise Http404
    page = cms.published_payload("contact")
    context = {"page": page, "content_key": "contact"}
    config = contact_settings.current()
    if request.method != "POST":
        return render(request, "website/contact.html", {
            **context, "form": ContactForm(),
            "sent": request.session.pop("contact_sent", False) if request.method == "GET" else False,
            "confirmation": config.confirmation,
        })
    wait = rate_limits.retry_after(request, "contact")
    if wait:
        response = render(request, "website/contact.html", {
            **context, "form": ContactForm(), "limited": True,
        }, status=429)
        response["Retry-After"] = str(wait)
        return response
    form = ContactForm(request.POST)
    if request.POST.get("website"):
        return redirect("website:contact_form")
    if not form.is_valid():
        return render(request, "website/contact.html", {**context, "form": form}, status=400)
    if not deliver(form.cleaned_data):
        form.add_error(None, "Die Nachricht konnte nicht entgegengenommen werden. Bitte später erneut versuchen.")
        return render(request, "website/contact.html", {**context, "form": form}, status=503)
    request.session["contact_sent"] = True
    return redirect("website:contact_form")
