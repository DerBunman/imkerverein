"""Safe, one-use local continuation through login MFA; no authority is conveyed."""

from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme

RETURN_TO = "club_mfa_return_to"


def safe_destination(request, target):
    return (
        isinstance(target, str)
        and target.startswith("/")
        and not target.startswith("//")
        and url_has_allowed_host_and_scheme(
            target, allowed_hosts={request.get_host()}, require_https=request.is_secure(),
        )
    )


def remember_destination(request, target, *, replace=False):
    if (replace or RETURN_TO not in request.session) and safe_destination(request, target):
        request.session[RETURN_TO] = target


def consume_destination(request):
    target = request.session.pop(RETURN_TO, None)
    return target if safe_destination(request, target) else reverse("accounts:home")
