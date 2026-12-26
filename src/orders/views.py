"""Member self-service views for collective orders (#53-#57)."""
from uuid import uuid4

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods, require_safe

from . import access, audit_history, selectors, services
from .eligibility import eligibility_reason, member_orders_eligible
from .forms import OrderCancelForm, OrderConfirmForm, OrderCreateForm, OrderEditForm
from .models import Campaign, Order

PAGE_SIZE = 25


def _posted_quantities(products, data):
    return {str(row.pk): data.get(f"qty_{row.pk.hex}") for row in products}


def _member_replay_order(request, campaign_id):
    if request.method != "POST" or request.POST.get("action") != "order":
        return None
    submission_id = request.POST.get("submission_id")
    if not submission_id:
        return None
    campaign = selectors.campaign_for_replay(campaign_id)
    if campaign is None:
        return None
    quantities = _posted_quantities(list(selectors.campaign_products(campaign)), request.POST)
    try:
        return services.replay_own_order(request, campaign.pk, quantities, submission_id)
    except (PermissionDenied, ValidationError):
        return None


def _preview_json(preview, preview_token=""):  # nosec B107 - signed preview, not a password
    return {
        "rows": [
            {
                "product": row["product"].name,
                "unit": row["product"].unit.name,
                "quantity": row["quantity"],
                "unit_price": row["unit_price_label"],
                "line_total": row["line_total_label"],
                "error": row["error"],
            }
            for row in preview["rows"]
        ],
        "errors": preview["errors"],
        "has_errors": preview["has_errors"],
        "all_priced": preview["all_priced"],
        "total_label": preview["total_label"],
        "variable_pending": preview["variable_pending"],
        "preview_token": preview_token,
    }


def _preview_token_for(campaign, member, source, quantities, preview):
    if campaign.price_mode != "variable" or preview["has_errors"] or not preview["rows"]:
        return ""
    try:
        return services.issue_order_preview_token(campaign, member, source, quantities)
    except ValidationError:
        return ""


@never_cache
@require_safe
def campaign_list(request):
    member = access.current_member(request)
    if member is None:
        raise PermissionDenied
    reason = eligibility_reason(member, timezone.localdate())
    rows = selectors.open_member_campaigns() if not reason else Campaign.objects.none()
    page = Paginator(rows, PAGE_SIZE).get_page(request.GET.get("page"))
    campaigns = list(page)
    if campaigns:
        active_orders = {
            order.campaign_id: order
            for order in Order.objects.filter(
                member=member, campaign_id__in=[campaign.pk for campaign in campaigns],
            ).exclude(status="cancelled").select_related("campaign").order_by("created_at", "pk")
        }
        now = timezone.now()
        for campaign in campaigns:
            order = active_orders.get(campaign.pk)
            campaign.member_order = order
            campaign.member_order_editable = bool(
                order is not None
                and selectors.member_order_editable(order, member, now, eligible=not reason)
            )
    return render(request, "orders/campaign_list.html", {
        "page": page, "eligible": not reason, "eligibility_reason": reason,
    })


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def campaign_detail(request, campaign_id):
    replay = _member_replay_order(request, campaign_id)
    if replay is not None:
        messages.success(request, "Bestellung gespeichert.")
        return redirect("orders:order_detail", order_id=replay.pk)
    _member, eligibility, campaign, products, orderable = selectors.member_campaign_detail_queryset(
        request, campaign_id,
    )
    selectors.decorate_campaign_products(campaign, products)
    existing_order = selectors.active_member_order(_member, campaign)
    existing_order_editable = bool(
        existing_order is not None
        and selectors.member_order_editable(
            existing_order, _member, eligible=eligibility["eligible"],
        ),
    )
    if request.method == "POST" and existing_order is not None:
        messages.info(request, "Für diese Kampagne besteht bereits eine Bestellung.")
        return redirect(
            "orders:order_edit" if existing_order_editable else "orders:order_detail",
            order_id=existing_order.pk,
        )
    can_order = orderable and eligibility["eligible"] and existing_order is None
    form = OrderCreateForm(campaign, products, initial={"submission_id": uuid4()}, auto_id="order-form-%s")
    preview = selectors.preview_for_campaign(campaign, products, {})
    preview_token = ""  # nosec B105 - signed preview, not a password
    error_message = ""
    status_code = 200
    if request.method == "POST":
        action = request.POST.get("action")
        if action not in {"preview", "order"}:
            raise PermissionDenied
        if not can_order:
            raise PermissionDenied
        form = OrderCreateForm(campaign, products, request.POST, auto_id="order-form-%s")
        quantities = _posted_quantities(products, request.POST)
        if action == "preview":
            preview = selectors.preview_for_campaign(campaign, products, quantities)
            preview_token = _preview_token_for(campaign, _member, "member", quantities, preview)
            if request.headers.get("X-Order-Preview") == "1":
                response = JsonResponse(_preview_json(preview, preview_token))
                response["X-Order-Preview"] = "1"
                response["Cache-Control"] = "private, no-store"
                return response
        elif not form.is_valid():
            preview = selectors.preview_for_campaign(campaign, products, quantities)
            preview_token = _preview_token_for(campaign, _member, "member", quantities, preview)
            error_message = "Bitte die Mengen prüfen."
            status_code = 400
        else:
            try:
                order = services.create_own_order(
                    request, campaign.pk, form.quantities(),
                    submission_id=form.cleaned_data["submission_id"],
                    preview_token=request.POST.get("preview_token", ""),
                )
            except ValidationError as error:
                form.add_error(None, error)
                preview = selectors.preview_for_campaign(campaign, products, quantities)
                preview_token = _preview_token_for(campaign, _member, "member", quantities, preview)
                error_message = " ".join(error.messages)
                status_code = 400
            else:
                messages.success(request, "Bestellung gespeichert.")
                return redirect("orders:order_detail", order_id=order.pk)
    return render(request, "orders/campaign_detail.html", {
        "campaign": campaign, "products": products, "form": form, "preview": preview,
        "preview_token": preview_token,
        "eligible": eligibility["eligible"], "eligibility_reason": eligibility["eligibility_reason"],
        "orderable": orderable, "can_order": can_order, "error_message": error_message,
        "existing_order": existing_order, "existing_order_editable": existing_order_editable,
    }, status=status_code)


