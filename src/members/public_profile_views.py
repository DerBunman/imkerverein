from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from website.media import MIMES

from . import public_profiles as service
from .public_profile_forms import PublicProfileForm, initial_values


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "HEAD", "POST"])
def settings(request):
    try:
        member = service.own_member(request)
    except PermissionDenied:
        if request.method == "POST":
            raise
        service.withdrawal_member(request)
        return render(request, "members/public_profile_withdraw_only.html")
    item = service.own_preference(member)
    initial = initial_values(item)
    colony_value = service.colony_label(member)
    if initial["colonies"] and initial["colonies"] != colony_value:
        # Keep the existing public snapshot until the next explicit save.
        initial["colonies"] = ""
    if request.method == "POST":
        form = PublicProfileForm(request.POST, request.FILES, initial=initial, colony_value=colony_value)
    else:
        form = PublicProfileForm(initial=initial, colony_value=colony_value)
    if request.method == "POST" and form.is_valid():
        try:
            service.save(request, form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Öffentliches Profil gespeichert.")
            return redirect("accounts:public_profile")
    return render(request, "members/public_profile_settings.html", {
        "form": form, "member": member, "preference": item,
        "public_profile": service.projection(item) if item else None,
        "member_name": member.display_name, "member_locality": member.locality,
        "hidden_legacy_image": bool(item and item.image_size and not item.fields.get("image")),
        "consent_active": bool(item and service.visible(timezone.localdate()).filter(pk=item.pk).exists()),
        "consent_history": item.events.order_by("-pk")[:10] if item else (),
    }, status=400 if request.method == "POST" else 200)


@never_cache
@csrf_protect
@require_POST
def withdraw(request):
    service.withdraw(request)
    messages.success(request, "Öffentliche Freigabe zurückgenommen.")
    return redirect("accounts:public_profile")


@never_cache
@require_safe
def directory(request):
    page = Paginator(service.visible(timezone.localdate()).order_by("pk"), 20).get_page(request.GET.get("page"))
    cards = [service.projection(item) for item in page]
    page.object_list = cards
    return render(request, "members/public_profile_directory.html", {"cards": cards, "page_obj": page})


@never_cache
@require_safe
def detail(request, key):
    item = get_object_or_404(service.visible(timezone.localdate()), pk=key)
    return render(request, "members/public_profile_detail.html", {"public_profile": service.projection(item)})


def image_response(item):
    if not service.projection(item)["has_image"]:
        raise Http404
    raw = bytes(item.image)
    if len(raw) != item.image_size:
        raise Http404
    response = HttpResponse(raw, content_type=MIMES[item.image_suffix])
    response["X-Content-Type-Options"] = "nosniff"
    return response


@never_cache
@require_safe
def image(request, key):
    item = get_object_or_404(service.visible(timezone.localdate()).defer(None), pk=key)
    return image_response(item)


@never_cache
@require_safe
def own_image(request):
    member = service.own_member(request)
    item = get_object_or_404(service.preferences().defer(None), member=member, consent_user_id=member.user_id)
    return image_response(item)
