"""Equipment views: member self-service and steward administration (#78/#87)."""
from datetime import UTC
from urllib.parse import urlencode
from uuid import UUID

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods

from events.local_time import BERLIN
from members import audit_history as member_audit_history
from members import member_admin
from members.models import Member

from . import access, audit_history, export, reminder_config, selectors, services
from .eligibility import member_loans_eligible
from .forms import (
    AssetForm,
    AssetStatusForm,
    DecisionReasonForm,
    ExtensionDecisionForm,
    ExtensionForm,
    InventoryCommunicationForm,
    IssueLoanForm,
    LoanTransferCancelForm,
    LoanTransferDecisionForm,
    LoanTransferForm,
    LoanTransferOfflineConfirmForm,
    LoanTransferPhoneForm,
    ManualNoticeForm,
    OfflineRequestForm,
    ReminderSettingsForm,
    RequestForm,
    ReturnLoanForm,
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


def _validation_text(error):
    return " ".join(error.messages)


def _member_at_moment(loan, transfers, moment):
    """Responsible borrower at a historical moment; conservative for old pages."""
    if not transfers:
        return loan.member_id
    if len(transfers) >= PAGE_SIZE:
        return None
    approved = sorted(
        (transfer for transfer in transfers
         if transfer.status == "approved" and transfer.decided_at is not None),
        key=lambda transfer: transfer.decided_at,
    )
    member_id = min(
        transfers, key=lambda transfer: (transfer.created_at, transfer.pk),
    ).from_member_id
    for transfer in approved:
        if transfer.decided_at <= moment:
            member_id = transfer.to_member_id
    return member_id


def _as_uuid(value):
    try:
        return UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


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
    blocked = selectors.asset_blocked_intervals(asset)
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
    blocked_page = Paginator(blocked, PAGE_SIZE).get_page(request.GET.get("page"))
    reservation_page = Paginator(
        selectors.asset_confirmed_reservations(asset), PAGE_SIZE,
    ).get_page(request.GET.get("reservierungen"))
    transparency = selectors.asset_transparency(
        asset, reservations=list(reservation_page),
    )
    return render(request, "equipment/member_asset.html", {
        **projection, "asset": asset, "form": form, "blocked": blocked_page,
        "max_days": selectors.effective_max_loan_days(asset),
        "reservation_details": transparency["reservation_details"],
        "reservation_page": reservation_page,
        "current_loan": transparency["current_loan"],
        "last_borrower": transparency["last_borrower"],
    }, status=400 if request.method == "POST" else 200)


@never_cache
@require_http_methods(["GET"])
def my_reservations(request):
    _member_or_deny(request)
    rows = selectors.own_reservations(request)
    page = Paginator(rows, PAGE_SIZE).get_page(request.GET.get("page"))
    return render(request, "equipment/my_reservations.html", {"page": page})


@never_cache
@require_http_methods(["GET"])
def my_loans(request):
    _member_or_deny(request)
    page = Paginator(selectors.own_loans(request), PAGE_SIZE).get_page(request.GET.get("page"))
    return render(request, "equipment/my_loans.html", {"page": page})


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def my_transfers(request):
    member = access.current_member(request)
    if member is None:
        raise PermissionDenied
    eligible = member_loans_eligible(member, timezone.localdate())
    error_message = ""
    if request.method == "POST":
        try:
            action = request.POST.get("action")
            transfer_id = _as_uuid(request.POST.get("transfer"))
            if transfer_id is None:
                raise ValidationError("Bitte eine gültige Weiterverleihung auswählen.")
            try:
                expected = int(request.POST.get("expected", ""))
            except (TypeError, ValueError):
                raise ValidationError("Bitte die Seite neu laden.") from None
            if request.POST.get("confirm") not in {"yes", "on", "1"}:
                raise ValidationError("Bitte die Aktion ausdrücklich bestätigen.")
            loan_raw = request.POST.get("loan")
            if loan_raw:
                loan_id = _as_uuid(loan_raw)
                if loan_id is None:
                    raise ValidationError("Bitte die Seite neu laden.")
            else:
                loan_id = None
            if action == "accept":
                services.accept_loan_transfer(
                    request, transfer_id, expected=expected, loan_id=loan_id,
                )
                success = "Übernahme der Weiterverleihung bestätigt."
            elif action == "reject":
                services.reject_loan_transfer_by_target(
                    request, transfer_id, expected=expected,
                    reason=request.POST.get("reason", ""), loan_id=loan_id,
                )
                success = "Weiterverleihung abgelehnt."
            else:
                raise PermissionDenied
        except ValidationError as error:
            error_message = _validation_text(error)
        else:
            messages.success(request, success)
            return redirect("equipment:my_transfers")
    page = Paginator(selectors.incoming_transfers(request), PAGE_SIZE).get_page(
        request.GET.get("page"),
    )
    for transfer in page:
        transfer.can_act = bool(
            eligible and transfer.status == "pending"
            and transfer.loan.status == "active"
            and transfer.loan.member_id == transfer.from_member_id
            and transfer.due_at is not None
            and transfer.due_at == transfer.loan.due_at
        )
    return render(request, "equipment/my_transfers.html", {
        "page": page, "error_message": error_message,
    }, status=400 if request.method == "POST" else 200)


def _member_target_choices(member, search):
    if len(search) < SEARCH_MIN_LENGTH:
        return [], []
    targets = selectors.eligible_transfer_targets(
        Member.objects.all(), exclude_member=member, search=search, limit=MEMBER_SEARCH_LIMIT,
    )
    choices = [("", "Mitglied auswählen")] + [
        (str(target.pk), f"{target.display_name} · {target.locality}".strip(" ·"))
        for target in targets
    ]
    return targets, choices


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def member_loan_detail(request, loan_id):
    loan = selectors.own_loan(request, loan_id)
    member = access.current_member(request)
    if member is None:
        raise PermissionDenied
    role = selectors.member_loan_role(loan, member)
    if role is None:
        raise PermissionDenied
    all_transfers = list(selectors.loan_transfers(loan)[:PAGE_SIZE])
    transfers = [
        transfer for transfer in all_transfers
        if transfer.from_member_id == member.pk or transfer.to_member_id == member.pk
    ]
    if all_transfers and len(all_transfers) < PAGE_SIZE:
        original_borrower_id = min(
            all_transfers, key=lambda transfer: (transfer.created_at, transfer.pk),
        ).from_member_id
    elif all_transfers:
        original_borrower_id = selectors.loan_original_borrower_id(loan)
    else:
        original_borrower_id = loan.member_id
    issue_free_text_visible = member.pk == original_borrower_id
    is_current_borrower = role == "current"
    eligible = member_loans_eligible(member, timezone.localdate())
    open_transfer = next(
        (transfer for transfer in transfers if transfer.status in ("pending", "accepted")),
        None,
    )
    error_message = ""
    action = request.POST.get("action") if request.method == "POST" else None
    search = request.GET.get("q", "").strip()[:120]
    if is_current_borrower:
        targets, target_choices = _member_target_choices(member, search)
    else:
        targets, target_choices = [], []
    extension_form = ExtensionForm(
        request.POST if action == "extend" else None,
        initial={"expected": loan.revision}, auto_id="loan_extend_%s",
    )
    transfer_form = LoanTransferForm(
        request.POST if action == "report_transfer" else None,
        target_choices=target_choices,
        initial={"expected": loan.revision},
        auto_id="transfer_%s",
    )
    cancel_form = LoanTransferCancelForm(
        request.POST if action == "cancel_transfer" else None,
        initial={"transfer": open_transfer.pk if open_transfer else "",
                 "expected": open_transfer.revision if open_transfer else 0},
        auto_id="transfer_cancel_%s",
    )
    can_report_transfer = bool(
        is_current_borrower and loan.status == "active"
        and open_transfer is None and eligible,
    )
    if request.method == "POST":
        if not is_current_borrower:
            raise PermissionDenied
        try:
            if action == "extend":
                if not extension_form.is_valid():
                    raise ValidationError("Bitte die Verlängerung prüfen.")
                services.request_loan_extension(
                    request, loan.pk, proposed_due_at=extension_form.cleaned_data["proposed_end"],
                    expected=extension_form.cleaned_data["expected"],
                )
            elif action == "report_transfer":
                if not can_report_transfer or not transfer_form.is_valid():
                    raise ValidationError("Bitte die Angaben zur Weiterverleihung prüfen.")
                services.report_loan_transfer(
                    request, loan.pk, to_member_id=transfer_form.cleaned_data["to_member"],
                    expected=transfer_form.cleaned_data["expected"],
                    note=transfer_form.cleaned_data["note"],
                )
            elif action == "cancel_transfer":
                if open_transfer is None or not cancel_form.is_valid():
                    raise ValidationError("Bitte den Abbruch prüfen.")
                if cancel_form.cleaned_data["transfer"] != open_transfer.pk:
                    raise PermissionDenied
                services.cancel_loan_transfer(
                    request, open_transfer.pk,
                    expected=cancel_form.cleaned_data["expected"],
                    reason=cancel_form.cleaned_data["reason"],
                )
            else:
                raise PermissionDenied
        except ValidationError as error:
            error_message = _validation_text(error)
        else:
            messages.success(request, {
                "extend": "Deine Verlängerungsanfrage wurde gespeichert.",
                "report_transfer": "Deine Weiterverleihung wurde gemeldet.",
                "cancel_transfer": "Die Weiterverleihung wurde abgebrochen.",
            }[action])
            return redirect("equipment:member_loan_detail", loan_id=loan.pk)
    events_page = Paginator(
        selectors.loan_events_for_member(
            loan, member, original_member_id=original_borrower_id,
        ), PAGE_SIZE,
    ).get_page(request.GET.get("events_page"))
    events = audit_history.loan_event_entries(list(events_page), member_view=True)
    if len(all_transfers) < PAGE_SIZE:
        approved_transfers = sorted(
            (transfer for transfer in all_transfers if transfer.status == "approved"),
            key=lambda transfer: (
                transfer.decided_at or transfer.created_at, transfer.created_at, transfer.pk,
            ),
        )
    else:
        approved_transfers = selectors.loan_approved_transfers(loan)
    extensions = Paginator(
        selectors.member_loan_extensions(loan, member, approved_transfers), PAGE_SIZE,
    ).get_page(request.GET.get("extensions"))
    relief_transfers = [
        transfer for transfer in transfers
        if transfer.status == "approved" and transfer.from_member_id == member.pk
    ]
    return render(request, "equipment/member_loan_detail.html", {
        "loan": loan,
        "viewer_member": member,
        "viewer_role": role,
        "is_current_borrower": is_current_borrower,
        "issue_free_text_visible": issue_free_text_visible,
        "issue_note_visible": issue_free_text_visible,
        "can_extend": is_current_borrower and selectors.member_can_extend_loan(
            loan, eligible=eligible,
        ),
        "extension_form": extension_form, "extensions": extensions,
        "events": events, "events_page": events_page,
        "error_message": error_message,
        "open_transfer": open_transfer, "transfers": transfers,
        "relief_transfers": relief_transfers,
        "transfer_form": transfer_form, "cancel_form": cancel_form,
        "can_report_transfer": can_report_transfer,
        "member_search": search, "target_members": targets,
        "has_open_transfer": loan.has_open_transfer,
    }, status=400 if request.method == "POST" else 200)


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
    linked_loan = selectors.reservation_linked_loan(reservation.pk)
    used = linked_loan is not None
    return render(request, "equipment/reservation_detail.html", {
        "reservation": reservation,
        "can_cancel": selectors.member_can_cancel(reservation, used=used),
        "can_extend": selectors.member_can_extend(reservation, used=used),
        "linked_loan": linked_loan,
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


LOCAL_TIME_CANDIDATES = 2
MEMBER_SEARCH_LIMIT = 20
RESERVATION_OPTION_LIMIT = 50


def _berlin_form_values(value):
    local = timezone.localtime(value)
    wall = local.replace(tzinfo=None)
    candidates = set()
    for fold in (0, 1):
        candidate = wall.replace(tzinfo=BERLIN, fold=fold).astimezone(UTC)
        if candidate.astimezone(BERLIN).replace(tzinfo=None) == wall:
            candidates.add(candidate)
    occurrence = ""
    if len(candidates) == LOCAL_TIME_CANDIDATES:
        occurrence = "earlier" if value.astimezone(UTC) == min(candidates) else "later"
    return {
        "due_date": local.date().isoformat(), "due_time": local.strftime("%H:%M"),
        "due_occurrence": occurrence,
    }


def _selected_member(visible_members, value):
    key = _as_uuid(value)
    if key is None:
        return None
    return visible_members.filter(pk=key).first()


@never_cache
@require_http_methods(["GET"])
def loan_list(request):
    rows, can_issue = selectors.admin_loans_for_list(request)
    status = request.GET.get("status", "").strip()
    search = request.GET.get("q", "").strip()[:120]
    extensions_only = request.GET.get("verlaengerungen") == "1"
    transfers_only = request.GET.get("weiterverleihungen") == "1"
    if status == "active":
        rows = rows.filter(status="active")
    elif status == "overdue":
        rows = rows.filter(status="active", due_at__lt=timezone.now())
    elif status == "returned":
        rows = rows.filter(status="returned")
    if extensions_only:
        rows = rows.filter(has_open_extension=True)
    if transfers_only:
        rows = rows.filter(status="active", has_actionable_transfer=True)
    if search:
        rows = rows.filter(
            Q(asset__inventory_number__icontains=search)
            | Q(asset__equipment_type__name__icontains=search)
            | Q(member__given_names__icontains=search)
            | Q(member__family_name__icontains=search)
            | Q(member__organization_name__icontains=search),
        )
    page = Paginator(rows.order_by("status", "due_at", "pk"), PAGE_SIZE).get_page(
        request.GET.get("page"),
    )
    query = request.GET.copy()
    query.pop("page", None)
    return render(request, "equipment/loan_list.html", {
        "page": page, "status": status, "search": search, "query": query.urlencode(),
        "extensions_only": extensions_only, "transfers_only": transfers_only,
        "can_issue": can_issue,
    })


def _loan_create_prefill(request, reservations, reservation_queryset):
    initial = {}
    prefill_reservation = None
    raw = request.GET.get("reservation") if request.method == "GET" else None
    reservation_id = _as_uuid(raw) if raw else None
    if reservation_id is not None:
        prefill_reservation = next(
            (row for row in reservations if row.pk == reservation_id), None,
        )
        if prefill_reservation is None:
            prefill_reservation = reservation_queryset.filter(pk=reservation_id).first()
        if prefill_reservation is not None and all(
            row.pk != prefill_reservation.pk for row in reservations
        ):
            reservations.append(prefill_reservation)
    if prefill_reservation is not None:
        initial = {
            "asset": str(prefill_reservation.asset_id),
            "member": str(prefill_reservation.member_id),
            "reservation": str(prefill_reservation.pk),
            "condition": prefill_reservation.asset.condition,
            **_berlin_form_values(prefill_reservation.ends_at),
        }
    return initial, prefill_reservation


def _loan_create_member_options(request, search, prefill_reservation, visible_members):
    member_options = []
    selected_member = None
    if request.method == "GET" and len(search) >= SEARCH_MIN_LENGTH:
        member_options = list(visible_members.filter(
            Q(given_names__icontains=search) | Q(family_name__icontains=search)
            | Q(organization_name__icontains=search),
        ).order_by("family_name", "given_names", "pk")[:MEMBER_SEARCH_LIMIT])
    if request.method == "POST":
        selected_member = _selected_member(visible_members, request.POST.get("member"))
    elif prefill_reservation is not None:
        selected_member = prefill_reservation.member
    if selected_member is not None and all(row.pk != selected_member.pk for row in member_options):
        member_options.append(selected_member)
    return member_options, selected_member


def _loan_create_selection(request, initial):
    selected_asset_id = (
        request.POST.get("asset") if request.method == "POST" else initial.get("asset", "")
    )
    selected_reservation_id = (
        request.POST.get("reservation") if request.method == "POST"
        else initial.get("reservation", "")
    )
    return selected_asset_id, selected_reservation_id


def _loan_create_warnings(asset_map, selected_asset_id, form):
    empty = {"reservations": [], "count": 0, "truncated": False}
    if not selected_asset_id or str(selected_asset_id) not in asset_map:
        return empty, None
    selected_asset = asset_map[str(selected_asset_id)]
    active_loan = selectors.active_loan_summary(selected_asset.pk)
    if not (form.is_bound and form.is_valid()):
        return empty, active_loan
    due_at = form.cleaned_data.get("due_at")
    if due_at is None:
        return empty, active_loan
    reservation_id = _as_uuid(form.cleaned_data.get("reservation"))
    conflicts = selectors.confirmation_conflicts(
        selected_asset, timezone.now(), due_at, exclude_reservation_id=reservation_id,
    )
    return conflicts, active_loan


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def loan_create(request):
    issue_scope = access.scopes(request, access.LOAN_ISSUE)
    if issue_scope is not None and not issue_scope:
        raise PermissionDenied
    member_scopes = member_admin.scopes_many(request, member_admin.READ, member_admin.MANAGE)
    member_scope = selectors.member_scope_filter_from_scopes(member_scopes)
    visible_members = member_admin.visible_from_scopes(
        member_scopes[member_admin.READ], member_scopes[member_admin.MANAGE],
    )
    assets = selectors.scoped_issue_assets(request, issue_scope=issue_scope)
    asset_map = {str(asset.pk): asset for asset in assets}
    reservation_queryset = selectors.issue_reservations(
        request, issue_scope=issue_scope, member_scope=member_scope,
    )
    reservations = list(reservation_queryset[:RESERVATION_OPTION_LIMIT])
    initial, prefill_reservation = _loan_create_prefill(
        request, reservations, reservation_queryset,
    )
    form = IssueLoanForm(
        request.POST if request.method == "POST" else None, initial=initial or None,
        auto_id="issue_%s",
    )
    search = request.GET.get("q", "").strip()[:120]
    member_options, selected_member = _loan_create_member_options(
        request, search, prefill_reservation, visible_members,
    )
    selected_asset_id, selected_reservation_id = _loan_create_selection(request, initial)
    conflicts, active_loan = _loan_create_warnings(asset_map, selected_asset_id, form)
    if request.method == "POST" and form.is_valid():
        try:
            loan = services.issue_loan(
                request, asset_id=form.cleaned_data["asset"], member_id=form.cleaned_data["member"],
                due_at=form.cleaned_data["due_at"],
                reservation_id=form.cleaned_data.get("reservation") or None,
                confirm_reservation_overlap=form.cleaned_data["confirm_reservation_overlap"],
                condition=form.cleaned_data["condition"],
                accessories=form.cleaned_data["accessories"], note=form.cleaned_data["note"],
            )
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Ausleihe dokumentiert.")
            return redirect("equipment_admin:loan_detail", loan_id=loan.pk)
    return render(request, "equipment/loan_create.html", {
        "form": form, "assets": assets, "reservations": reservations,
        "member_options": member_options, "selected_member": selected_member,
        "member_search": search, "selected_asset_id": str(selected_asset_id or ""),
        "selected_reservation_id": str(selected_reservation_id or ""),
        "conflict_reservations": conflicts["reservations"],
        "conflict_count": conflicts["count"],
        "conflict_truncated": conflicts["truncated"],
        "active_loan": active_loan,
    }, status=400 if request.method == "POST" else 200)


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def admin_loan_detail(request, loan_id):
    loan, issue_scope, return_scope = selectors.admin_loan_context(request, loan_id)
    display_scopes = (
        member_admin.detail_display_scopes(request) if request.method in {"GET", "HEAD"} else None
    )
    member_scopes = (
        display_scopes if display_scopes is not None
        else member_admin.scopes_many(request, member_admin.READ, member_admin.MANAGE)
    )
    visibility = audit_history.MemberVisibility(member_scopes)
    all_transfers = list(selectors.loan_transfers(loan)[:PAGE_SIZE])
    if all_transfers:
        if len(all_transfers) < PAGE_SIZE:
            original_borrower_id = min(
                all_transfers, key=lambda transfer: (transfer.created_at, transfer.pk),
            ).from_member_id
        else:
            original_borrower_id = None
    else:
        original_borrower_id = loan.member_id
    issue_free_text_visible = visibility.allows(original_borrower_id)
    can_issue = access.covers_asset(issue_scope, loan.asset)
    can_return = access.covers_asset(return_scope, loan.asset)
    can_view_reservation = bool(
        loan.reservation_id and access.covers_asset(
            access.scopes(request, access.RESERVATION_MANAGE), loan.asset,
        ) and visibility.allows(loan.reservation.member_id),
    )
    eligible = member_loans_eligible(loan.member, timezone.localdate())
    action = request.POST.get("action")
    actor = access.actor(request)
    open_transfer = selectors.open_loan_transfer(loan)
    can_manage_loan_transfer = bool(
        actor and access.can_manage_loan_transfer_for(request, actor, loan.asset),
    )
    can_view_open_transfer = bool(
        open_transfer and actor
        and access.can_view_member(request, open_transfer.from_member)
        and access.can_view_member(request, open_transfer.to_member),
    )
    can_decide_transfer = bool(can_view_open_transfer and can_manage_loan_transfer)
    search = request.GET.get("q", "").strip()[:120]
    transfer_choices = [("", "Mitglied auswählen")]
    transfer_targets = []
    if request.method == "GET" and len(search) >= SEARCH_MIN_LENGTH and can_manage_loan_transfer:
        transfer_targets = selectors.eligible_transfer_targets(
            member_admin.visible(request), exclude_member=loan.member, search=search,
            limit=MEMBER_SEARCH_LIMIT,
        )
        transfer_choices += [(str(member.pk), member.display_name) for member in transfer_targets]
    return_form = ReturnLoanForm(
        request.POST if action == "return" else None,
        initial={
            "expected": loan.revision,
            "condition": (
                (loan.issue_condition or loan.asset.condition)
                if issue_free_text_visible else ""
            ),
            "accessories": (
                (loan.issue_accessories or loan.asset.accessories)
                if issue_free_text_visible else ""
            ),
        },
        auto_id="return_%s",
    )
    extension_form = ExtensionForm(
        request.POST if action == "extend" else None,
        initial={"expected": loan.revision}, auto_id="loan_extend_%s",
    )
    extension_decision_form = ExtensionDecisionForm(
        request.POST if action == "extension" else None,
        auto_id="loan_extension_decision_%s",
    )
    transfer_phone_form = LoanTransferPhoneForm(
        request.POST if action == "transfer_phone" else None,
        target_choices=transfer_choices,
        initial={"expected": loan.revision},
        auto_id="transfer_phone_%s",
    )
    transfer_decision_form = LoanTransferDecisionForm(
        request.POST if action == "transfer_decision" else None,
        initial={
            "transfer": open_transfer.pk if open_transfer else "",
            "expected": open_transfer.revision if open_transfer else 0,
        },
        auto_id="transfer_decision_%s",
    )
    transfer_offline_form = LoanTransferOfflineConfirmForm(
        request.POST if action == "transfer_offline_confirm" else None,
        initial={
            "transfer": open_transfer.pk if open_transfer else "",
            "expected": open_transfer.revision if open_transfer else 0,
        },
        auto_id="transfer_offline_%s",
    )
    error_message = ""
    if request.method == "POST":
        try:
            if action == "return":
                if not return_form.is_valid():
                    raise ValidationError("Bitte die Rückgabeangaben prüfen.")
                data = return_form.cleaned_data
                services.return_loan(
                    request, loan.pk, expected=data["expected"], condition=data["condition"],
                    accessories=data["accessories"], note=data["note"], location=data["location"],
                )
            elif action == "extend":
                if not extension_form.is_valid():
                    raise ValidationError("Bitte die Verlängerung prüfen.")
                services.request_loan_extension(
                    request, loan.pk,
                    proposed_due_at=extension_form.cleaned_data["proposed_end"],
                    expected=extension_form.cleaned_data["expected"], steward=True,
                )
            elif action == "extension":
                if not extension_decision_form.is_valid():
                    raise ValidationError("Bitte Eingaben und Bestätigung prüfen oder die Seite neu laden.")
                data = extension_decision_form.cleaned_data
                services.decide_loan_extension(
                    request, data["extension"], loan_id=loan.pk,
                    approve=data["outcome"] == "approve", reason=data["reason"],
                    expected=data["expected"],
                )
            elif action == "transfer_phone":
                if not transfer_phone_form.is_valid():
                    raise ValidationError("Bitte die Angaben zur telefonischen Weiterverleihung prüfen.")
                data = transfer_phone_form.cleaned_data
                services.record_phone_loan_transfer(
                    request, loan.pk, to_member_id=data["to_member"],
                    expected=data["expected"], note=data["note"],
                )
            elif action == "transfer_offline_confirm":
                if not transfer_offline_form.is_valid():
                    raise ValidationError(
                        "Bitte Nachweis und ausdrückliche Bestätigung der Offline-Übernahme prüfen.",
                    )
                data = transfer_offline_form.cleaned_data
                services.confirm_loan_transfer_offline(
                    request, data["transfer"], expected=data["expected"], note=data["note"],
                    loan_id=loan.pk,
                )
            elif action == "transfer_decision":
                if not transfer_decision_form.is_valid():
                    raise ValidationError("Bitte Eingaben und Bestätigung prüfen oder die Seite neu laden.")
                data = transfer_decision_form.cleaned_data
                services.decide_loan_transfer(
                    request, data["transfer"], approve=data["outcome"] == "approve",
                    reason=data["reason"], expected=data["expected"], loan_id=loan.pk,
                )
            else:
                raise PermissionDenied
        except ValidationError as error:
            error_message = _validation_text(error)
        else:
            messages.success(request, "Entscheidung gespeichert.")
            return redirect("equipment_admin:loan_detail", loan_id=loan.pk)
    extensions = Paginator(
        loan.extensions.select_related("requested_by", "decided_by")
        .order_by("-created_at", "pk"), PAGE_SIZE,
    ).get_page(request.GET.get("extensions"))
    visible_transfers = [
        transfer for transfer in all_transfers
        if visibility.allows(transfer.from_member_id) and visibility.allows(transfer.to_member_id)
    ]
    for extension in extensions:
        extension.member_visible = visibility.allows(
            _member_at_moment(loan, all_transfers, extension.created_at),
        )
    actor_users = {
        user.pk: user for user in (loan.issued_by, loan.returned_by) if user is not None
    }
    actor_labels = member_audit_history.actor_labels(
        request, actor_users, reveal_account=False, display_scopes=display_scopes,
    )
    issued_by_label = actor_labels.get(loan.issued_by_id, f"Konto #{loan.issued_by_id}")
    returned_by_label = (
        actor_labels.get(loan.returned_by_id, f"Konto #{loan.returned_by_id}")
        if loan.returned_by_id else ""
    )
    events_page, events = audit_history.paginated_loan_events(
        request, selectors.loan_events(loan), display_scopes=display_scopes,
        visibility=visibility, fallback_member_id=original_borrower_id,
    )
    audit_page, audit = audit_history.paginated_audit(
        request, selectors.audit_queryset(request, loan=loan), display_scopes=display_scopes,
        visibility=visibility,
    )
    return render(request, "equipment/admin_loan_detail.html", {
        "loan": loan, "return_form": return_form, "extension_form": extension_form,
        "extension_decision_form": extension_decision_form, "extensions": extensions,
        "events": events, "events_page": events_page, "audit": audit, "audit_page": audit_page,
        "can_return": can_return and loan.status == "active",
        "can_extend": can_issue and selectors.member_can_extend_loan(loan, eligible=eligible),
        "can_decide_extension": can_issue and loan.status == "active",
        "can_approve_extension": can_issue and selectors.loan_extension_approvable(
            loan, eligible=eligible,
        ),
        "can_view_reservation": can_view_reservation,
        "error_message": error_message,
        "issued_by_label": issued_by_label, "returned_by_label": returned_by_label,
        "open_transfer": open_transfer if can_view_open_transfer else None,
        "transfers": visible_transfers,
        "hidden_open_transfer": bool(open_transfer and not can_view_open_transfer),
        "can_manage_loan_transfer": can_manage_loan_transfer,
        "can_decide_transfer": can_decide_transfer,
        "can_confirm_transfer_offline": bool(
            can_decide_transfer and open_transfer and open_transfer.status == "pending",
        ),
        "transfer_phone_form": transfer_phone_form,
        "transfer_offline_form": transfer_offline_form,
        "transfer_decision_form": transfer_decision_form,
        "member_search": search,
        "transfer_targets": transfer_targets,
        "issue_free_text_visible": issue_free_text_visible,
        "issue_note_visible": issue_free_text_visible,
    }, status=400 if request.method == "POST" else 200)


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
