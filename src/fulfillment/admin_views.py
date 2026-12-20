"""Authorized supplier ordering, goods receipt, pickup notices and print/export (#64/#65)."""
from urllib.parse import urlencode

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from members import audit_history as member_audit_history
from members import member_admin
from orders.models import Campaign

from . import access, audit_history, export, selectors, services
from .forms import (
    GoodsReceiptCorrectionForm,
    GoodsReceiptForm,
    ManualNoticeCompleteForm,
    SupplierOrderCorrectionForm,
    SupplierOrderCreateForm,
)

PAGE_SIZE = selectors.PAGE_SIZE
DETAIL_PAGE_SIZE = selectors.DETAIL_PAGE_SIZE
REASON_MAX_LENGTH = 300


def _require_manage_any(request):
    return access.require_any_manage(request)


def _error_text(error):
    return " ".join(error.messages)


def _campaign_choices(request, scope):
    return list(Campaign.objects.filter(access.scope_filter(scope)).order_by(
        "-created_at", "-pk",
    )[:selectors.MAX_CAMPAIGN_CHOICES])


def _display_scopes(request):
    return member_admin.detail_display_scopes(request) if request.method in {"GET", "HEAD"} else None


def _attach_supplier_actor_labels(request, order, receipts, corrections, display_scopes=None):
    actors = {}
    if order.confirmed_by_id and order.confirmed_by:
        actors[order.confirmed_by_id] = order.confirmed_by
    for item in (*receipts, *corrections):
        if item.actor_id and item.actor:
            actors[item.actor_id] = item.actor
    labels = member_audit_history.actor_labels(
        request, actors, display_scopes=display_scopes,
    )
    order.confirmed_by_label = labels.get(order.confirmed_by_id, f"Konto #{order.confirmed_by_id}")
    for item in (*receipts, *corrections):
        item.actor_label = labels.get(item.actor_id, f"Konto #{item.actor_id}")


def _confirmed(form, message):
    if not form.is_valid() or not form.cleaned_data.get("confirm"):
        form.add_error(None, message)
        raise ValidationError(message)
    return form.cleaned_data


@never_cache
@require_safe
def index(request):
    scope = _require_manage_any(request)
    orders = selectors.supplier_order_queryset(request)
    supplier_order_count = orders.count()
    recent_orders = list(orders[:5])
    member_scopes = access.member_scope_projection(request)
    has_member_scope = access.member_scope_has_any(member_scopes)
    pending_notices = selectors.pending_manual_notice_count(
        request, known_grant=True, scopes=scope, scopes_resolved=True,
        member_scopes=member_scopes,
    )
    eligible_count = selectors.eligible_campaigns(request).count()
    return render(request, "fulfillment/index.html", {
        "supplier_order_count": supplier_order_count,
        "recent_orders": recent_orders,
        "pending_notices": pending_notices,
        "has_member_scope": has_member_scope,
        "eligible_count": eligible_count,
        "can_create": eligible_count > 0,
    })


@never_cache
@require_safe
def supplier_order_list(request):
    _require_manage_any(request)
    scope = access.scopes(request)
    campaign_id = request.GET.get("campaign", "")[:36].strip()
    search = request.GET.get("q", "")[:120].strip()
    error_message = ""
    status_code = 200
    try:
        rows = selectors.supplier_order_queryset(
            request, campaign_id=campaign_id, search=search,
        )
    except ValidationError as error:
        error_message = _error_text(error)
        status_code = 400
        rows = selectors.supplier_order_queryset(request)
    page = Paginator(rows, PAGE_SIZE).get_page(request.GET.get("page"))
    campaign_options = _campaign_choices(request, scope)
    query = urlencode({key: value for key, value in (
        ("campaign", campaign_id), ("q", search),
    ) if value})
    return render(request, "fulfillment/supplier_order_list.html", {
        "page": page, "campaign_id": campaign_id, "search": search,
        "campaign_choices": campaign_options, "query_params": query,
        "error_message": error_message,
    }, status=status_code)



