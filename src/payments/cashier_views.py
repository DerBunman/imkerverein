"""Cashier dashboard (#66) and complete finance export (#67) HTTP views."""
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods, require_safe

from cashbook import access as cashbook_access

from . import access, dashboard
from . import finance_export as export_service


@never_cache
@require_safe
def cashier_dashboard(request):
    access.require(request)
    data = dashboard.build(request.GET.get("jahr", "")[:4].strip())
    data["can_export"] = cashbook_access.can_export(request)
    return render(request, "payments/dashboard.html", data, status=400 if data["error"] else 200)


def _export_response(result):
    mime = ("text/csv; charset=utf-8" if result.file_format == "csv"
            else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response = HttpResponse(result.content, content_type=mime)
    response["Content-Disposition"] = f'attachment; filename="{result.filename}"'
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "no-store"
    return response


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "POST"])
def finance_export(request):
    initial = {"file_format": "csv"}
    if request.method == "GET":
        cashbook_access.require_export_actor(request)
        for key in ("year", "from_date", "to_date", "account"):
            value = request.GET.get(key, "")
            if value:
                initial[key] = value
        if "year" not in initial and request.GET.get("jahr"):
            initial["year"] = request.GET["jahr"]
        form = export_service.FinanceExportForm(initial=initial)
    else:
        actor = cashbook_access.require_export_actor(request)
        form = export_service.FinanceExportForm(request.POST)
        if form.is_valid():
            try:
                result = export_service.build_export(actor, form.cleaned_data)
            except ValidationError as error:
                form.add_error(None, error)
            else:
                return _export_response(result)
    return render(request, "payments/finance_export.html", {
        "form": form,
        "account_overflow": getattr(form, "account_overflow", False),
    }, status=400 if request.method == "POST" else 200)
