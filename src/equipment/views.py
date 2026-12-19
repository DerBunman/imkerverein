"""Equipment views: member self-service and steward administration (#78)."""
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods

from members import member_admin

from . import access, audit_history, selectors, services
from .forms import (
    AssetForm,
    AssetStatusForm,
    DecisionReasonForm,
    ExtensionDecisionForm,
    ExtensionForm,
    InventoryCommunicationForm,
    ManualNoticeForm,
    OfflineRequestForm,
    RequestForm,
    RevisionForm,
    TypeForm,
)

PAGE_SIZE = selectors.PAGE_SIZE
SEARCH_MIN_LENGTH = 2


def _member_or_deny(request):
    if not access.actor(request):
        raise PermissionDenied
    member = access.current_member(request)
    if member is None:
        raise PermissionDenied
    return member


# --- Member area --------------------------------------------------------------


@never_cache
@require_http_methods(["GET"])
def catalog(request):
    projection = selectors.catalog_projection(request)
    return render(request, "equipment/catalog.html", projection)


@never_cache
@require_http_methods(["GET"])
def inventory_changes(request):
    page = Paginator(selectors.published_changes(request), PAGE_SIZE).get_page(request.GET.get("page"))
    return render(request, "equipment/changes.html", {"page": page})


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def inventory_communications(request):
    rows = selectors.pending_inventory_changes(request)
    form = InventoryCommunicationForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        try:
            services.record_inventory_communication(request, **form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Mitteilung zum Gerätebestand dokumentiert.")
            return redirect("equipment_admin:inventory_communications")
    page = Paginator(rows.values(
        "pk", "action", "created_at", "details__type_name", "details__inventory_number",
        "details__changes__status__after",
    ), PAGE_SIZE).get_page(request.GET.get("page"))
    return render(request, "equipment/changes.html", {"page": page, "admin": True, "form": form},
                  status=400 if request.method == "POST" else 200)


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def asset_detail(request, asset_id):
    projection = selectors.catalog_access(request)
    asset = get_object_or_404(selectors.catalog_assets(), pk=asset_id)
    blocked = selectors.blocked_intervals().filter(asset=asset).values_list("starts_at", "ends_at")
    form = RequestForm(request.POST if request.method == "POST" else None,
                       initial={"asset": asset_id})
    if request.method == "POST" and form.is_valid():
        if form.cleaned_data["asset"] != asset_id:
            raise PermissionDenied
        try:
            services.request_reservation(
                request, asset_id=asset_id,
                starts_at=form.cleaned_data["starts_at"], ends_at=form.cleaned_data["ends_at"],
            )
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Deine Reservierungsanfrage wurde gespeichert.")
            return redirect("equipment:my_reservations")
    return render(request, "equipment/member_asset.html", {
        **projection, "asset": asset, "form": form,
        "blocked": Paginator(blocked, PAGE_SIZE).get_page(request.GET.get("page")),
        "max_days": selectors.effective_max_loan_days(asset),
    }, status=400 if request.method == "POST" else 200)


@never_cache
@require_http_methods(["GET"])
def my_reservations(request):
    _member_or_deny(request)
    rows = selectors.own_reservations(request)
    page = Paginator(rows, PAGE_SIZE).get_page(request.GET.get("page"))
    return render(request, "equipment/my_reservations.html", {"page": page})


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def reservation_detail(request, reservation_id):
    reservation = selectors.own_reservation(request, reservation_id)
    error_message = ""
    extension_form = ExtensionForm(request.POST if request.method == "POST"
                                   and request.POST.get("action") == "extend" else None,
                                   initial={"expected": reservation.revision})
    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "cancel":
                revision = RevisionForm(request.POST)
                if request.POST.get("confirm") != "yes" or not revision.is_valid():
                    raise ValidationError("Bitte die Stornierung ausdrücklich bestätigen.")
                services.cancel_own_reservation(request, reservation.pk, **revision.cleaned_data)
            elif action == "extend":
                if not extension_form.is_valid():
                    raise ValidationError("Bitte die Verlängerung prüfen.")
                services.request_extension(
                    request, reservation.pk, proposed_end=extension_form.cleaned_data["proposed_end"],
                    expected=extension_form.cleaned_data["expected"],
                )
            else:
                raise PermissionDenied
        except ValidationError as error:
            error_message = " ".join(error.messages)
        else:
            messages.success(request, {
                "cancel": "Deine Reservierung wurde storniert.",
                "extend": "Deine Verlängerungsanfrage wurde gespeichert.",
            }[action])
            return redirect("equipment:reservation_detail", reservation_id=reservation.pk)
    extensions = _extensions_page(request, reservation)
    return render(request, "equipment/reservation_detail.html", {
        "reservation": reservation,
        "can_cancel": selectors.member_can_cancel(reservation),
        "can_extend": selectors.member_can_extend(reservation),
        "extensions": extensions, "error_message": error_message,
        "extension_form": extension_form,
    }, status=400 if request.method == "POST" else 200)


# --- Steward area -------------------------------------------------------------


def _inventory_scopes(request):
    return access.render_scopes(request)


def _extensions_page(request, reservation):
    return Paginator(reservation.extensions.order_by("-created_at", "pk"), PAGE_SIZE).get_page(
        request.GET.get("extensions"),
    )


def _type_choices(request):
    return [(str(type_.pk), type_.name) for type_ in selectors.inventory_types(request).order_by("name", "pk")]


@never_cache
@require_http_methods(["GET"])
def admin_index(request):
    scopes = _inventory_scopes(request)
    can_inventory = scopes[access.INVENTORY_MANAGE] is None or bool(scopes[access.INVENTORY_MANAGE])
    can_reservations = scopes[access.RESERVATION_MANAGE] is None or bool(scopes[access.RESERVATION_MANAGE])
    if not can_inventory and not can_reservations:
        raise PermissionDenied
    return render(request, "equipment/admin_index.html", {
        "can_inventory": can_inventory, "can_reservations": can_reservations,
        "can_create_type": scopes[access.INVENTORY_MANAGE] is None,
        "can_create_asset": can_inventory and selectors.inventory_types(request).exists(),
    })


@never_cache
@require_http_methods(["GET"])
def type_list(request):
    if not access.can_manage_inventory(request):
        raise PermissionDenied
    rows = selectors.inventory_types(request)
    page = Paginator(rows.order_by("name", "pk"), PAGE_SIZE).get_page(request.GET.get("page"))
    return render(request, "equipment/type_list.html", {
        "page": page, "can_create": access.scopes(request, access.INVENTORY_MANAGE) is None,
    })


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def type_create(request):
    if access.scopes(request, access.INVENTORY_MANAGE) is not None:
        raise PermissionDenied
    form = TypeForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        data = {key: value for key, value in form.cleaned_data.items() if key != "expected"}
        try:
            type_ = services.create_type(request, **data)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Gerätetyp angelegt.")
            return redirect("equipment_admin:type_detail", type_id=type_.pk)
    return render(request, "equipment/type_form.html", {"form": form, "create": True},
                  status=400 if request.method == "POST" else 200)


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def type_detail(request, type_id):
    if not access.can_manage_inventory(request):
        raise PermissionDenied
    type_ = get_object_or_404(selectors.inventory_types(request), pk=type_id)
    form = TypeForm(request.POST if request.method == "POST" else None, initial={
        "name": type_.name, "description": type_.description, "max_loan_days": type_.max_loan_days,
        "expected": type_.revision,
    })
    if request.method == "POST" and form.is_valid():
        try:
            services.update_type(request, type_id, **form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Gerätetyp gespeichert.")
            return redirect("equipment_admin:type_detail", type_id=type_id)
    audit_page, audit = audit_history.paginated_audit(
        request, selectors.audit_queryset(request, type_=type_),
    )
    return render(request, "equipment/type_detail.html", {
        "type": type_, "form": form, "audit": audit, "audit_page": audit_page,
    }, status=400 if request.method == "POST" else 200)


@never_cache
@require_http_methods(["GET"])
def asset_list(request):
    if not access.can_manage_inventory(request):
        raise PermissionDenied
    rows = selectors.inventory_assets(request).order_by("equipment_type__name", "inventory_number", "pk")
    page = Paginator(rows, PAGE_SIZE).get_page(request.GET.get("page"))
    return render(request, "equipment/asset_list.html", {
        "page": page, "can_create": selectors.inventory_types(request).exists(),
    })


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def asset_create(request):
    if not access.can_manage_inventory(request) or not selectors.inventory_types(request).exists():
        raise PermissionDenied
    form = AssetForm(request.POST if request.method == "POST" else None, type_choices=_type_choices(request))
    if request.method == "POST" and form.is_valid():
        data = {key: value for key, value in form.cleaned_data.items() if key != "expected"}
        try:
            asset = services.create_asset(request, **data)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Gerät angelegt.")
            return redirect("equipment_admin:asset_detail", asset_id=asset.pk)
    return render(request, "equipment/asset_form.html", {"form": form, "create": True},
                  status=400 if request.method == "POST" else 200)


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def admin_asset_detail(request, asset_id):
    if not access.can_manage_inventory(request):
        raise PermissionDenied
    asset = get_object_or_404(
        selectors.inventory_assets(request).select_related("equipment_type"), pk=asset_id,
    )
    type_choices = [(str(asset.equipment_type_id), asset.equipment_type.name)]
    form = AssetForm(request.POST if request.method == "POST" and request.POST.get("action") == "save" else None,
                     type_choices=type_choices, initial={
                         "equipment_type_id": str(asset.equipment_type_id),
                         "inventory_number": asset.inventory_number, "description": asset.description,
                         "condition": asset.condition, "accessories": asset.accessories,
                         "storage_location": asset.storage_location, "max_loan_days": asset.max_loan_days,
                         "expected": asset.revision,
                     })
    status_form = AssetStatusForm(
        request.POST if request.method == "POST" and request.POST.get("action") == "status" else None,
        auto_id="status_%s",
        initial={"status": asset.status, "reason": asset.status_reason, "condition": asset.condition,
                 "expected": asset.revision},
    )
    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "save":
                if not form.is_valid():
                    raise ValidationError("Bitte die Angaben prüfen.")
                data = {key: value for key, value in form.cleaned_data.items()
                        if key != "equipment_type_id"}
                services.update_asset(request, asset_id, **data)
            elif action == "status":
                if not status_form.is_valid():
                    raise ValidationError("Bitte die Statusangaben prüfen.")
                services.set_asset_status(request, asset_id, **status_form.cleaned_data)
            else:
                raise PermissionDenied
        except ValidationError as error:
            bound_form = status_form if action == "status" else form
            bound_form.add_error(None, " ".join(error.messages))
        else:
            messages.success(request, "Gerät gespeichert.")
            return redirect("equipment_admin:asset_detail", asset_id=asset_id)
    audit_page, audit = audit_history.paginated_audit(
        request, selectors.audit_queryset(request, asset=asset),
    )
    return render(request, "equipment/asset_detail.html", {
        "asset": asset, "form": form, "status_form": status_form,
        "audit": audit, "audit_page": audit_page,
    }, status=400 if request.method == "POST" else 200)


@never_cache
@require_http_methods(["GET"])
def reservation_list(request):
    if not access.can_manage_reservation_list(request):
        raise PermissionDenied
    rows = selectors.admin_reservations(request)
    status = request.GET.get("status", "").strip()
    search = request.GET.get("q", "").strip()[:120]
    extensions_only = request.GET.get("erweiterungen") == "1"
    if extensions_only:
        rows = rows.filter(extensions__status="requested")
    if status in ("requested", "confirmed", "rejected", "cancelled"):
        rows = rows.filter(status=status)
    if search:
        rows = rows.filter(
            Q(asset__inventory_number__icontains=search)
            | Q(asset__equipment_type__name__icontains=search)
            | Q(member__given_names__icontains=search)
            | Q(member__family_name__icontains=search)
            | Q(member__organization_name__icontains=search),
        )
    page = Paginator(rows.order_by("starts_at", "pk"), PAGE_SIZE).get_page(request.GET.get("page"))
    query = request.GET.copy()
    query.pop("page", None)
    return render(request, "equipment/reservation_list.html", {
        "page": page, "status": status, "search": search, "query": query.urlencode(),
        "extensions_only": extensions_only,
    })


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def reservation_create(request):
    if not access.can_manage_reservation_list(request):
        raise PermissionDenied
    scope = access.scopes(request, access.RESERVATION_MANAGE)
    assets = selectors.scoped_assets(request, access.RESERVATION_MANAGE).select_related(
        "equipment_type",
    ).exclude(status="retired").order_by("equipment_type__name", "inventory_number", "pk")
    form = OfflineRequestForm(request.POST if request.method == "POST" else None)
    search = request.GET.get("q", "").strip()[:120]
    candidates = []
    if request.method == "GET" and len(search) >= SEARCH_MIN_LENGTH:
        candidates = member_admin.visible(request).filter(
            Q(given_names__icontains=search) | Q(family_name__icontains=search)
            | Q(organization_name__icontains=search),
        ).order_by("family_name", "given_names", "pk")[:20]
    if request.method == "POST" and form.is_valid():
        try:
            reservation = services.create_offline_reservation(
                request, asset_id=form.cleaned_data["asset"], member_id=form.cleaned_data["member"],
                starts_at=form.cleaned_data["starts_at"], ends_at=form.cleaned_data["ends_at"],
            )
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Reservierung erfasst.")
            return redirect("equipment_admin:reservation_detail", reservation_id=reservation.pk)
    return render(request, "equipment/reservation_create.html", {
        "form": form, "assets": assets, "member_search": search, "member_candidates": candidates,
        "global_scope": scope is None,
    }, status=400 if request.method == "POST" else 200)


def _submit_reservation(request, reservation, action, form):
    if form is None:
        raise PermissionDenied
    if not form.is_valid():
        raise ValidationError("Bitte Eingaben und Bestätigung prüfen oder die Seite neu laden.")
    data = form.cleaned_data
    expected = data["expected"]
    if action == "confirm":
        services.confirm_reservation(request, reservation.pk, expected=expected)
    elif action in {"reject", "cancel"}:
        decide = services.reject_reservation if action == "reject" else services.cancel_reservation
        decide(request, reservation.pk, reason=data["reason"], expected=expected)
    elif action == "extend":
        services.request_extension(
            request, reservation.pk, proposed_end=data["proposed_end"], expected=expected, steward=True,
        )
    elif action == "extension":
        services.decide_extension(
            request, data["extension"], reservation_id=reservation.pk,
            approve=data["outcome"] == "approve", reason=data["reason"], expected=expected,
        )


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def admin_reservation_detail(request, reservation_id):
    reservation = selectors.admin_reservation(request, reservation_id)
    action = request.POST.get("action")
    initial = {"expected": reservation.revision}
    decision_form = DecisionReasonForm(
        request.POST if action in {"reject", "cancel"} else None, initial=initial,
        auto_id="decision_%s",
    )
    extension_form = ExtensionForm(request.POST if action == "extend" else None,
                                   initial=initial, auto_id="extend_%s")
    extension_decision_form = ExtensionDecisionForm(
        request.POST if action == "extension" else None,
        auto_id="extension_decision_%s",
    )
    error_message = ""
    if request.method == "POST":
        forms = {"confirm": RevisionForm(request.POST), "reject": decision_form, "cancel": decision_form,
                 "extension": extension_decision_form, "extend": extension_form}
        try:
            _submit_reservation(request, reservation, action, forms.get(action))
        except ValidationError as error:
            error_message = " ".join(error.messages)
        else:
            messages.success(request, "Entscheidung gespeichert.")
            return redirect("equipment_admin:reservation_detail", reservation_id=reservation.pk)
    extensions = _extensions_page(request, reservation)
    audit_page, audit = audit_history.paginated_audit(
        request, selectors.audit_queryset(request, reservation=reservation),
    )
    return render(request, "equipment/admin_reservation_detail.html", {
        "reservation": reservation, "decision_form": decision_form,
        "error_message": error_message, "extension_form": extension_form,
        "can_extend": selectors.member_can_extend(reservation),
        "before_start": selectors.member_can_cancel(reservation),
        "extension_decision_form": extension_decision_form, "extensions": extensions,
        "audit": audit, "audit_page": audit_page,
    }, status=400 if request.method == "POST" else 200)


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def notice_list(request):
    if not access.can_manage_reservation_list(request):
        raise PermissionDenied
    form = ManualNoticeForm()
    if request.method == "POST":
        form = ManualNoticeForm(request.POST)
        if form.is_valid():
            try:
                services.record_manual_notice(
                    request, form.cleaned_data["notice"], note=form.cleaned_data["note"],
                    decision=form.cleaned_data["decision"], expected=form.cleaned_data["expected"],
                )
            except (ValidationError, ValueError) as error:
                form.add_error(None, error)
            else:
                messages.success(request, "Mitteilung dokumentiert.")
                return redirect("equipment_admin:notice_list")
    rows = selectors.visible_notices(request).order_by("created_at", "pk")
    page = Paginator(rows, PAGE_SIZE).get_page(request.GET.get("page"))
    return render(request, "equipment/notice_list.html", {"page": page, "form": form},
                  status=400 if request.method == "POST" else 200)
