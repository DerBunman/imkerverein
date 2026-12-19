"""Own-account notification preferences under /konto/."""
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods

from accounts import mfa, portal_redirect

from . import preferences
from .forms import NotificationPreferenceForm


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def preferences_page(request):
    user = mfa.current_account(request)
    if user is None:
        return redirect("accounts:login")
    if mfa.requires_mfa(user) and not mfa.verified_for(request, user):
        portal_redirect.remember_destination(request, request.get_full_path())
        return redirect("accounts:mfa_challenge" if mfa.has_device(user) else "accounts:mfa_setup")
    snapshot = preferences.current(user)
    form = NotificationPreferenceForm(
        request.POST if request.method == "POST" else None,
        initial={
            "expected": snapshot["revision"],
            "events_enabled": snapshot["events"],
            "news_enabled": snapshot["news"],
            "circulars_enabled": snapshot["circulars"],
        },
        auto_id="notification_%s",
    )
    if request.method == "POST" and form.is_valid():
        try:
            preferences.save(request, **form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Benachrichtigungseinstellungen gespeichert.")
            return redirect("accounts:notifications")
    snapshot = preferences.current(user)
    return render(request, "notifications/preferences.html", {
        "form": form,
        "mandatory_groups": preferences.MANDATORY_GROUPS,
        "optional_labels": preferences.CATEGORY_LABELS,
        "history": preferences.history(user),
        "preference_revision": snapshot["revision"],
        "channel_available": preferences.channel_available(user),
    }, status=400 if request.method == "POST" else 200)
