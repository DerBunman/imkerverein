from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods, require_safe

from . import access, approval, catalog, forms, presentation
from .models import FeeAudit, FeeSchedule


def paginate(request, rows):
    return Paginator(rows, presentation.PAGE_SIZE).get_page(request.GET.get("page"))


def filter_query(request, key="page"):
    query = request.GET.copy()
    query.pop(key, None)
    return query.urlencode()


def domain_error(form, error):
    form.add_error(None, ValidationError(error.messages))


@never_cache
@require_safe
def index(request):
    granted = access.require_permissions(request, *access.READ_CODES)
    page = paginate(request, FeeSchedule.objects.order_by("-year", "-version"))
    return render(request, "fees/index.html", {"page": page, "can_manage": access.MANAGE in granted})


def form_page(request, form, context):
    return render(request, "fees/form.html", {"form": form, **context},
                  status=400 if request.method == "POST" else 200)


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def schedule_create(request, schedule_id=None):
    access.require_permissions(request, access.MANAGE)
    original = get_object_or_404(FeeSchedule, pk=schedule_id) if schedule_id else None
    form = forms.ScheduleCreateForm(
        request.POST if request.method == "POST" else None,
        initial={"year": min(original.year + 1, 9999)} if original else {},
    )
    if request.method == "POST" and form.is_valid():
        try:
            schedule = catalog.create_schedule(
                request, form.cleaned_data["year"], copy_from=schedule_id, reason=form.cleaned_data["reason"],
            )
        except ValidationError as error:
            domain_error(form, error)
        else:
            return redirect("fees:detail", schedule_id=schedule.pk)
    return form_page(request, form, {
        "title": "Jahrestarif kopieren" if original else "Jahrestarif anlegen",
        "back_url": reverse("fees:detail", args=[schedule_id]) if original else reverse("fees:index"),
        "description": (
            f"Vorlage {original.year}, Version {original.version}. Beträge werden kopiert, "
            "Stichtage, Fälligkeit, Beschluss und Freigabe müssen neu geprüft werden."
        ) if original else "Ein neuer, nicht freigegebener Entwurf.",
    })


def rate_page(request, schedule):
    search = request.GET.get("q", "")[:120].strip()
    page = paginate(request, presentation.rate_rows(schedule, search))
    rows = [{
        "rate": rate, "annual": presentation.rate_amount(rate, "annual"),
        "colony": presentation.rate_amount(rate, "per_colony"),
    } for rate in page]
    return {"rate_page": page, "rows": rows, "search": search, "filter_query": filter_query(request)}


def schedule_context(request, schedule, granted):
    audit_page, audit = presentation.audit_page(
        request, presentation.schedule_audit(schedule), f"{schedule.year} / Version {schedule.version}",
    )
    errors = approval.approval_errors(schedule) if schedule.approved_at is None else []
    return {
        "schedule": schedule, "can_manage": access.MANAGE in granted,
        "can_approve": access.APPROVE in granted, "errors": errors[:50], "error_count": len(errors),
        "audit_page": audit_page, "audit": audit, "audit_query": filter_query(request, "audit_page"),
        **rate_page(request, schedule),
    }


@never_cache
@require_safe
def schedule_detail(request, schedule_id):
    granted = access.require_permissions(request, *access.READ_CODES)
    schedule = get_object_or_404(FeeSchedule, pk=schedule_id)
    return render(request, "fees/detail.html", {
        **schedule_context(request, schedule, granted),
        "approval_form": forms.ApprovalForm(initial={"expected": schedule.generation}),
    })


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def schedule_edit(request, schedule_id):
    access.require_permissions(request, access.MANAGE)
    schedule = get_object_or_404(FeeSchedule, pk=schedule_id)
    if schedule.approved_at is not None:
        raise PermissionDenied
    form = forms.ScheduleForm(
        request.POST if request.method == "POST" else None,
        initial=forms.initial_for(schedule, catalog.SCHEDULE_FIELDS),
    )
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            catalog.save_schedule(request, schedule.pk, data["expected"],
                                  {key: data[key] for key in catalog.SCHEDULE_FIELDS}, reason=data["reason"])
        except ValidationError as error:
            domain_error(form, error)
        else:
            return redirect("fees:detail", schedule_id=schedule.pk)
    return form_page(request, form, {
        "title": f"Jahrestarif {schedule.year} – Rahmendaten",
        "back_url": reverse("fees:detail", args=[schedule.pk]),
    })


