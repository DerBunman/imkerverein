"""Steward equipment loan creation, detail and transfer views."""
from datetime import UTC

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods

from events.local_time import BERLIN
from members import audit_history as member_audit_history
from members import member_admin

from . import access, audit_history, selectors, services
from .eligibility import member_loans_eligible
from .forms import (
    ExtensionDecisionForm,
    ExtensionForm,
    IssueLoanForm,
    LoanTransferDecisionForm,
    LoanTransferOfflineConfirmForm,
    LoanTransferPhoneForm,
    ReturnLoanForm,
)
from .views_common import (
    MEMBER_SEARCH_LIMIT,
    PAGE_SIZE,
    SEARCH_MIN_LENGTH,
    _as_uuid,
    _validation_text,
)

LOCAL_TIME_CANDIDATES = 2
RESERVATION_OPTION_LIMIT = 50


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


def _admin_loan_original_borrower_id(loan, all_transfers):
    if not all_transfers:
        return loan.member_id
    if len(all_transfers) < PAGE_SIZE:
        return min(
            all_transfers, key=lambda transfer: (transfer.created_at, transfer.pk),
        ).from_member_id
    return None


def _can_view_admin_loan_reservation(request, loan, visibility):
    return bool(
        loan.reservation_id and access.covers_asset(
            access.scopes(request, access.RESERVATION_MANAGE), loan.asset,
        ) and visibility.allows(loan.reservation.member_id),
    )


def _admin_loan_transfer_permissions(request, actor, loan, open_transfer):
    can_manage = bool(
        actor and access.can_manage_loan_transfer_for(request, actor, loan.asset),
    )
    can_view_open = bool(
        open_transfer and actor
        and access.can_view_member(request, open_transfer.from_member)
        and access.can_view_member(request, open_transfer.to_member),
    )
    return can_manage, can_view_open, bool(can_view_open and can_manage)


def _admin_loan_transfer_targets(request, loan, search, can_manage_loan_transfer):
    transfer_choices = [("", "Mitglied auswählen")]
    transfer_targets = []
    if request.method == "GET" and len(search) >= SEARCH_MIN_LENGTH and can_manage_loan_transfer:
        transfer_targets = selectors.eligible_transfer_targets(
            member_admin.visible(request), exclude_member=loan.member, search=search,
            limit=MEMBER_SEARCH_LIMIT,
        )
        transfer_choices += [(str(member.pk), member.display_name) for member in transfer_targets]
    return transfer_targets, transfer_choices


def _admin_loan_forms(request, loan, action, issue_free_text_visible):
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
    return return_form, extension_form, extension_decision_form


def _admin_loan_transfer_forms(request, loan, action, open_transfer, transfer_choices):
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
    return transfer_phone_form, transfer_decision_form, transfer_offline_form


def _form_data_or_raise(form, message):
    if not form.is_valid():
        raise ValidationError(message)
    return form.cleaned_data


def _submit_admin_loan_action(request, loan, action, forms):
    (
        return_form, extension_form, extension_decision_form,
        transfer_phone_form, transfer_offline_form, transfer_decision_form,
    ) = forms
    if action == "return":
        data = _form_data_or_raise(return_form, "Bitte die Rückgabeangaben prüfen.")
        services.return_loan(
            request, loan.pk, expected=data["expected"], condition=data["condition"],
            accessories=data["accessories"], note=data["note"], location=data["location"],
        )
    elif action == "extend":
        data = _form_data_or_raise(extension_form, "Bitte die Verlängerung prüfen.")
        services.request_loan_extension(
            request, loan.pk,
            proposed_due_at=data["proposed_end"],
            expected=data["expected"], steward=True,
        )
    elif action == "extension":
        data = _form_data_or_raise(
            extension_decision_form,
            "Bitte Eingaben und Bestätigung prüfen oder die Seite neu laden.",
        )
        services.decide_loan_extension(
            request, data["extension"], loan_id=loan.pk,
            approve=data["outcome"] == "approve", reason=data["reason"],
            expected=data["expected"],
        )
    elif action == "transfer_phone":
        data = _form_data_or_raise(
            transfer_phone_form,
            "Bitte die Angaben zur telefonischen Weiterverleihung prüfen.",
        )
        services.record_phone_loan_transfer(
            request, loan.pk, to_member_id=data["to_member"],
            expected=data["expected"], note=data["note"],
        )
    elif action == "transfer_offline_confirm":
        data = _form_data_or_raise(
            transfer_offline_form,
            "Bitte Nachweis und ausdrückliche Bestätigung der Offline-Übernahme prüfen.",
        )
        services.confirm_loan_transfer_offline(
            request, data["transfer"], expected=data["expected"], note=data["note"],
            loan_id=loan.pk,
        )
    elif action == "transfer_decision":
        data = _form_data_or_raise(
            transfer_decision_form,
            "Bitte Eingaben und Bestätigung prüfen oder die Seite neu laden.",
        )
        services.decide_loan_transfer(
            request, data["transfer"], approve=data["outcome"] == "approve",
            reason=data["reason"], expected=data["expected"], loan_id=loan.pk,
        )
    else:
        raise PermissionDenied


def _admin_loan_extensions(request, loan, all_transfers, visibility):
    extensions = Paginator(
        loan.extensions.select_related("requested_by", "decided_by")
        .order_by("-created_at", "pk"), PAGE_SIZE,
    ).get_page(request.GET.get("extensions"))
    for extension in extensions:
        extension.member_visible = visibility.allows(
            _member_at_moment(loan, all_transfers, extension.created_at),
        )
    return extensions


