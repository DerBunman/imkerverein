"""Authorized equipment CSV export views."""
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods

from . import export


def _export_error(request, message):
    return render(request, "equipment/export_error.html", {
        "message": message, "back_url": reverse("equipment_admin:index"),
    }, status=400)


@never_cache
@csrf_protect
@require_http_methods(["POST"])
def inventory_export(request):
    try:
        content = export.inventory_csv(
            request, search=request.POST.get("q", "").strip()[:120],
            status=request.POST.get("status", "").strip(),
        )
    except ValidationError as error:
        return _export_error(request, " ".join(error.messages))
    response = HttpResponse(content, content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="geraeteinventar.csv"'
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response


@never_cache
@csrf_protect
@require_http_methods(["POST"])
def loans_export(request):
    try:
        content = export.loans_csv(
            request, search=request.POST.get("q", "").strip()[:120],
            status=request.POST.get("status", "").strip(),
        )
    except ValidationError as error:
        return _export_error(request, " ".join(error.messages))
    response = HttpResponse(content, content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="ausleihen.csv"'
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response