@never_cache
@csrf_protect
@require_http_methods(["POST"])
def schedule_approve(request, schedule_id):
    granted = access.require_permissions(request, access.APPROVE)
    schedule = get_object_or_404(FeeSchedule, pk=schedule_id)
    form = forms.ApprovalForm(request.POST)
    if form.is_valid():
        try:
            approval.approve_schedule(request, schedule.pk, form.cleaned_data["expected"],
                                      reason=form.cleaned_data["reason"])
        except ValidationError as error:
            domain_error(form, error)
        else:
            return redirect("fees:detail", schedule_id=schedule.pk)
    return render(request, "fees/detail.html", {
        **schedule_context(request, schedule, granted), "approval_form": form,
    }, status=400)


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def rate_edit(request, schedule_id, rate_id=None):
    access.require_permissions(request, access.MANAGE)
    schedule = get_object_or_404(FeeSchedule, pk=schedule_id)
    if schedule.approved_at is not None:
        raise PermissionDenied
    rate = get_object_or_404(schedule.rates, pk=rate_id) if rate_id else None
    form = forms.RateForm(
        request.POST if request.method == "POST" else None, rate=rate,
        initial=forms.rate_initial(schedule, rate),
    )
    if request.method == "POST" and form.is_valid():
        try:
            catalog.save_rate(request, schedule.pk, form.cleaned_data["expected"], form.rate_data(),
                              key=rate_id, reason=form.cleaned_data["reason"])
        except ValidationError as error:
            domain_error(form, error)
        else:
            return redirect("fees:detail", schedule_id=schedule.pk)
    return form_page(request, form, {
        "title": "Tarifposition bearbeiten" if rate else "Tarifposition anlegen",
        "back_url": reverse("fees:detail", args=[schedule.pk]),
        "description": "Nur Beträge passend zur Berechnungsbasis eintragen. Genau einen Geltungsbereich auswählen.",
    })


def catalog_model(kind):
    if kind not in catalog.CATALOG_MODELS:
        raise Http404
    return catalog.CATALOG_MODELS[kind]


@never_cache
@require_safe
def catalog_list(request, kind):
    granted = access.require_permissions(request, *access.READ_CODES)
    catalog_model(kind)
    search = request.GET.get("q", "")[:120].strip()
    page = paginate(request, presentation.catalog_rows(kind, search))
    return render(request, "fees/catalog.html", {
        "kind": kind, "labels": presentation.CATALOG_LABELS, "page": page,
        "title": presentation.CATALOG_LABELS[kind], "search": search, "filter_query": filter_query(request),
        "can_manage": access.MANAGE in granted,
    })


def catalog_edit_context(request, kind, obj):
    label = presentation.CATALOG_LABELS[kind]
    context = {"title": f"{label} – {'bearbeiten' if obj else 'anlegen'}",
               "back_url": reverse("fees:catalog", args=[kind])}
    if obj is not None:
        events = FeeAudit.objects.filter(target_kind=kind, target_id=obj.pk)
        page, audit = presentation.audit_page(request, events, obj.name)
        context.update({"audit_page": page, "audit": audit})
    return context


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def catalog_edit(request, kind, key=None):
    access.require_permissions(request, access.MANAGE)
    model, fields = catalog_model(kind)
    obj = get_object_or_404(model, pk=key) if key else None
    form = forms.CatalogForm(
        kind, request.POST if request.method == "POST" else None, obj=obj,
        initial=forms.initial_for(obj, fields),
    )
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            catalog.save_catalog(request, kind, {field: data[field] for field in fields},
                                 key=key, expected=data["expected"], reason=data["reason"])
        except ValidationError as error:
            domain_error(form, error)
        else:
            return redirect("fees:catalog", kind=kind)
    return form_page(request, form, catalog_edit_context(request, kind, obj))


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def preview(request, schedule_id):
    access.require_permissions(request, *access.READ_CODES)
    schedule = get_object_or_404(FeeSchedule, pk=schedule_id)
    form = forms.PreviewForm(schedule, request.POST if request.method == "POST" else None)
    result = None
    if request.method == "POST" and form.is_valid():
        try:
            result = presentation.simulate(schedule, form.cleaned_data)
        except ValidationError as error:
            domain_error(form, error)
    return render(request, "fees/preview.html", {"schedule": schedule, "form": form, "result": result},
                  status=400 if request.method == "POST" and result is None else 200)
