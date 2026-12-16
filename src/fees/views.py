from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods, require_safe

from members import type_admin

from . import access, approval, catalog, forms, matrix, matrix_forms, presentation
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
def schedule_create(request, schedule_id=None, *, new_version=False):
    access.require_permissions(request, access.MANAGE)
    original = get_object_or_404(FeeSchedule, pk=schedule_id) if schedule_id else None
    if new_version and (original is None or original.approved_at is None or not original.matrix_mode):
        raise PermissionDenied
    data = request.POST if request.method == "POST" else None
    if new_version:
        form = forms.ReasonForm(data)
    else:
        form = forms.ScheduleCreateForm(
            data, initial={"year": min(original.year + 1, 9999)} if original else {},
        )
    if request.method == "POST" and form.is_valid():
        year = original.year if new_version else form.cleaned_data["year"]
        if original and not new_version and year == original.year:
            form.add_error("year", "Zum Kopieren bitte ein anderes Beitragsjahr wählen.")
        else:
            try:
                schedule = catalog.create_schedule(
                    request, year, copy_from=schedule_id, reason=form.cleaned_data["reason"],
                )
            except ValidationError as error:
                domain_error(form, error)
            else:
                return redirect("fees:detail", schedule_id=schedule.pk)
    if new_version:
        title = f"Neue Tarifversion für {original.year}"
        description = (
            f"Vorlage Version {original.version}. Ein neuer Entwurf für dasselbe Beitragsjahr. "
            "Beträge werden kopiert; Stichtage, Fälligkeit, Beschluss und Freigabe müssen neu geprüft werden. "
            "Der freigegebene Stand bleibt unverändert."
        )
    elif original:
        title = "Jahrestarif kopieren"
        description = (
            f"Vorlage {original.year}, Version {original.version}. Beträge werden kopiert, "
            "Stichtage, Fälligkeit, Beschluss und Freigabe müssen neu geprüft werden."
        )
    else:
        title = "Jahrestarif anlegen"
        description = "Ein neuer, nicht freigegebener Entwurf."
    return form_page(request, form, {
        "title": title,
        "back_url": reverse("fees:detail", args=[schedule_id]) if original else reverse("fees:index"),
        "description": description,
    })


def rate_page(request, schedule):
    search = request.GET.get("q", "")[:120].strip()
    page = paginate(request, presentation.rate_rows(schedule, search))
    rows = [{
        "rate": rate, "annual": presentation.rate_amount(rate, "annual"),
        "colony": presentation.rate_amount(rate, "per_colony"),
    } for rate in page]
    return {"rate_page": page, "rows": rows, "search": search, "filter_query": filter_query(request)}


def approval_error_details(request, issues):
    details = []
    scopes = {}
    if any(issue.type_key for issue in issues):
        scopes = (type_admin.render_scopes(request) if request.method in {"GET", "HEAD"}
                  else type_admin.scopes_many(request, type_admin.MANAGE))
    for issue in issues:
        key = issue.type_key
        can_open = key and any(scope is None or key in scope for scope in scopes.values())
        details.append({
            "message": issue.message,
            "url": reverse("members:type_detail", args=[key]) if can_open else "",
            "needs_type_permission": bool(key and not can_open),
        })
    return details


def schedule_context(request, schedule, granted):
    audit_page, audit = presentation.audit_page(
        request, presentation.schedule_audit(schedule), f"{schedule.year} / Version {schedule.version}",
    )
    issues = approval.approval_issues(schedule) if schedule.approved_at is None else []
    return {
        "schedule": schedule, "can_manage": access.MANAGE in granted,
        "can_approve": access.APPROVE in granted, "errors": [issue.message for issue in issues[:50]],
        "error_details": approval_error_details(request, issues[:50]), "error_count": len(issues),
        "audit_page": audit_page, "audit": audit, "audit_query": filter_query(request, "audit_page"),
        **(rate_page(request, schedule) if not schedule.matrix_mode else {}),
    }


