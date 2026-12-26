"""Redirect stale browser sessions on protected pages to the login form."""
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.views import redirect_to_login
from django.urls import reverse

EXPIRED_MESSAGE = "Deine Sitzung ist abgelaufen. Bitte melde dich erneut an."
PROTECTED_PREFIXES = ("/konto/", "/verwaltung/")
AUTH_PREFIXES = (
    "/konto/anmelden/",
    "/konto/abmelden/",
    "/konto/einladung/",
    "/konto/passwort-vergessen/",
    "/konto/passwort-zuruecksetzen/",
    "/konto/passwort-geaendert/",
)


class ExpiredSessionRedirectMiddleware:
    """Only a browser presenting an expired session cookie gets the login notice."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if (
            request.method in {"GET", "HEAD"}
            and not request.user.is_authenticated
            and not request.session.get("_auth_user_id")
            and settings.SESSION_COOKIE_NAME in request.COOKIES
            and request.path.startswith(PROTECTED_PREFIXES)
            and not request.path.startswith(AUTH_PREFIXES)
        ):
            messages.info(request, EXPIRED_MESSAGE)
            return redirect_to_login(request.get_full_path(), login_url=reverse("accounts:login"))
        return self.get_response(request)