def _admin_loan_visible_transfers(all_transfers, visibility):
    return [
        transfer for transfer in all_transfers
        if visibility.allows(transfer.from_member_id) and visibility.allows(transfer.to_member_id)
    ]


def _admin_loan_actor_labels(request, loan, display_scopes):
    actor_users = {
        user.pk: user for user in (loan.issued_by, loan.returned_by) if user is not None
    }
    labels = member_audit_history.actor_labels(
        request, actor_users, reveal_account=False, display_scopes=display_scopes,
    )
    issued_by_label = labels.get(loan.issued_by_id, f"Konto #{loan.issued_by_id}")
    returned_by_label = (
        labels.get(loan.returned_by_id, f"Konto #{loan.returned_by_id}")
        if loan.returned_by_id else ""
    )
    return issued_by_label, returned_by_label


def _admin_loan_capability_flags(loan, *, eligible, can_issue, can_return):
    return {
        "can_return": can_return and loan.status == "active",
        "can_extend": can_issue and selectors.member_can_extend_loan(loan, eligible=eligible),
        "can_decide_extension": can_issue and loan.status == "active",
        "can_approve_extension": can_issue and selectors.loan_extension_approvable(
            loan, eligible=eligible,
        ),
    }


def _admin_loan_transfer_display(open_transfer, can_view_open_transfer, can_decide_transfer):
    return {
        "open_transfer": open_transfer if can_view_open_transfer else None,
        "hidden_open_transfer": bool(open_transfer and not can_view_open_transfer),
        "can_confirm_transfer_offline": bool(
            can_decide_transfer and open_transfer and open_transfer.status == "pending",
        ),
    }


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
    original_borrower_id = _admin_loan_original_borrower_id(loan, all_transfers)
    issue_free_text_visible = visibility.allows(original_borrower_id)
    can_issue = access.covers_asset(issue_scope, loan.asset)
    can_return = access.covers_asset(return_scope, loan.asset)
    can_view_reservation = _can_view_admin_loan_reservation(request, loan, visibility)
    eligible = member_loans_eligible(loan.member, timezone.localdate())
    action = request.POST.get("action")
    actor = access.actor(request)
    open_transfer = selectors.open_loan_transfer(loan)
    can_manage_loan_transfer, can_view_open_transfer, can_decide_transfer = (
        _admin_loan_transfer_permissions(request, actor, loan, open_transfer)
    )
    search = request.GET.get("q", "").strip()[:120]
    transfer_targets, transfer_choices = _admin_loan_transfer_targets(
        request, loan, search, can_manage_loan_transfer,
    )
    return_form, extension_form, extension_decision_form = _admin_loan_forms(
        request, loan, action, issue_free_text_visible,
    )
    transfer_phone_form, transfer_decision_form, transfer_offline_form = (
        _admin_loan_transfer_forms(request, loan, action, open_transfer, transfer_choices)
    )
    error_message = ""
    action_forms = (
        return_form, extension_form, extension_decision_form,
        transfer_phone_form, transfer_offline_form, transfer_decision_form,
    )
    if request.method == "POST":
        try:
            _submit_admin_loan_action(request, loan, action, action_forms)
        except ValidationError as error:
            error_message = _validation_text(error)
        else:
            messages.success(request, "Entscheidung gespeichert.")
            return redirect("equipment_admin:loan_detail", loan_id=loan.pk)
    extensions = _admin_loan_extensions(request, loan, all_transfers, visibility)
    visible_transfers = _admin_loan_visible_transfers(all_transfers, visibility)
    issued_by_label, returned_by_label = _admin_loan_actor_labels(
        request, loan, display_scopes,
    )
    events_page, events = audit_history.paginated_loan_events(
        request, selectors.loan_events(loan), display_scopes=display_scopes,
        visibility=visibility, fallback_member_id=original_borrower_id,
    )
    audit_page, audit = audit_history.paginated_audit(
        request, selectors.audit_queryset(request, loan=loan), display_scopes=display_scopes,
        visibility=visibility,
    )
    capability_flags = _admin_loan_capability_flags(
        loan, eligible=eligible, can_issue=can_issue, can_return=can_return,
    )
    transfer_display = _admin_loan_transfer_display(
        open_transfer, can_view_open_transfer, can_decide_transfer,
    )
    return render(request, "equipment/admin_loan_detail.html", {
        "loan": loan, "return_form": return_form, "extension_form": extension_form,
        "extension_decision_form": extension_decision_form, "extensions": extensions,
        "events": events, "events_page": events_page, "audit": audit, "audit_page": audit_page,
        "can_return": capability_flags["can_return"],
        "can_extend": capability_flags["can_extend"],
        "can_decide_extension": capability_flags["can_decide_extension"],
        "can_approve_extension": capability_flags["can_approve_extension"],
        "can_view_reservation": can_view_reservation,
        "error_message": error_message,
        "issued_by_label": issued_by_label, "returned_by_label": returned_by_label,
        "open_transfer": transfer_display["open_transfer"],
        "transfers": visible_transfers,
        "hidden_open_transfer": transfer_display["hidden_open_transfer"],
        "can_manage_loan_transfer": can_manage_loan_transfer,
        "can_decide_transfer": can_decide_transfer,
        "can_confirm_transfer_offline": transfer_display["can_confirm_transfer_offline"],
        "transfer_phone_form": transfer_phone_form,
        "transfer_offline_form": transfer_offline_form,
        "transfer_decision_form": transfer_decision_form,
        "member_search": search,
        "transfer_targets": transfer_targets,
        "issue_free_text_visible": issue_free_text_visible,
        "issue_note_visible": issue_free_text_visible,
    }, status=400 if request.method == "POST" else 200)
