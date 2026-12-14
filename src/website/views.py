from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST, require_safe

from .context import PREVIEW_KEY, local_preview_enabled
from .theme import PRESETS

# Code-owned SVG placeholder; not the club's approved logo.
FAVICON = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
<path fill="#294638" d="M16 4h32l16 28-16 28H16L0 32z"/>
<path fill="#e5ac36" d="M25 20h5v24h-5zM34 20h5v24h-5z"/></svg>"""


@never_cache
@require_safe
def home(request):
    return render(request, "website/home.html")


@never_cache
@csrf_protect
@require_POST
def preview(request):
    if not local_preview_enabled():
        raise PermissionDenied
    preset = request.POST.get("preset")
    target = request.POST.get("return_to")
    if preset not in PRESETS or target not in ("public", "account"):
        return HttpResponse("Ungültige Designauswahl.", status=400)
    request.session[PREVIEW_KEY] = preset
    return redirect("accounts:home" if target == "account" else "website:home")


@require_safe
def favicon(request):
    return HttpResponse(FAVICON, content_type="image/svg+xml")
