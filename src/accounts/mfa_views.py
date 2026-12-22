import base64

import pyotp
import qrcode
from django import forms
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods, require_POST
from qrcode.image.svg import SvgPathFillImage

from . import mfa, portal_redirect
from .rate_limits import retry_after


class PasswordForm(forms.Form):
    password = forms.CharField(
        label="Aktuelles Passwort", strip=False, max_length=4096,
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
    )


class FactorForm(forms.Form):
    code = forms.CharField(
        label="Authenticator- oder Wiederherstellungscode", max_length=64,
        widget=forms.TextInput(attrs={"autocomplete": "one-time-code", "autocapitalize": "off"}),
    )


class EnrollmentCodeForm(forms.Form):
    code = forms.RegexField(
        regex=r"^[0-9]{6}$", label="Sechsstelliger Code", max_length=6,
        widget=forms.TextInput(attrs={"autocomplete": "one-time-code", "inputmode": "numeric"}),
    )


def throttled(request):
    wait = retry_after(request, "mfa", request.user.email)
    if wait:
        response = render(request, "accounts/rate_limited.html", status=429)
        response["Retry-After"] = str(wait)
        return response
    return None


@never_cache
@csrf_protect
@login_required(login_url="accounts:login")
@require_http_methods(["GET", "POST"])
def challenge(request):
    if request.method == "GET":
        portal_redirect.remember_destination(
            request, request.GET.get("next"), replace=mfa.is_verified(request),
        )
    if not mfa.has_device(request.user):
        return redirect("accounts:mfa_setup")
    form = FactorForm(request.POST if request.method == "POST" else None)
    if request.method == "POST":
        response = throttled(request)
        if response is not None:
            return response
        if form.is_valid() and mfa.verify_factor(request, form.cleaned_data["code"]):
            mfa.complete_login(request)
            return redirect(portal_redirect.consume_destination(request))
        form.add_error(None, "Der Code ist ungültig, abgelaufen oder bereits verwendet.")
    return render(request, "accounts/mfa_challenge.html", {"form": form})


@never_cache
@csrf_protect
@login_required(login_url="accounts:login")
@require_http_methods(["GET", "POST"])
def setup(request):
    if request.method == "GET":
        portal_redirect.remember_destination(
            request, request.GET.get("next"), replace=mfa.is_verified(request),
        )
    user = mfa.current_account(request)
    if user is None:
        return redirect("accounts:login")
    if mfa.has_device(user) and not mfa.verified_for(request, user, recent=True):
        return redirect("accounts:mfa_challenge")
    form = PasswordForm(request.POST if request.method == "POST" else None)
    if request.method == "POST":
        response = throttled(request)
        if response is not None:
            return response
        if form.is_valid() and mfa.start_enrollment(request, form.cleaned_data["password"]):
            return redirect("accounts:mfa_confirm")
        form.add_error(None, "Die Bestätigung ist fehlgeschlagen.")
    return render(request, "accounts/mfa_setup.html", {"form": form})


@never_cache
@csrf_protect
@login_required(login_url="accounts:login")
@require_http_methods(["GET", "POST"])
def confirm(request):
    user = mfa.current_account(request)
    seed = mfa.pending_seed(request, user) if user is not None else None
    if seed is None:
        return redirect("accounts:mfa_setup")
    form = EnrollmentCodeForm(request.POST if request.method == "POST" else None)
    if request.method == "POST":
        response = throttled(request)
        if response is not None:
            return response
        if form.is_valid():
            codes = mfa.finish_enrollment(request, form.cleaned_data["code"])
            if codes is not None:
                mfa.complete_login(request)
                return render(request, "accounts/mfa_recovery.html", {
                    "codes": codes, "continue_url": portal_redirect.consume_destination(request),
                })
        form.add_error(None, "Der Code konnte nicht bestätigt werden.")
    uri = pyotp.TOTP(seed).provisioning_uri(name=user.email, issuer_name=settings.CLUB_NAME)
    # QR generation stays local; the secret is never sent to an external service.
    image = qrcode.make(uri, image_factory=SvgPathFillImage)
    qr_data = base64.b64encode(image.to_string()).decode()
    return render(request, "accounts/mfa_confirm.html", {
        "form": form, "seed": seed, "qr_data": qr_data,
    })


@never_cache
@csrf_protect
@login_required(login_url="accounts:login")
@require_POST
def revoke_sessions(request):
    response = throttled(request)
    if response is not None:
        return response
    form = PasswordForm(request.POST)
    if form.is_valid() and mfa.revoke_other_sessions(request, form.cleaned_data["password"]):
        return render(request, "accounts/mfa_revoked.html")
    return render(request, "accounts/mfa_revoke_failed.html", status=403)
