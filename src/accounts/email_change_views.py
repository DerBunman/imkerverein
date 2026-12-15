"""No GET mutation; verification links retain only a digest in the session."""
from typing import ClassVar

from django import forms
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_http_methods, require_safe

from members import email_changes

from . import invitations, mfa, portal_redirect
from .mfa_views import PasswordForm
from .rate_limits import retry_after


class ChangeForm(PasswordForm):
    email = forms.EmailField(label="Neue E-Mail-Adresse", max_length=254,
                             widget=forms.EmailInput(attrs={"autocomplete": "email"}))
    field_order: ClassVar[list[str]] = ["email", "password"]


def step_up(request, user, destination):
    if not email_changes.ready(request, user):
        portal_redirect.remember_destination(request, reverse(destination), replace=True)
        return redirect("accounts:mfa_challenge" if mfa.has_device(user) else "accounts:mfa_setup")
    return None


def limited(request, action):
    wait = retry_after(request, action, str(request.user.pk))
    if wait:
        response = render(request, "accounts/rate_limited.html", status=429)
        response["Retry-After"] = str(wait)
        return response
    return None


@never_cache
@csrf_protect
@login_required(login_url="accounts:login")
@sensitive_post_parameters()
@require_http_methods(["GET", "HEAD", "POST"])
def start(request):
    user = mfa.current_account(request)
    if user is None or email_changes.eligible_member(user) is None:
        raise PermissionDenied
    response = step_up(request, user, "accounts:email_change")
    if response is not None:
        return response
    form = ChangeForm(request.POST if request.method == "POST" else None)
    if request.method == "POST":
        response = limited(request, "email_change")
        if response is not None:
            return response
        if form.is_valid():
            try:
                email_changes.begin(request, form.cleaned_data["email"], form.cleaned_data["password"])
            except ValidationError as error:
                form.add_error(None, error)
            else:
                request.session.pop(email_changes.PENDING, None)
                return render(request, "accounts/email_change_sent.html")
    return render(request, "accounts/email_change.html", {"form": form},
                  status=400 if request.method == "POST" else 200)


@never_cache
@require_safe
@sensitive_variables("token")
def open_link(request, token):
    if request.method == "GET":
        request.session.pop(email_changes.PENDING, None)
        digest = invitations.token_digest(token)
        if digest:
            request.session[email_changes.PENDING] = digest
    response = redirect("accounts:email_change_confirm")
    response["Referrer-Policy"] = "no-referrer"
    return response


@never_cache
@csrf_protect
@login_required(login_url="accounts:login")
@sensitive_post_parameters()
@require_http_methods(["GET", "HEAD", "POST"])
def confirm(request):
    user = mfa.current_account(request)
    if user is None:
        raise PermissionDenied
    response = step_up(request, user, "accounts:email_change_confirm")
    if response is not None:
        return response
    digest = request.session.get(email_changes.PENDING)
    change = email_changes.pending(user, digest)
    if change is None:
        return render(request, "accounts/email_change_invalid.html", status=400)
    form = PasswordForm(request.POST if request.method == "POST" else None)
    if request.method == "POST":
        response = limited(request, "email_confirm")
        if response is not None:
            return response
        if form.is_valid():
            try:
                email_changes.finish(request, digest, form.cleaned_data["password"])
            except ValidationError as error:
                form.add_error(None, error)
            else:
                logout(request)
                return redirect("accounts:email_change_complete")
    return render(request, "accounts/email_change_confirm.html", {"form": form, "new_email": change.new_email},
                  status=400 if request.method == "POST" else 200)


@never_cache
@require_safe
def complete(request):
    return render(request, "accounts/email_change_complete.html")
