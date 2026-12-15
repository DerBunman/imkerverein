from django.contrib.auth import logout
from django.contrib.auth.forms import SetPasswordForm
from django.core.exceptions import ValidationError
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from . import invitations
from .models import User
from .rate_limits import retry_after


@never_cache
@require_safe
@sensitive_variables("token")
def open_link(request, token):
    # A mail scanner or link preview must never consume the invitation. Do not
    # carry the URL token to the password form, redirects or permanent storage.
    if request.method == "GET":
        request.session.pop(invitations.PENDING, None)
        digest = invitations.token_digest(token)
        if invitations.usable(digest) is not None:
            request.session.cycle_key()
            request.session[invitations.PENDING] = digest
    response = redirect("accounts:invitation_accept")
    response["Referrer-Policy"] = "no-referrer"
    return response


@never_cache
@csrf_protect
@sensitive_post_parameters("new_password1", "new_password2")
@require_http_methods(["GET", "POST"])
def accept(request):
    if request.user.is_authenticated:
        if invitations.usable(request.session.get(invitations.PENDING)) is None:
            request.session.pop(invitations.PENDING, None)
            return render(request, "accounts/invitation_invalid.html", status=200)
        return render(request, "accounts/invitation_switch.html", status=409 if request.method == "POST" else 200)
    if request.method == "POST":
        wait = retry_after(request, "invite")
        if wait:
            response = render(request, "accounts/rate_limited.html", status=429)
            response["Retry-After"] = str(wait)
            return response
    digest = request.session.get(invitations.PENDING)
    invitation = invitations.usable(digest)
    if invitation is None:
        request.session.pop(invitations.PENDING, None)
        return render(request, "accounts/invitation_invalid.html", status=200)
    form = SetPasswordForm(
        User(email=invitation.email),
        data=request.POST if request.method == "POST" else None,
    )
    if request.method == "POST" and form.is_valid():
        try:
            invitations.accept(digest, form.cleaned_data["new_password1"])
        except invitations.InvitationUnavailable:
            request.session.pop(invitations.PENDING, None)
            return render(request, "accounts/invitation_invalid.html", status=200)
        except ValidationError as error:
            form.add_error("new_password2", error)
        else:
            request.session.flush()
            return redirect("accounts:invitation_complete")
    return render(request, "accounts/invitation_accept.html", {"form": form})

@never_cache
@csrf_protect
@require_POST
@sensitive_variables("digest")
def switch_account(request):
    digest = request.session.get(invitations.PENDING)
    if not request.user.is_authenticated or invitations.usable(digest) is None:
        request.session.pop(invitations.PENDING, None)
        return redirect("accounts:invitation_accept")
    # Explicit user action only; flush every old authentication/MFA/session fact.
    # Preserve only the server-side digest in the fresh anonymous session.
    logout(request)
    request.session[invitations.PENDING] = digest
    return redirect("accounts:invitation_accept")


@never_cache
@require_safe
def complete(request):
    return render(request, "accounts/invitation_complete.html")
