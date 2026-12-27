"""Authorized admin views for collective-order aggregation and CSV export (#56-#57)."""
from urllib.parse import urlencode

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.http import HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST, require_safe

from . import access, export, selectors
from .models import Campaign


@never_cache
@require_safe
def aggregation(request):
    if not access.can_manage_any(request):
        raise PermissionDenied
    campaign_id = request.GET.get("campaign", "")[:36].strip()
    scope = access.scopes(request)
    campaign_choices = Campaign.objects.filter(access.scope_filter(scope)).order_by("title", "pk")[:200]
    error_message = ""
    status_code = 200
    try:
        projection = selectors.aggregation_rows(request, campaign_id=campaign_id)
    except ValidationError as error:
        error_message = " ".join(error.messages)
        status_code = 400
        projection = {"rows": [], "campaign": None, "campaigns": campaign_choices, "truncated": False}
    page = Paginator(projection["rows"], selectors.AGGREGATION_PAGE_SIZE).get_page(request.GET.get("page"))
    query = urlencode({"campaign": campaign_id} if campaign_id else {})
    return render(request, "orders/aggregation.html", {
        "page": page, "campaign": projection["campaign"], "campaign_choices": campaign_choices,
        "campaign_id": campaign_id, "query_params": query, "error_message": error_message,
    }, status=status_code)


@never_cache
@csrf_protect
@require_POST
def aggregation_export(request):
    campaign_id = request.POST.get("campaign", "")[:36].strip()
    try:
        content = export.aggregation_csv(request, campaign_id=campaign_id)
    except ValidationError as error:
        return render(request, "orders/export_error.html", {
            "message": " ".join(error.messages),
            "back_url": reverse("orders_admin:aggregation"),
        }, status=400)
    response = HttpResponse(content, content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="sammelbestellungen-mengen.csv"'
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response
