"""Own-account notification preferences under /konto/."""
from urllib.parse import urlencode

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods

from accounts import mfa, portal_redirect, role_admin

from . import inbox, preferences
from .forms import NotificationPreferenceForm

CENTER_PAGE_SIZE = 25
CENTER_PAGE_LIMIT = 10000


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


def _center_page_number(raw):
    try:
        page = int(raw)
    except (TypeError, ValueError):
        return 1
    return min(max(page, 1), CENTER_PAGE_LIMIT)


def _apply_center_action(request, action):
    with transaction.atomic():
        role_admin.lock_control()
        actor = preferences.editable_user(request, lock=True)
        if action == "mark_read":
            row = inbox.mark_read(
                actor, request.POST.get("notification_id"), request=request,
            )
            if row is None:
                raise Http404
            messages.success(request, "Benachrichtigung als gelesen markiert.")
            return
        inbox.mark_all_read(actor, request=request)
        messages.success(request, "Alle Benachrichtigungen als gelesen markiert.")


def _center_status(raw):
    return "unread" if raw == "unread" else ""


def _center_redirect_target(*, status, page):
    params = {}
    if status == "unread":
        params["status"] = "unread"
    if page > 1:
        params["page"] = page
    target = reverse("accounts:notification_center")
    return f"{target}?{urlencode(params)}" if params else target


def _center_post(request):
    action = request.POST.get("action")
    if action not in {"mark_read", "mark_all_read"}:
        return HttpResponseBadRequest("Ungültige Aktion.")
    page = _center_page_number(request.POST.get("page", "1"))
    status = _center_status(request.POST.get("status"))
    _apply_center_action(request, action)
    return redirect(_center_redirect_target(status=status, page=page))


def _center_list(request, user):
    status = _center_status(request.GET.get("status"))
    base_rows = inbox.center_queryset(request, user)
    rows = base_rows.filter(read_at__isnull=True) if status == "unread" else base_rows
    page = Paginator(rows.order_by("-created_at", "-pk"), CENTER_PAGE_SIZE).get_page(
        request.GET.get("page"),
    )
    items = list(page.object_list)
    for row in items:
        inbox.decorate(row)
    urls = inbox.resolve_target_urls(request, items)
    for row in items:
        row.target_url = urls.get((row.target_kind, row.target_id))
    return render(request, "notifications/center.html", {
        "page_obj": page,
        "items": items,
        "status": status,
        "query_params": urlencode({"status": "unread"}) if status == "unread" else "",
        "unread_count": base_rows.filter(read_at__isnull=True).count(),
    })


@never_cache
@csrf_protect
@require_http_methods(["GET", "HEAD", "POST"])
def center_page(request):
    user = mfa.current_account(request)
    if user is None:
        return redirect("accounts:login")
    if mfa.requires_mfa(user) and not mfa.verified_for(request, user):
        portal_redirect.remember_destination(request, request.get_full_path())
        return redirect("accounts:mfa_challenge" if mfa.has_device(user) else "accounts:mfa_setup")
    if request.method == "POST":
        return _center_post(request)
    return _center_list(request, user)
