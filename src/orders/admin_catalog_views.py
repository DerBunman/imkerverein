"""Authorized admin views for the collective-order catalog (#53-#57)."""
from urllib.parse import urlencode

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods, require_safe

from . import audit_history, selectors, services
from .admin_view_common import PAGE_SIZE, _require_global
from .forms import CatalogForm


def _kind_or_404(kind):
    if kind not in selectors.CATALOG_MODELS:
        raise Http404
    return kind


@never_cache
@require_safe
def catalog_list(request, kind):
    _require_global(request)
    _kind_or_404(kind)
    search = request.GET.get("q", "")[:120].strip()
    include_inactive = request.GET.get("inactive") == "1"
    rows = selectors.catalog_queryset(kind, search=search, include_inactive=include_inactive)
    page = Paginator(rows, PAGE_SIZE).get_page(request.GET.get("page"))
    query = urlencode({key: value for key, value in (("q", search), ("inactive", "1" if include_inactive else "")) if value})
    return render(request, "orders/catalog_list.html", {
        "kind": kind, "page": page, "search": search, "include_inactive": include_inactive,
        "query_params": query, "label": selectors.CATALOG_LABELS[kind],
        "singular": selectors.CATALOG_SINGULAR[kind],
    })


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def catalog_create(request, kind):
    _require_global(request)
    _kind_or_404(kind)
    form = CatalogForm(
        kind, request.POST if request.method == "POST" else None,
        initial={"is_active": True}, auto_id="catalog-form-%s",
    )
    if request.method == "POST" and form.is_valid():
        try:
            services.create_catalog(request, kind, {
                key: value for key, value in form.cleaned_data.items() if key != "expected"
            })
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, f"{selectors.CATALOG_SINGULAR[kind]} angelegt.")
            return redirect("orders_admin:catalog_list", kind=kind)
    return render(request, "orders/catalog_form.html", {
        "form": form, "kind": kind, "create": True,
        "singular": selectors.CATALOG_SINGULAR[kind],
    }, status=400 if request.method == "POST" else 200)


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def catalog_edit(request, kind, entity_id):
    _require_global(request)
    _kind_or_404(kind)
    model = selectors.CATALOG_MODELS[kind]
    obj = get_object_or_404(model, pk=entity_id)
    initial = {"expected": obj.revision}
    for field in selectors.CATALOG_FIELDS[kind]:
        value = getattr(obj, field)
        initial[field] = value.pk if hasattr(value, "pk") else value
    form = CatalogForm(
        kind, request.POST if request.method == "POST" else None,
        initial=initial, obj=obj, auto_id="catalog-form-%s",
    )
    if request.method == "POST" and form.is_valid():
        try:
            services.update_catalog(
                request, kind, obj.pk, form.cleaned_data["expected"],
                {key: value for key, value in form.cleaned_data.items() if key != "expected"},
            )
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, f"{selectors.CATALOG_SINGULAR[kind]} gespeichert.")
            return redirect("orders_admin:catalog_list", kind=kind)
    audit_page, audit = audit_history.paginated_entries(
        request, selectors.catalog_audit(kind, obj),
    )
    return render(request, "orders/catalog_form.html", {
        "form": form, "kind": kind, "create": False, "object": obj,
        "singular": selectors.CATALOG_SINGULAR[kind], "audit_page": audit_page, "audit": audit,
    }, status=400 if request.method == "POST" else 200)
