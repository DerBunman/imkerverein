"""Annual plan portal: versioned deadlines and explicit responsible roles."""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods, require_safe

from . import access, forms, projections, services
from .models import AnnualCycleAudit, AnnualCycleVersion

YEAR_LENGTH = 4
MIN_YEAR = 1900
MAX_YEAR = 9999


def _parse_year(raw):
    if raw in ("", None):
        return None, ""
    text = str(raw).strip()
    if len(text) != YEAR_LENGTH or not text.isascii() or not text.isdecimal():
        return None, "Bitte ein gültiges Jahr angeben."
    value = int(text)
    if not MIN_YEAR <= value <= MAX_YEAR:
        return None, "Bitte ein gültiges Jahr angeben."
    return value, ""


def _responsibility(roles, codes):
    query = Q(steps__responsible_role_id__in=roles or ())
    if codes:
        query |= Q(steps__responsible_code__in=codes)
    return query


def _responsible_scope(request):
    roles, codes = access.responsible_identity(request)
    if not roles and not codes:
        raise PermissionDenied
    if not AnnualCycleVersion.objects.filter(_responsibility(roles, codes)).exists():
        raise PermissionDenied
    return roles, codes


def _default_year(*, is_finance, roles, codes):
    if is_finance:
        latest = AnnualCycleVersion.objects.order_by("-year").values_list("year", flat=True).first()
        return latest or timezone.localdate().year
    year = AnnualCycleVersion.objects.filter(_responsibility(roles, codes)).order_by(
        "-year",
    ).values_list("year", flat=True).first()
    if year is None:
        raise PermissionDenied
    return year


def _index_context(request, *, year, finance, error="", options=None):
    options = options or {}
    roles = options.get("roles")
    codes = options.get("codes")
    include_finance = options.get("include_finance", True)
    version_id = options.get("version_id")
    version = projections.selected_version(year, version_id) if year else None
    granted = finance if isinstance(finance, (set, frozenset)) else access.finance_permissions(request)
    if version is None:
        steps = []
    elif include_finance:
        steps = projections.step_rows(version)
    else:
        steps = projections.step_rows(
            version, include_existing=False,
            steps=projections.scoped_steps(
                version, roles or frozenset(), codes or frozenset(),
            ),
        )
    versions = list(
        AnnualCycleVersion.objects.filter(year=year).select_related("created_by", "activated_by")
        .order_by("-version")[:25]
    ) if year and include_finance else []
    audits = list(
        AnnualCycleAudit.objects.filter(version__year=year).select_related("actor", "version")
        .order_by("-created_at", "-pk")[:25]
    ) if year and include_finance else []
    for event in audits:
        event.action_label = projections.AUDIT_ACTION_LABELS.get(event.action, event.action)
    if include_finance:
        years = list(
            AnnualCycleVersion.objects.values_list("year", flat=True).distinct()
            .order_by("-year")[:100]
        )
    else:
        years = list(
            AnnualCycleVersion.objects.filter(_responsibility(roles, codes)).values_list(
                "year", flat=True,
            ).distinct().order_by("-year")[:100]
        )
    if year and year not in years:
        years = [year, *years]
    can_manage = access.MANAGE in granted
    activation_form = options.get("activation_form") or (
        forms.ActivationForm() if can_manage else None
    )
    return {
        "year": year, "version": version, "steps": steps, "versions": versions,
        "audits": audits, "years": years, "error": error, "form": options.get("form"),
        "can_manage": can_manage, "show_finance": include_finance,
        "activation_form": activation_form,
        "current_year": timezone.localdate().year,
        "today": timezone.localdate(),
    }


def _resolve_version_selection(request, *, year, is_finance, responsible, version_id=None):
    roles, codes = responsible
    raw_version = request.GET.get("version")
    if raw_version not in ("", None):
        if not str(raw_version).isascii() or not str(raw_version).isdecimal():
            raise PermissionDenied
        version_id = int(raw_version)
        selected = projections.selected_version(year, version_id) if year else None
        if year is None or selected is None or selected.pk != version_id:
            raise PermissionDenied
        return version_id
    if year and not is_finance:
        accessible = projections.accessible_version(year, roles, codes)
        if accessible is None:
            raise PermissionDenied
        return accessible.pk
    return version_id