@never_cache
@require_safe
def my_orders(request):
    member = access.current_member(request)
    if member is None:
        raise PermissionDenied
    status = request.GET.get("status", "").strip()
    if status not in dict(Order.Status.choices):
        status = ""
    rows = selectors.own_orders(request)
    if status:
        rows = rows.filter(status=status)
    page = Paginator(rows, PAGE_SIZE).get_page(request.GET.get("page"))
    eligible = member_orders_eligible(member, timezone.localdate())
    for order in page:
        selectors.decorate_order(order)
        order.campaign_visible = eligible and order.campaign.visibility == "members"
    return render(request, "orders/my_orders.html", {
        "page": page, "status": status, "status_choices": Order.Status.choices,
        "query_params": f"status={status}" if status else "",
    })


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def order_detail(request, order_id):
    projection = selectors.member_order_projection(request, order_id)
    order = projection["order"]
    from fulfillment import selectors as fulfillment_selectors

    pickup = fulfillment_selectors.decorate_order_items(
        order, projection["items"], credits=projection.get("shortfall_credits", []),
    )
    projection["items"] = pickup["items"]
    projection["pickup"] = pickup
    cancel_form = OrderCancelForm(initial={"expected": order.revision}, auto_id="order-cancel-%s")
    confirm_form = OrderConfirmForm(initial={"expected": order.revision}, auto_id="order-confirm-%s")
    error_message = ""
    status_code = 200
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "cancel":
            cancel_form = OrderCancelForm(request.POST, auto_id="order-cancel-%s")
            if not cancel_form.is_valid() or not cancel_form.cleaned_data.get("confirm"):
                error_message = "Bitte die Stornierung ausdrücklich bestätigen."
                status_code = 400
            else:
                try:
                    services.cancel_own_order(
                        request, order.pk, expected=cancel_form.cleaned_data["expected"],
                        reason=cancel_form.cleaned_data.get("reason", ""),
                    )
                except ValidationError as error:
                    error_message = " ".join(error.messages)
                    status_code = 400
                else:
                    messages.success(request, "Bestellung storniert.")
                    return redirect("orders:order_detail", order_id=order.pk)
        elif action == "confirm":
            confirm_form = OrderConfirmForm(request.POST, auto_id="order-confirm-%s")
            if not confirm_form.is_valid() or not confirm_form.cleaned_data.get("confirm"):
                error_message = "Bitte den verbindlichen Endpreis und die Mengen ausdrücklich bestätigen."
                status_code = 400
            else:
                try:
                    services.confirm_own_order(
                        request, order.pk, expected=confirm_form.cleaned_data["expected"],
                        reason=confirm_form.cleaned_data.get("reason", ""),
                    )
                except ValidationError as error:
                    error_message = " ".join(error.messages)
                    status_code = 400
                else:
                    messages.success(request, "Bestellung verbindlich bestätigt.")
                    return redirect("orders:order_detail", order_id=order.pk)
        else:
            raise PermissionDenied
    audit_page, audit = audit_history.paginated_entries(
        request, selectors.order_audit(order), member_view=True,
    )
    return render(request, "orders/order_detail.html", {
        **projection, "cancel_form": cancel_form, "confirm_form": confirm_form,
        "error_message": error_message, "audit_page": audit_page, "audit": audit,
    }, status=status_code)


