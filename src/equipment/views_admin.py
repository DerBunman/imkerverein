"""Steward equipment inventory, reservation, settings and notice views."""
from urllib.parse import urlencode

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods

from members import member_admin
from members.models import Member

from . import access, audit_history, reminder_config, selectors, services
from .forms import (
    AssetForm,
    AssetStatusForm,
    DecisionReasonForm,
    ExtensionDecisionForm,
    ExtensionForm,
    InventoryCommunicationForm,
    ManualNoticeForm,
    OfflineRequestForm,
    ReminderSettingsForm,
    RevisionForm,
    TypeForm,
)
from .views_common import PAGE_SIZE, SEARCH_MIN_LENGTH, _extensions_page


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


def _type_choices(request):
    return [(str(type_.pk), type_.name) for type_ in selectors.inventory_types(request).order_by("name", "pk")]


@never_cache
@require_http_methods(["GET"])
def admin_index(request):
    search = request.GET.get("q", "").strip()[:120]
    status = request.GET.get("status", "").strip()
    projection = selectors.admin_overview(request, search=search, status=status)
    params = {}
    if search:
        params["q"] = search
    if projection["status"]:
        params["status"] = projection["status"]
    projection["query_params"] = urlencode(params)
    projection["status_choices"] = selectors.OVERVIEW_STATUS_LABELS
    return render(request, "equipment/admin_index.html", projection)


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
                         "storage_location": asset.storage_location,
                         "public_location": asset.public_location,
                         "max_loan_days": asset.max_loan_days,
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
    linked_loan = selectors.reservation_linked_loan(reservation.pk)
    used = linked_loan is not None
    active_loan = None if used else selectors.active_loan_summary(reservation.asset_id)
    actor = access.actor(request)
    active_loan_member = (
        Member.objects.filter(pk=active_loan["member_id"]).first() if active_loan else None
    )
    can_view_active_loan = bool(
        actor and active_loan and access.can_view_loan_for(request, actor, reservation.asset)
        and access.can_view_member(request, active_loan_member)
    )
    can_prepare_issue = bool(
        not used and actor and reservation.status == "confirmed"
        and reservation.ends_at > timezone.now()
        and access.can_issue_for(request, actor, reservation.asset)
    )
    can_view_linked_loan = bool(
        linked_loan and actor and access.can_view_loan_for(request, actor, reservation.asset)
        and access.can_view_member(request, linked_loan.member)
    )
    return render(request, "equipment/admin_reservation_detail.html", {
        "reservation": reservation, "decision_form": decision_form,
        "error_message": error_message, "extension_form": extension_form,
        "can_extend": selectors.member_can_extend(reservation, used=used),
        "before_start": selectors.member_can_cancel(reservation, used=used),
        "extension_decision_form": extension_decision_form, "extensions": extensions,
        "audit": audit, "audit_page": audit_page, "active_loan": active_loan,
        "active_loan_overdue": bool(active_loan and active_loan["due_at"] < timezone.now()),
        "can_view_active_loan": can_view_active_loan,
        "can_prepare_issue": can_prepare_issue,
        "linked_loan": linked_loan, "can_view_linked_loan": can_view_linked_loan,
    }, status=400 if request.method == "POST" else 200)


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def reminder_settings(request):
    actor = access.actor(request)
    if actor is None or not reminder_config.can_configure_for(request, actor):
        raise PermissionDenied
    current = reminder_config.current()
    form = ReminderSettingsForm(
        request.POST if request.method == "POST" else None,
        initial={
            "due_soon_hours": current.due_soon_hours,
            "overdue_repeat_days": current.overdue_repeat_days,
            "expected": current.revision,
        },
        auto_id="reminders_%s",
    )
    if request.method == "POST" and form.is_valid():
        try:
            reminder_config.update_settings(request, **form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Erinnerungseinstellungen gespeichert.")
            return redirect("equipment_admin:reminder_settings")
    from members import audit_history as member_audit_history
    from members import member_admin

    audits = list(
        reminder_config.EquipmentReminderSettingsAudit.objects.select_related("actor")
        .order_by("-created_at", "-pk")[:10],
    )
    display_scopes = (
        member_admin.detail_display_scopes(request) if request.method in {"GET", "HEAD"} else None
    )
    labels = member_audit_history.actor_labels(
        request,
        {row.actor_id: row.actor for row in audits if row.actor_id and row.actor},
        reveal_account=False,
        display_scopes=display_scopes,
    )
    entries = []
    for row in audits:
        before = row.before if isinstance(row.before, dict) else {}
        after = row.after if isinstance(row.after, dict) else {}
        changes = []
        for field in row.changed_fields if isinstance(row.changed_fields, list) else ():
            label = reminder_config.SETTING_LABELS.get(field)
            if label:
                changes.append({
                    "label": label,
                    "before": str(before.get(field, "Nicht erfasst")),
                    "after": str(after.get(field, "Nicht erfasst")),
                })
        entries.append({
            "title": "Erinnerungseinstellungen geändert",
            "created_at": row.created_at,
            "actor_caption": "Durch",
            "actor": labels.get(row.actor_id, f"Konto #{row.actor_id}"),
            "target": "Geräte-Erinnerungen",
            "target_number": f"Stand {row.revision}",
            "notes": [],
            "changes": changes,
        })
    current = reminder_config.current()
    return render(request, "equipment/reminder_settings.html", {
        "form": form, "current": current, "audit": entries,
        "limits": {
            "due_min": reminder_config.MIN_DUE_SOON_HOURS,
            "due_max": reminder_config.MAX_DUE_SOON_HOURS,
            "repeat_min": reminder_config.MIN_OVERDUE_REPEAT_DAYS,
            "repeat_max": reminder_config.MAX_OVERDUE_REPEAT_DAYS,
        },
    }, status=400 if request.method == "POST" else 200)


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def notice_list(request):
    if not (access.can_manage_reservation_list(request) or access.can_manage_loan_list(request)):
        raise PermissionDenied
    art = request.GET.get("art", "").strip()
    if art not in ("", "leihe", "reservierung"):
        art = ""
    form = ManualNoticeForm()
    if request.method == "POST":
        form = ManualNoticeForm(request.POST)
        if form.is_valid():
            try:
                services.record_manual_notice(
                    request, form.cleaned_data["notice"], note=form.cleaned_data["note"],
                    decision=form.cleaned_data.get("decision"),
                    expected=form.cleaned_data["expected"],
                )
            except (ValidationError, ValueError) as error:
                form.add_error(None, error)
            else:
                messages.success(request, "Mitteilung dokumentiert.")
                return redirect("equipment_admin:notice_list")
    rows = selectors.visible_notices(request, art=art).order_by("created_at", "pk")
    page = Paginator(rows, PAGE_SIZE).get_page(request.GET.get("page"))
    return render(request, "equipment/notice_list.html", {
        "page": page, "form": form, "art": art,
    }, status=400 if request.method == "POST" else 200)
