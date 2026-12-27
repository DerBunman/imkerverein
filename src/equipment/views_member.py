"""Member self-service equipment views."""
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods

from members.models import Member

from . import access, audit_history, selectors, services
from .eligibility import member_loans_eligible
from .forms import (
    ExtensionForm,
    LoanTransferCancelForm,
    LoanTransferForm,
    RequestForm,
    RevisionForm,
)
from .views_common import (
    MEMBER_SEARCH_LIMIT,
    PAGE_SIZE,
    SEARCH_MIN_LENGTH,
    _as_uuid,
    _extensions_page,
    _member_or_deny,
    _validation_text,
)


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


def _member_loan_transfers(member, all_transfers):
    return [
        transfer for transfer in all_transfers
        if transfer.from_member_id == member.pk or transfer.to_member_id == member.pk
    ]


def _member_loan_original_borrower_id(loan, all_transfers):
    if not all_transfers:
        return loan.member_id
    if len(all_transfers) < PAGE_SIZE:
        return min(
            all_transfers, key=lambda transfer: (transfer.created_at, transfer.pk),
        ).from_member_id
    return selectors.loan_original_borrower_id(loan)


def _member_loan_approved_transfers(loan, all_transfers):
    if len(all_transfers) < PAGE_SIZE:
        return sorted(
            (transfer for transfer in all_transfers if transfer.status == "approved"),
            key=lambda transfer: (
                transfer.decided_at or transfer.created_at, transfer.created_at, transfer.pk,
            ),
        )
    return selectors.loan_approved_transfers(loan)


def _submit_member_loan_extension(request, loan, extension_form):
    if not extension_form.is_valid():
        raise ValidationError("Bitte die Verlängerung prüfen.")
    services.request_loan_extension(
        request, loan.pk, proposed_due_at=extension_form.cleaned_data["proposed_end"],
        expected=extension_form.cleaned_data["expected"],
    )


def _submit_member_loan_transfer_report(request, loan, can_report_transfer, transfer_form):
    if not can_report_transfer or not transfer_form.is_valid():
        raise ValidationError("Bitte die Angaben zur Weiterverleihung prüfen.")
    services.report_loan_transfer(
        request, loan.pk, to_member_id=transfer_form.cleaned_data["to_member"],
        expected=transfer_form.cleaned_data["expected"],
        note=transfer_form.cleaned_data["note"],
    )


def _submit_member_loan_transfer_cancel(request, loan, open_transfer, cancel_form):
    if open_transfer is None or not cancel_form.is_valid():
        raise ValidationError("Bitte den Abbruch prüfen.")
    if cancel_form.cleaned_data["transfer"] != open_transfer.pk:
        raise PermissionDenied
    services.cancel_loan_transfer(
        request, open_transfer.pk,
        expected=cancel_form.cleaned_data["expected"],
        reason=cancel_form.cleaned_data["reason"],
    )


def _submit_member_loan_action(request, loan, action, transfer_state, forms):
    open_transfer, can_report_transfer = transfer_state
    extension_form, transfer_form, cancel_form = forms
    if action == "extend":
        _submit_member_loan_extension(request, loan, extension_form)
    elif action == "report_transfer":
        _submit_member_loan_transfer_report(request, loan, can_report_transfer, transfer_form)
    elif action == "cancel_transfer":
        _submit_member_loan_transfer_cancel(request, loan, open_transfer, cancel_form)
    else:
        raise PermissionDenied


def _member_loan_open_transfer(transfers):
    return next(
        (transfer for transfer in transfers if transfer.status in ("pending", "accepted")),
        None,
    )


def _member_loan_forms(loan, request, action, target_choices, open_transfer):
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
    return extension_form, transfer_form, cancel_form


def _member_loan_can_report_transfer(is_current_borrower, loan, open_transfer, eligible):
    return bool(
        is_current_borrower and loan.status == "active"
        and open_transfer is None and eligible,
    )


def _member_loan_relief_transfers(member, transfers):
    return [
        transfer for transfer in transfers
        if transfer.status == "approved" and transfer.from_member_id == member.pk
    ]


def _member_loan_can_extend(loan, is_current_borrower, eligible):
    return is_current_borrower and selectors.member_can_extend_loan(loan, eligible=eligible)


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
    transfers = _member_loan_transfers(member, all_transfers)
    original_borrower_id = _member_loan_original_borrower_id(loan, all_transfers)
    issue_free_text_visible = member.pk == original_borrower_id
    is_current_borrower = role == "current"
    eligible = member_loans_eligible(member, timezone.localdate())
    open_transfer = _member_loan_open_transfer(transfers)
    error_message = ""
    action = request.POST.get("action") if request.method == "POST" else None
    search = request.GET.get("q", "").strip()[:120]
    if is_current_borrower:
        targets, target_choices = _member_target_choices(member, search)
    else:
        targets, target_choices = [], []
    extension_form, transfer_form, cancel_form = _member_loan_forms(
        loan, request, action, target_choices, open_transfer,
    )
    can_report_transfer = _member_loan_can_report_transfer(
        is_current_borrower, loan, open_transfer, eligible,
    )
    if request.method == "POST":
        if not is_current_borrower:
            raise PermissionDenied
        try:
            _submit_member_loan_action(
                request, loan, action,
                (open_transfer, can_report_transfer),
                (extension_form, transfer_form, cancel_form),
            )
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
    approved_transfers = _member_loan_approved_transfers(loan, all_transfers)
    extensions = Paginator(
        selectors.member_loan_extensions(loan, member, approved_transfers), PAGE_SIZE,
    ).get_page(request.GET.get("extensions"))
    relief_transfers = _member_loan_relief_transfers(member, transfers)
    can_extend = _member_loan_can_extend(loan, is_current_borrower, eligible)
    return render(request, "equipment/member_loan_detail.html", {
        "loan": loan,
        "viewer_member": member,
        "viewer_role": role,
        "is_current_borrower": is_current_borrower,
        "issue_free_text_visible": issue_free_text_visible,
        "issue_note_visible": issue_free_text_visible,
        "can_extend": can_extend,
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