def _edit_preview_token(request, order, expected, quantities, *, admin):
    try:
        return services.order_amendment_preview(
            request, order.pk, expected, quantities, admin=admin,
        )["preview_token"]
    except ValidationError:
        return ""


@never_cache
@require_safe
def invoice(request, order_id):
    context = selectors.member_invoice_context(request, order_id)
    response = render(request, "orders/invoice.html", {**context, "admin_view": False})
    response["Cache-Control"] = "private, no-store"
    return response


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def order_edit(request, order_id):
    context = selectors.member_order_edit_context(request, order_id)
    order, campaign, products = context["order"], context["campaign"], context["products"]
    allow_zero = order.status == "confirmed"
    form = OrderEditForm(
        campaign, products, initial={"expected": order.revision},
        initial_quantities=context["quantities"], allow_zero=allow_zero,
        auto_id="order-edit-%s",
    )
    preview = (
        services.confirmed_order_preview(order, context["quantities"])
        if order.status == "confirmed" else context["preview"]
    )
    preview_token = _edit_preview_token(
        request, order, order.revision, context["quantities"], admin=False,
    )
    error_message = ""
    status_code = 200
    if request.method == "POST":
        action = request.POST.get("action", "save")
        if action not in {"preview", "save"}:
            raise PermissionDenied
        form = OrderEditForm(
            campaign, products, request.POST, initial_quantities=context["quantities"],
            allow_zero=allow_zero, auto_id="order-edit-%s",
        )
        quantities = _posted_quantities(products, request.POST)

        def edit_preview(values):
            if order.status == "confirmed":
                return services.confirmed_order_preview(order, values)
            return selectors.preview_for_campaign(campaign, products, values)

        if not form.is_valid():
            error_message = "Bitte die Mengen prüfen."
            preview = edit_preview(quantities)
            status_code = 400
        elif action == "preview":
            normalized = form.quantities()
            preview = edit_preview(normalized)
            preview_token = _edit_preview_token(
                request, order, form.cleaned_data["expected"], normalized, admin=False,
            )
        else:
            normalized = form.quantities()
            try:
                services.update_own_order(
                    request, order.pk, expected=form.cleaned_data["expected"],
                    quantities=normalized, reason=form.cleaned_data.get("reason", ""),
                    preview_token=request.POST.get("preview_token", ""),
                )
            except ValidationError as error:
                form.add_error(None, error)
                error_message = " ".join(error.messages)
                preview = edit_preview(normalized)
                preview_token = _edit_preview_token(
                    request, order, form.cleaned_data["expected"], normalized, admin=False,
                )
                status_code = 400
            else:
                messages.success(request, "Bestellung geändert.")
                return redirect("orders:order_detail", order_id=order.pk)
    return render(request, "orders/order_edit.html", {
        "order": order, "campaign": campaign, "products": products, "form": form,
        "preview": preview, "preview_token": preview_token, "error_message": error_message,
    }, status=status_code)