@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def supplier_order_create(request):
    _require_manage_any(request)
    error_message = ""
    status_code = 200
    form = None
    rebuild_form = False
    campaign_id = request.GET.get("campaign", "")[:36].strip()
    supplier_name = request.GET.get("supplier", "")[:160].strip()
    posted_reason = ""
    if request.method == "POST":
        form = SupplierOrderCreateForm(request.POST)
        campaign_id = str(form.data.get("campaign", ""))[:36].strip()
        supplier_name = str(form.data.get("supplier", ""))[:160].strip()
        raw_reason = str(form.data.get("reason", ""))
        posted_reason = raw_reason if len(raw_reason) <= REASON_MAX_LENGTH else ""
        if form.is_valid():
            data = form.cleaned_data
            try:
                order = services.create_supplier_order(
                    request, data["campaign"], data["supplier"],
                    submission_id=data["submission_id"], reason=data.get("reason", ""),
                    preview_digest=data.get("preview_digest"),
                    expected_campaign_revision=data["expected_campaign_revision"],
                )
            except ValidationError as error:
                form.add_error(None, error)
                error_message = _error_text(error)
                status_code = 400
                rebuild_form = True
            else:
                messages.success(request, "Lieferantenbestellung bestätigt.")
                return redirect("fulfillment_admin:supplier_order_detail", supplier_order_id=order.pk)
        else:
            error_message = " ".join(
                message for messages in form.errors.values() for message in messages
            ) or "Bitte Angaben prüfen."
            status_code = 400
            rebuild_form = True
    try:
        preview = selectors.aggregation_preview(
            request, campaign_id=campaign_id, supplier_name=supplier_name,
        )
    except ValidationError as error:
        error_message = error_message or _error_text(error)
        status_code = 400 if request.method == "GET" else status_code
        preview = selectors.aggregation_preview(request)
    preview["existing_order"] = (
        preview["latest_orders"].get(preview["supplier_name"])
        if preview["supplier_name"] else None
    )
    if ((form is None or rebuild_form) and preview["campaign"]
            and preview["supplier_name"] and preview["selected_lines"]):
        initial = {
            "campaign": preview["campaign"].pk,
            "supplier": preview["supplier_name"],
            "expected_campaign_revision": preview["campaign"].revision,
            "preview_digest": preview["preview_digest"],
        }
        if rebuild_form and posted_reason:
            initial["reason"] = posted_reason
        form = SupplierOrderCreateForm(initial=initial)
    elif rebuild_form:
        form = None
    return render(request, "fulfillment/supplier_order_create.html", {
        **preview,
        "form": form,
        "error_message": error_message,
    }, status=status_code)

def _supplier_order_forms(lines):
    return {
        "receipt_form": GoodsReceiptForm(lines),
        "receipt_correction_form": GoodsReceiptCorrectionForm(lines),
        "supplier_correction_form": SupplierOrderCorrectionForm(lines),
    }