def matrix_context(request, schedule, bound=None):
    try:
        projection = matrix.project(schedule, request.GET.get("page"))
    except ValidationError as error:
        return {"matrix_error": error.messages}
    form = bound or matrix_forms.MatrixForm(projection, schedule)
    return {"matrix": form.projection, "matrix_form": form,
            "matrix_query": filter_query(request)}


def detail_response(request, schedule, granted, *, approval_form=None, bound=None, status=200):
    context = schedule_context(request, schedule, granted)
    context["approval_form"] = approval_form or forms.ApprovalForm(initial={"expected": schedule.generation})
    if schedule.matrix_mode:
        context.update(matrix_context(request, schedule, bound))
    template = "fees/detail.html" if schedule.matrix_mode else "fees/legacy_detail.html"
    return render(request, template, context, status=status)


@never_cache
@csrf_protect
@require_http_methods(["GET", "HEAD", "POST"])
def schedule_detail(request, schedule_id):
    granted = access.require_permissions(request, *access.READ_CODES)
    schedule = get_object_or_404(FeeSchedule, pk=schedule_id)
    if request.method != "POST":
        return detail_response(request, schedule, granted)
    if access.MANAGE not in granted or schedule.approved_at or not schedule.matrix_mode:
        raise PermissionDenied
    try:
        projection = matrix.project(schedule, request.GET.get("page"))
    except ValidationError:
        return detail_response(request, schedule, granted, status=400)
    form = matrix_forms.MatrixForm(projection, schedule, request.POST)
    if form.is_valid():
        try:
            matrix.save_matrix(request, schedule.pk, form.cleaned_data["expected"],
                               projection["page"].number, form.cleaned_data)
        except ValidationError as error:
            domain_error(form, error)
        else:
            return redirect(request.path + ("?" + request.GET.urlencode() if request.GET else ""))
    return detail_response(request, schedule, granted, bound=form, status=400)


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
    return detail_response(request, schedule, granted, approval_form=form, status=400)


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def rate_edit(request, schedule_id, rate_id=None):
    access.require_permissions(request, access.MANAGE)
    schedule = get_object_or_404(FeeSchedule, pk=schedule_id)
    if schedule.approved_at is not None or not schedule.matrix_mode:
        raise PermissionDenied
    if rate_id:
        get_object_or_404(matrix.matrix_rates(schedule), pk=rate_id)
    if request.method == "POST":
        raise PermissionDenied
    return redirect("fees:detail", schedule_id=schedule.pk)


def catalog_model(kind):
    if kind not in presentation.CATALOG_LABELS:
        raise Http404
    return catalog.CATALOG_MODELS[kind]


@never_cache
@require_safe
def catalog_list(request, kind):
    granted = access.require_permissions(request, *access.READ_CODES)
    catalog_model(kind)
    search = request.GET.get("q", "")[:120].strip()
    include_inactive = request.GET.get("inactive") == "1"
    page = paginate(request, presentation.catalog_rows(kind, search, include_inactive=include_inactive))
    return render(request, "fees/catalog.html", {
        "kind": kind, "labels": presentation.CATALOG_LABELS, "page": page,
        "include_inactive": include_inactive,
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
            catalog.save_catalog(request, kind, {field: ("type" if field == "scope" else data[field]) for field in fields},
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
    valid = form.is_valid()
    state = presentation.preview_state(schedule, getattr(form, "cleaned_data", {}), valid=valid)
    if error := state.pop("error", None):
        domain_error(form, error)
    live_preview = request.method == "POST" and request.headers.get("X-Fee-Preview") == "1"
    template = "fees/preview_result.html" if live_preview else "fees/preview.html"
    response = render(request, template, {
        "schedule": schedule, "form": form, "live_preview": live_preview, **state,
    }, status=400 if request.method == "POST" and state["result"] is None else 200)
    if live_preview:
        response["X-Fee-Preview"] = "1"
    return response