@never_cache
@require_safe
def index(request):
    finance = access.finance_permissions(request)
    is_finance = bool(finance)
    roles = codes = None
    if not is_finance:
        roles, codes = _responsible_scope(request)
    year, error = _parse_year(request.GET.get("jahr"))
    version_id = None
    if not error and year is None:
        if is_finance:
            year = _default_year(is_finance=True, roles=roles, codes=codes)
        else:
            year, version_id = projections.default_selection(roles, codes)
            if year is None:
                raise PermissionDenied
    if error:
        return render(request, "annualcycle/index.html", _index_context(
            request, year=None, finance=finance, error=error,
            options={"roles": roles, "codes": codes, "include_finance": is_finance},
        ), status=400)
    version_id = _resolve_version_selection(
        request, year=year, is_finance=is_finance, responsible=(roles, codes),
        version_id=version_id,
    )
    if not projections.can_view_year(
        request, year, finance=is_finance, version_id=version_id,
    ):
        raise PermissionDenied
    return render(request, "annualcycle/index.html", _index_context(
        request, year=year, finance=finance,
        options={
            "roles": roles, "codes": codes, "include_finance": is_finance,
            "version_id": version_id,
        },
    ))


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def create(request):
    _actor, finance = access.require_manage(request)
    if request.method == "GET":
        latest = AnnualCycleVersion.objects.order_by("-year").values_list("year", flat=True).first()
        initial_year = (
            (latest + 1) if latest and latest < forms.MAX_YEAR else timezone.localdate().year
        )
        form = forms.CreateVersionForm(initial={"year": initial_year})
    else:
        form = forms.CreateVersionForm(request.POST)
        if form.is_valid():
            try:
                version = services.create_version(
                    request, year=form.cleaned_data["year"],
                    reason=form.cleaned_data["reason"],
                    submission_id=form.cleaned_data["submission_id"],
                )
            except ValidationError as error:
                form.add_error(None, error)
            else:
                return redirect(
                    reverse("annualcycle:index")
                    + f"?jahr={version.year}&version={version.pk}",
                )
    return render(request, "annualcycle/form.html", {
        "form": form, "heading": "Jahresvorlage anlegen",
        "description": "Erstellt einen neuen bearbeitbaren Entwurf. Vorjahresfristen werden auf das Zieljahr "
                       "verschoben; nichts wird freigegeben, versendet oder automatisch aktiviert.",
        "back_url": reverse("annualcycle:index"), "mode": "create",
    }, status=400 if request.method == "POST" else 200)


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def edit(request, version_id):
    _actor, finance = access.require_manage(request)
    version = get_object_or_404(AnnualCycleVersion, pk=version_id)
    if version.state != AnnualCycleVersion.State.DRAFT:
        return render(request, "annualcycle/index.html", _index_context(
            request, year=version.year, finance=finance,
            error="Nur Entwürfe können bearbeitet werden. Bitte lege eine neue Version an.",
            options={"version_id": version.pk},
        ), status=400)
    form = forms.PlanEditForm(
        request.POST if request.method == "POST" else None, version=version,
    )
    if request.method == "POST" and form.is_valid():
        try:
            services.update_version(
                request, version, payloads=form.step_payloads(),
                reason=form.cleaned_data["reason"],
            )
        except ValidationError as error:
            form.add_error(None, error)
        else:
            return redirect(
                reverse("annualcycle:index")
                + f"?jahr={version.year}&version={version.pk}",
            )
    return render(request, "annualcycle/form.html", {
        "form": form, "version": version, "heading": f"Jahresvorlage {version.year} bearbeiten",
        "description": "Fristen und Verantwortliche konfigurieren. Es werden keine Fachprozesse freigegeben, "
                       "keine E-Mails versendet und keine Aufgaben doppelt angelegt.",
        "back_url": reverse("annualcycle:index") + f"?jahr={version.year}",
        "rows": forms.step_rows_for_template(form), "mode": "edit",
    }, status=400 if request.method == "POST" else 200)


@never_cache
@csrf_protect
@require_http_methods(["POST"])
def activate(request, version_id):
    _actor, finance = access.require_manage(request)
    version = get_object_or_404(AnnualCycleVersion, pk=version_id)
    form = forms.ActivationForm(request.POST)
    if not form.is_valid():
        return render(request, "annualcycle/index.html", _index_context(
            request, year=version.year, finance=finance,
            error="Bitte einen Grund für die Aktivierung angeben.",
            options={"activation_form": form, "version_id": version.pk},
        ), status=400)
    try:
        services.activate_version(
            request, version, reason=form.cleaned_data["reason"],
        )
    except ValidationError as error:
        return render(request, "annualcycle/index.html", _index_context(
            request, year=version.year, finance=finance,
            error=" ".join(error.messages),
            options={"version_id": version.pk},
        ), status=400)
    return redirect(
        reverse("annualcycle:index") + f"?jahr={version.year}&version={version.pk}",
    )