def _apply_supplier_order_action(request, order, lines, forms):
    action = request.POST.get("action")
    if action == "record_receipt":
        form = forms["receipt_form"] = GoodsReceiptForm(lines, request.POST)
        data = _confirmed(form, "Bitte den Wareneingang ausdrücklich dokumentieren.")
        services.record_goods_receipt(
            request, order.pk, form.entries(), note=data.get("note", ""),
            submission_id=data["submission_id"],
        )
    elif action == "correct_receipt":
        form = forms["receipt_correction_form"] = GoodsReceiptCorrectionForm(lines, request.POST)
        data = _confirmed(form, "Bitte die Korrektur ausdrücklich bestätigen.")
        services.correct_goods_receipt(
            request, order.pk, form.entries(), reason=data["reason"],
            submission_id=data["submission_id"],
        )
    elif action == "correct_supplier_order":
        form = forms["supplier_correction_form"] = SupplierOrderCorrectionForm(lines, request.POST)
        data = _confirmed(form, "Bitte die Bestellmengen-Korrektur ausdrücklich bestätigen.")
        services.correct_supplier_order(
            request, order.pk, form.entries(), reason=data["reason"],
            submission_id=data["submission_id"],
        )
    else:
        raise PermissionDenied


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def supplier_order_detail(request, supplier_order_id):
    detail = selectors.supplier_order_detail(request, supplier_order_id)
    order = detail["supplier_order"]
    lines = detail["lines"]
    forms = _supplier_order_forms(lines)
    error_message = ""
    status_code = 200
    if request.method == "POST":
        try:
            _apply_supplier_order_action(request, order, lines, forms)
        except ValidationError as error:
            error_message = _error_text(error)
            status_code = 400
            detail = selectors.supplier_order_detail(request, order.pk)
            order = detail["supplier_order"]
            lines = detail["lines"]
            # Keep the posted form bound for field-level errors.
            action = request.POST.get("action")
            if action == "record_receipt":
                forms["receipt_form"] = GoodsReceiptForm(lines, request.POST)
            elif action == "correct_receipt":
                forms["receipt_correction_form"] = GoodsReceiptCorrectionForm(lines, request.POST)
            elif action == "correct_supplier_order":
                forms["supplier_correction_form"] = SupplierOrderCorrectionForm(lines, request.POST)
        else:
            messages.success(request, "Lieferantenbestellung aktualisiert.")
            return redirect("fulfillment_admin:supplier_order_detail", supplier_order_id=order.pk)
    receipt_page = Paginator(detail["receipts"], DETAIL_PAGE_SIZE).get_page(
        request.GET.get("receipt_page"),
    )
    correction_page = Paginator(detail["corrections"], DETAIL_PAGE_SIZE).get_page(
        request.GET.get("correction_page"),
    )
    display_scopes = _display_scopes(request)
    audit_page, audit = audit_history.paginated_entries(
        request, detail["audit_queryset"], display_scopes=display_scopes,
    )
    receipts = list(receipt_page)
    corrections = list(correction_page)
    _attach_supplier_actor_labels(
        request, order, receipts, corrections, display_scopes=display_scopes,
    )
    return render(request, "fulfillment/supplier_order_detail.html", {
        "supplier_order": order, "lines": lines, "totals": detail["totals"],
        "receipt_page": receipt_page, "correction_page": correction_page,
        "audit_page": audit_page, "audit": audit,
        "error_message": error_message, **forms,
    }, status=status_code)


@never_cache
@csrf_protect
@require_POST
def supplier_order_export(request, supplier_order_id):
    try:
        content = export.supplier_order_csv(request, supplier_order_id)
    except ValidationError as error:
        return render(request, "orders/export_error.html", {
            "message": _error_text(error),
            "back_url": reverse("fulfillment_admin:supplier_order_detail",
                                kwargs={"supplier_order_id": supplier_order_id}),
        }, status=400)
    response = HttpResponse(content, content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="lieferantenbestellung.csv"'
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response


@never_cache
@require_safe
def supplier_order_print(request, supplier_order_id):
    detail = selectors.supplier_order_detail(request, supplier_order_id)
    return render(request, "fulfillment/supplier_order_print.html", {
        "supplier_order": detail["supplier_order"],
        "lines": detail["lines"],
        "totals": detail["totals"],
    })


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def notice_list(request):
    _require_manage_any(request)
    error_message = ""
    status_code = 200
    if request.method == "POST":
        form = ManualNoticeCompleteForm(request.POST)
        if not form.is_valid():
            error_message = "Bitte Nachweis und Bestätigung prüfen."
            status_code = 400
        elif not form.cleaned_data.get("confirm"):
            error_message = "Bitte die Dokumentation ausdrücklich bestätigen."
            status_code = 400
        else:
            try:
                services.complete_manual_notice(
                    request, form.cleaned_data["notice"],
                    expected=form.cleaned_data["expected"], note=form.cleaned_data["note"],
                )
            except ValidationError as error:
                error_message = _error_text(error)
                status_code = 400
            else:
                messages.success(request, "Abholmitteilung dokumentiert.")
                return redirect("fulfillment_admin:notice_list")
    rows = selectors.visible_manual_notices(request)
    page = Paginator(rows, PAGE_SIZE).get_page(request.GET.get("page"))
    page.object_list = list(page.object_list)
    for notice in page.object_list:
        notice.manual_status = selectors.manual_notice_status(notice)
    return render(request, "fulfillment/notice_list.html", {
        "page": page, "error_message": error_message,
    }, status=status_code)
