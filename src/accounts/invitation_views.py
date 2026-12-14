from django.contrib.auth.forms import SetPasswordForm
from django.core.exceptions import ValidationError
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_http_methods, require_safe

from . import invitations
from .models import User
from .rate_limits import retry_after


@never_cache
@require_safe
@sensitive_variables("token")
def open_link(request, token):
    # A mail scanner or link preview must never consume the invitation. Do not
    # carry the URL token to the password form, redirects or permanent storage.
    if request.user.is_authenticated:
        return redirect("accounts:home")
    request.session.pop(invitations.PENDING, None)
    digest = invitations.token_digest(token)
    if invitations.usable(digest) is not None:
        request.session.cycle_key()
        request.session[invitations.PENDING] = digest
    return redirect("accounts:invitation_accept")


@never_cache
@csrf_protect
@sensitive_post_parameters("new_password1", "new_password2")
@require_http_methods(["GET", "POST"])
def accept(request):
    if request.user.is_authenticated:
        return redirect("accounts:home")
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
@require_safe
def complete(request):
    return render(request, "accounts/invitation_complete.html")
