"""Bounded public contact form; no production delivery until the mail gate."""
from smtplib import SMTPException

from django import forms
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.mail import EmailMessage
from django.core.validators import validate_email
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods

from accounts import rate_limits, role_admin

from . import cms


def synthetic_address(value):
    if not isinstance(value, str) or not value.lower().endswith("@example.invalid"):
        return False
    try:
        validate_email(value)
    except ValidationError:
        return False
    return True


def available():
    if not settings.CONTACT_FORM_ENABLED or not synthetic_address(settings.CONTACT_RECIPIENT):
        return False
    if not synthetic_address(settings.DEFAULT_FROM_EMAIL):
        return False
    if settings.CONTACT_FORM_TEST_MODE:
        # Explicit test profile, never a production SMTP escape hatch. The
        # runner must have switched to its isolated PostgreSQL test database.
        db = settings.DATABASES["default"]
        test_name = db.get("TEST", {}).get("NAME")
        return (
            not settings.DEBUG
            and db["ENGINE"] == "django.db.backends.postgresql"
            and isinstance(test_name, str)
            and test_name.startswith("test_")
            and db["NAME"] == test_name
            and settings.EMAIL_BACKEND == "django.core.mail.backends.locmem.EmailBackend"
        )
    return (
        role_admin.local_enabled()
        and settings.EMAIL_BACKEND == "django.core.mail.backends.smtp.EmailBackend"
        and settings.EMAIL_HOST == "mailpit"
        and settings.EMAIL_PORT == 1025
        and not settings.EMAIL_USE_TLS
        and not settings.EMAIL_USE_SSL
    )


class ContactForm(forms.Form):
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
    """Fixed server recipient and envelope; no auto-reply or local message storage."""
    if not available():
        return False
    body = (
        f"Name: {data['name'] or 'Nicht angegeben'}\n"
        f"E-Mail: {data['email']}\n"
        f"Betreff: {data['subject'] or 'Nicht angegeben'}\n\n"
        f"{data['message']}"
    )
    try:
        return EmailMessage(
            subject="Kontaktformular – Imkerverein",
            body=body,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[settings.CONTACT_RECIPIENT],
            reply_to=[data["email"]],
        ).send() == 1
    except (OSError, SMTPException, ValueError):
        # Do not log user data or SMTP responses; no blind automatic retry.
        return False


@never_cache
@csrf_protect
@require_http_methods(["GET", "HEAD", "POST"])
def contact_form(request):
    if not available():
        raise Http404
    page = cms.published_payload("contact")
    context = {"page": page, "content_key": "contact"}
    if request.method != "POST":
        return render(request, "website/contact.html", {
            **context, "form": ContactForm(),
            "sent": request.session.pop("contact_sent", False) if request.method == "GET" else False,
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
        form.add_error(None, "Die Nachricht konnte nicht übermittelt werden. Bitte später erneut versuchen.")
        return render(request, "website/contact.html", {**context, "form": form}, status=503)
    request.session["contact_sent"] = True
    return redirect("website:contact_form")
