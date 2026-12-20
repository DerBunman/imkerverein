"""Authorized administration for collective order campaigns (#53-#57)."""
from urllib.parse import urlencode
from uuid import uuid4

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from fulfillment import forms as fulfillment_forms
from fulfillment import selectors as fulfillment_selectors
from fulfillment import services as fulfillment_services
from members import audit_history as member_audit_history
from members import member_admin

from . import access, audit_history, export, selectors, services
from .forms import (
    AdminOrderCancelForm,
    AdminOrderEditForm,
    CampaignCancelForm,
    CampaignForm,
    CampaignProductForm,
    CatalogForm,
    OrderConfirmForm,
    OrderCreateForm,
    PickupForm,
    RevisionConfirmForm,
)
from .models import Campaign, CampaignProduct, Order
from .views import _posted_quantities, _preview_json

PAGE_SIZE = 25
DETAIL_PAGE_SIZE = 20


def _require_global(request):
    if access.scopes(request) is not None:
        raise PermissionDenied


def _campaign_form_data(cleaned):
    return {key: cleaned.get(key) for key in (
        "title", "description", "visibility", "price_mode", "order_opens_at", "order_closes_at",
        "payment_due_mode", "payment_due_on", "payment_due_days",
    )}


def _product_form_data(cleaned):
    return {
        "product": cleaned.get("product"),
        "fixed_unit_price_cents": cleaned.get("fixed_price"),
        "min_quantity": cleaned.get("min_quantity"),
        "max_quantity": cleaned.get("max_quantity"),
        "position": cleaned.get("position"),
        "tiers": cleaned.get("tiers"),
    }


@never_cache
@require_safe
def index(request):
    if not access.can_manage_any(request):
        raise PermissionDenied
    scope = access.scopes(request)
    campaigns = Campaign.objects.filter(access.scope_filter(scope))
    counts = campaigns.aggregate(
        total=Count("pk"),
        open=Count("pk", filter=Q(status="open")),
        draft=Count("pk", filter=Q(status="draft")),
    )
    action_campaigns = list(selectors.action_campaigns(request, scopes=scope)[:25])
    pending = selectors.pending_admin_count(request, scopes=scope)
    member_scopes = selectors.member_scope_projection(request)
    return render(request, "orders/admin_index.html", {
        "counts": counts, "action_campaigns": action_campaigns, "pending": pending,
        "can_global": scope is None, "has_member_scope": selectors.member_scope_has_any(member_scopes),
    })


# --- Catalog ------------------------------------------------------------------


def _kind_or_404(kind):
    if kind not in selectors.CATALOG_MODELS:
        raise Http404
    return kind


@never_cache
@require_safe
def catalog_list(request, kind):
    _require_global(request)
    _kind_or_404(kind)
    search = request.GET.get("q", "")[:120].strip()
    include_inactive = request.GET.get("inactive") == "1"
    rows = selectors.catalog_queryset(kind, search=search, include_inactive=include_inactive)
    page = Paginator(rows, PAGE_SIZE).get_page(request.GET.get("page"))
    query = urlencode({key: value for key, value in (("q", search), ("inactive", "1" if include_inactive else "")) if value})
    return render(request, "orders/catalog_list.html", {
        "kind": kind, "page": page, "search": search, "include_inactive": include_inactive,
        "query_params": query, "label": selectors.CATALOG_LABELS[kind],
        "singular": selectors.CATALOG_SINGULAR[kind],
    })


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def catalog_create(request, kind):
    _require_global(request)
    _kind_or_404(kind)
    form = CatalogForm(
        kind, request.POST if request.method == "POST" else None,
        initial={"is_active": True}, auto_id="catalog-form-%s",
    )
    if request.method == "POST" and form.is_valid():
        try:
            services.create_catalog(request, kind, {
                key: value for key, value in form.cleaned_data.items() if key != "expected"
            })
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, f"{selectors.CATALOG_SINGULAR[kind]} angelegt.")
            return redirect("orders_admin:catalog_list", kind=kind)
    return render(request, "orders/catalog_form.html", {
        "form": form, "kind": kind, "create": True,
        "singular": selectors.CATALOG_SINGULAR[kind],
    }, status=400 if request.method == "POST" else 200)


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def catalog_edit(request, kind, entity_id):
    _require_global(request)
    _kind_or_404(kind)
    model = selectors.CATALOG_MODELS[kind]
    obj = get_object_or_404(model, pk=entity_id)
    initial = {"expected": obj.revision}
    for field in selectors.CATALOG_FIELDS[kind]:
        value = getattr(obj, field)
        initial[field] = value.pk if hasattr(value, "pk") else value
    form = CatalogForm(
        kind, request.POST if request.method == "POST" else None,
        initial=initial, obj=obj, auto_id="catalog-form-%s",
    )
    if request.method == "POST" and form.is_valid():
        try:
            services.update_catalog(
                request, kind, obj.pk, form.cleaned_data["expected"],
                {key: value for key, value in form.cleaned_data.items() if key != "expected"},
            )
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, f"{selectors.CATALOG_SINGULAR[kind]} gespeichert.")
            return redirect("orders_admin:catalog_list", kind=kind)
    audit_page, audit = audit_history.paginated_entries(
        request, selectors.catalog_audit(kind, obj),
    )
    return render(request, "orders/catalog_form.html", {
        "form": form, "kind": kind, "create": False, "object": obj,
        "singular": selectors.CATALOG_SINGULAR[kind], "audit_page": audit_page, "audit": audit,
    }, status=400 if request.method == "POST" else 200)


# --- Campaigns ----------------------------------------------------------------


@never_cache
@require_safe
def campaign_list(request):
    search = request.GET.get("q", "")[:120].strip()
    status = request.GET.get("status", "").strip()
    if status not in dict(Campaign.Status.choices):
        status = ""
    action_only = request.GET.get("action") == "1"
    rows = selectors.admin_campaigns(
        request, search=search, status=status, action_only=action_only,
    )
    page = Paginator(rows, PAGE_SIZE).get_page(request.GET.get("page"))
    query = urlencode({key: value for key, value in (
        ("q", search), ("status", status), ("action", "1" if action_only else ""),
    ) if value})
    return render(request, "orders/admin_campaign_list.html", {
        "page": page, "search": search, "status": status, "query_params": query,
        "status_choices": Campaign.Status.choices, "action_only": action_only,
        "can_create": access.scopes(request) is None,
    })


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def campaign_create(request):
    _require_global(request)
    form = CampaignForm(
        request.POST if request.method == "POST" else None, auto_id="campaign-form-%s",
    )
    if request.method == "POST" and form.is_valid():
        try:
            campaign = services.create_campaign(request, _campaign_form_data(form.cleaned_data))
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Kampagne als Entwurf angelegt.")
            return redirect("orders_admin:campaign_detail", campaign_id=campaign.pk)
    return render(request, "orders/campaign_form.html", {
        "form": form, "create": True,
    }, status=400 if request.method == "POST" else 200)


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def campaign_edit(request, campaign_id):
    campaign = selectors.admin_campaign(request, campaign_id)
    if campaign.status != "draft":
        raise PermissionDenied
    form = CampaignForm(
        request.POST if request.method == "POST" else None, campaign=campaign,
        initial=CampaignForm.initial_for(campaign), auto_id="campaign-form-%s",
    )
    if request.method == "POST" and form.is_valid():
        try:
            services.update_campaign(
                request, campaign.pk, form.cleaned_data["expected"],
                _campaign_form_data(form.cleaned_data),
            )
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Kampagne gespeichert.")
            return redirect("orders_admin:campaign_detail", campaign_id=campaign.pk)
    return render(request, "orders/campaign_form.html", {
        "form": form, "create": False, "campaign": campaign,
    }, status=400 if request.method == "POST" else 200)


def _confirmed_form(form, message):
    if not form.is_valid() or not form.cleaned_data.get("confirm"):
        raise ValidationError(message)
    return form.cleaned_data


def _run_campaign_status_action(request, campaign, action, expected):
    handlers = {
        "publish": services.publish_campaign,
        "close": services.close_campaign,
        "finalize": services.finalize_campaign_prices,
        "fulfilling": services.start_fulfilling,
        "complete": services.complete_campaign,
    }
    handlers[action](request, campaign.pk, expected)


def _apply_campaign_action(request, campaign):
    action = request.POST.get("action")
    if action in {"publish", "close", "finalize", "fulfilling", "complete"}:
        form = RevisionConfirmForm(request.POST, auto_id=f"{action}-%s")
        data = _confirmed_form(form, "Bitte die Aktion ausdrücklich bestätigen.")
        _run_campaign_status_action(request, campaign, action, data["expected"])
    elif action == "cancel":
        form = CampaignCancelForm(request.POST, auto_id="campaign-cancel-%s")
        data = _confirmed_form(form, "Bitte Grund und Bestätigung angeben.")
        services.cancel_campaign(request, campaign.pk, data["expected"], data["reason"])
    elif action == "remove_product":
        form = RevisionConfirmForm(request.POST, auto_id="product-remove-%s")
        data = _confirmed_form(form, "Bitte das Entfernen ausdrücklich bestätigen.")
        services.remove_campaign_product(
            request, campaign.pk, request.POST.get("product", ""), data["expected"],
        )
    else:
        raise PermissionDenied


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def campaign_detail(request, campaign_id):
    context = selectors.admin_campaign_detail_context(request, campaign_id)
    campaign = context["campaign"]
    error_message = ""
    status_code = 200
    if request.method == "POST":
        try:
            _apply_campaign_action(request, campaign)
        except ValidationError as error:
            error_message = " ".join(error.messages)
            status_code = 400
            context = selectors.admin_campaign_detail_context(request, campaign.pk)
            campaign = context["campaign"]
        else:
            messages.success(request, "Kampagne aktualisiert.")
            return redirect("orders_admin:campaign_detail", campaign_id=campaign.pk)
    member_scopes = selectors.member_scope_projection(request)
    has_member_scope = selectors.member_scope_has_any(member_scopes)
    visible_members = selectors.visible_members_from_scopes(member_scopes)
    audit_page, audit = audit_history.paginated_entries(
        request, selectors.campaign_audit(campaign, visible_members=visible_members),
    )
    orders_count = (
        Order.objects.filter(campaign=campaign, member__in=visible_members).count()
        if has_member_scope else None
    )
    if not any(value is None for value in member_scopes.values()):
        for entry in audit:
            entry["notes"] = [
                note for note in entry["notes"] if note["label"] != "Unbestätigte Reservierungen"
            ]
    return render(request, "orders/admin_campaign_detail.html", {
        **context, "audit_page": audit_page, "audit": audit,
        "error_message": error_message, "has_member_scope": has_member_scope,
        "orders_count": orders_count,
    }, status=status_code)


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def campaign_product_create(request, campaign_id):
    campaign = selectors.admin_campaign(request, campaign_id)
    if campaign.status != "draft":
        raise PermissionDenied
    form = CampaignProductForm(
        campaign, request.POST if request.method == "POST" else None,
        initial={"expected": campaign.revision}, auto_id="product-form-%s",
    )
    if request.method == "POST" and form.is_valid():
        try:
            services.add_campaign_product(
                request, campaign.pk, form.cleaned_data["expected"], _product_form_data(form.cleaned_data),
            )
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Produkt zur Kampagne hinzugefügt.")
            return redirect("orders_admin:campaign_detail", campaign_id=campaign.pk)
    return render(request, "orders/campaign_product_form.html", {
        "form": form, "campaign": campaign, "create": True,
    }, status=400 if request.method == "POST" else 200)


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def campaign_product_edit(request, campaign_id, row_id):
    campaign = selectors.admin_campaign(request, campaign_id)
    if campaign.status != "draft":
        raise PermissionDenied
    row = get_object_or_404(CampaignProduct, pk=row_id, campaign=campaign)
    form = CampaignProductForm(
        campaign, request.POST if request.method == "POST" else None,
        obj=row, initial={"expected": campaign.revision}, auto_id="product-form-%s",
    )
    if request.method == "POST" and form.is_valid():
        try:
            services.update_campaign_product(
                request, campaign.pk, row.pk, form.cleaned_data["expected"],
                _product_form_data(form.cleaned_data),
            )
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Kampagnenprodukt gespeichert.")
            return redirect("orders_admin:campaign_detail", campaign_id=campaign.pk)
    return render(request, "orders/campaign_product_form.html", {
        "form": form, "campaign": campaign, "create": False, "row": row,
    }, status=400 if request.method == "POST" else 200)


# --- Orders -------------------------------------------------------------------


@never_cache
@require_safe
def order_list(request):
    filters = {
        "q": request.GET.get("q", "")[:120].strip(),
        "campaign": request.GET.get("campaign", "")[:36].strip(),
        "status": request.GET.get("status", "").strip(),
        "payment": request.GET.get("payment", "all").strip() or "all",
        "pickup": request.GET.get("pickup", "").strip(),
    }
    if filters["status"] not in dict(Order.Status.choices):
        filters["status"] = ""
    if filters["pickup"] not in dict(Order.PickupStatus.choices):
        filters["pickup"] = ""
    if filters["payment"] not in {"all", "paid", "open", "overdue", "reserved"}:
        filters["payment"] = "all"
    error_message = ""
    status_code = 200
    try:
        scopes = access.scopes(request)
        member_scopes = selectors.member_scope_projection(request)
        rows = selectors.admin_order_queryset(
            request, scopes, member_scopes,
            campaign_id=filters["campaign"], search=filters["q"],
            status=filters["status"], payment=filters["payment"], pickup=filters["pickup"],
        )
    except ValidationError as error:
        error_message = " ".join(error.messages)
        status_code = 400
        rows = Order.objects.none()
        scopes = access.scopes(request)
    page = Paginator(rows, PAGE_SIZE).get_page(request.GET.get("page"))
    for order in page:
        selectors.decorate_order(order)
    campaign_choices = (Campaign.objects.filter(access.scope_filter(scopes))
                        .order_by("title", "pk")[:200] if scopes is None or scopes else [])
    query = urlencode({key: value for key, value in filters.items() if value and not (key == "payment" and value == "all")})
    return render(request, "orders/admin_order_list.html", {
        "page": page, "filters": filters, "query_params": query,
        "status_choices": Order.Status.choices,
        "pickup_choices": Order.PickupStatus.choices,
        "payment_choices": (("all", "Alle"), ("paid", "Bezahlt"), ("open", "Offen"),
                            ("overdue", "Überfällig"), ("reserved", "Unverbindlich reserviert")),
        "campaign_choices": campaign_choices, "error_message": error_message,
    }, status=status_code)


def _initial_order_forms(order, items):
    return {
        "confirm_form": OrderConfirmForm(initial={"expected": order.revision}, auto_id="admin-confirm-%s"),
        "cancel_form": AdminOrderCancelForm(initial={"expected": order.revision}, auto_id="admin-cancel-%s"),
        "ready_form": PickupForm(initial={"expected": order.revision}, auto_id="admin-ready-%s"),
        "collected_form": PickupForm(initial={"expected": order.revision}, auto_id="admin-collected-%s"),
        "pickup_form": fulfillment_forms.OrderPickupForm(
            items, initial={"expected": order.revision}, auto_id="admin-pickup-%s",
        ),
        "pickup_correction_form": fulfillment_forms.OrderPickupCorrectionForm(
            items, initial={"expected": order.revision}, auto_id="admin-pickup-correct-%s",
        ),
    }


def _apply_order_action(request, order, forms, items):
    action = request.POST.get("action")
    if action == "confirm":
        form = forms["confirm_form"] = OrderConfirmForm(request.POST, auto_id="admin-confirm-%s")
        data = _confirmed_form(form, "Bitte die Bestätigung ausdrücklich abschließen.")
        services.confirm_offline_order(
            request, order.pk, data["expected"], reason=data.get("reason", ""),
        )
    elif action == "cancel":
        form = forms["cancel_form"] = AdminOrderCancelForm(request.POST, auto_id="admin-cancel-%s")
        data = _confirmed_form(form, "Bitte Grund und Bestätigung angeben.")
        services.cancel_offline_order(request, order.pk, data["expected"], data["reason"])
    elif action == "ready":
        form = forms["ready_form"] = PickupForm(request.POST, auto_id="admin-ready-%s")
        data = _confirmed_form(form, "Bitte die Aktion ausdrücklich bestätigen.")
        services.mark_pickup_ready(request, order.pk, data["expected"])
    elif action == "collected":
        form = forms["collected_form"] = PickupForm(request.POST, auto_id="admin-collected-%s")
        data = _confirmed_form(form, "Bitte die Abholung ausdrücklich bestätigen.")
        services.mark_collected(request, order.pk, data["expected"], note=data.get("note", ""))
    elif action == "pickup":
        form = forms["pickup_form"] = fulfillment_forms.OrderPickupForm(
            items, request.POST, auto_id="admin-pickup-%s",
        )
        data = _confirmed_form(form, "Bitte die Übergabe / Abholung ausdrücklich dokumentieren.")
        fulfillment_services.record_pickup(
            request, order.pk, expected=data["expected"], quantities=form.entries(),
            note=data.get("note", ""), submission_id=data["submission_id"],
        )
    elif action == "pickup_correct":
        form = forms["pickup_correction_form"] = fulfillment_forms.OrderPickupCorrectionForm(
            items, request.POST, auto_id="admin-pickup-correct-%s",
        )
        data = _confirmed_form(form, "Bitte Grund und Bestätigung der Abholkorrektur angeben.")
        fulfillment_services.correct_pickup(
            request, order.pk, expected=data["expected"], deltas=form.entries(),
            reason=data["reason"], submission_id=data["submission_id"],
        )
    else:
        raise PermissionDenied


def _attach_order_actor_labels(request, order, pickups, display_scopes=None):
    actors = {}
    for attribute in ("created_by", "confirmed_by", "cancelled_by", "fulfilled_by"):
        user = getattr(order, attribute, None)
        if user is not None:
            actors[user.pk] = user
    for pickup in pickups:
        if pickup.actor_id and pickup.actor:
            actors[pickup.actor_id] = pickup.actor
    labels = member_audit_history.actor_labels(request, actors, display_scopes=display_scopes)
    order.created_by_label = labels.get(order.created_by_id, f"Konto #{order.created_by_id}")
    for attribute in ("confirmed_by", "cancelled_by", "fulfilled_by"):
        user_id = getattr(order, f"{attribute}_id")
        setattr(order, f"{attribute}_label", labels.get(user_id, f"Konto #{user_id}") if user_id else "")
    for pickup in pickups:
        pickup.actor_label = labels.get(pickup.actor_id, f"Konto #{pickup.actor_id}")


def _admin_order_detail_context(request, order_id):
    context = selectors.admin_order_detail_context(request, order_id)
    order = context["order"]
    pickup = fulfillment_selectors.decorate_order_items(order, context["items"])
    context["items"] = pickup["items"]
    context["pickup_projection"] = pickup
    context["notice"] = fulfillment_selectors.notice_for_order(order)
    context["notice_status"] = fulfillment_selectors.notice_status(context["notice"])
    context["can_record_pickup"] = order.status == "confirmed" and order.pickup_status == "ready"
    context["can_correct_pickup"] = order.status == "fulfilled" or (
        order.status == "confirmed" and order.pickup_status == "ready"
    )
    return context


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def order_detail(request, order_id):
    context = _admin_order_detail_context(request, order_id)
    order = context["order"]
    items = context["items"]
    forms = _initial_order_forms(order, items)
    error_message = ""
    status_code = 200
    if request.method == "POST":
        try:
            _apply_order_action(request, order, forms, items)
        except ValidationError as error:
            error_message = " ".join(error.messages)
            status_code = 400
            context = _admin_order_detail_context(request, order.pk)
            order = context["order"]
            items = context["items"]
            action = request.POST.get("action")
            if action == "pickup":
                forms["pickup_form"] = fulfillment_forms.OrderPickupForm(
                    items, request.POST, auto_id="admin-pickup-%s",
                )
            elif action == "pickup_correct":
                forms["pickup_correction_form"] = fulfillment_forms.OrderPickupCorrectionForm(
                    items, request.POST, auto_id="admin-pickup-correct-%s",
                )
        else:
            messages.success(request, "Bestellung aktualisiert.")
            return redirect("orders_admin:order_detail", order_id=order.pk)
    display_scopes = (
        member_admin.detail_display_scopes(request) if request.method in {"GET", "HEAD"} else None
    )
    audit_page, audit = audit_history.paginated_entries(
        request, selectors.order_audit(order), display_scopes=display_scopes,
    )
    pickup_page = Paginator(
        fulfillment_selectors.pickup_history(order), DETAIL_PAGE_SIZE,
    ).get_page(request.GET.get("pickup_page"))
    pickups = list(pickup_page)
    _attach_order_actor_labels(request, order, pickups, display_scopes=display_scopes)
    return render(request, "orders/admin_order_detail.html", {
        **context, **forms, "error_message": error_message, "audit_page": audit_page, "audit": audit,
        "pickup_page": pickup_page,
    }, status=status_code)


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def order_edit(request, order_id):
    context = selectors.admin_order_edit_context(request, order_id)
    order, campaign, products = context["order"], context["campaign"], context["products"]
    form = AdminOrderEditForm(
        campaign, products, initial={"expected": order.revision},
        initial_quantities=context["quantities"], auto_id="admin-edit-%s",
    )
    preview = context["preview"]
    error_message = ""
    status_code = 200
    if request.method == "POST":
        form = AdminOrderEditForm(
            campaign, products, request.POST, initial_quantities=context["quantities"],
            auto_id="admin-edit-%s",
        )
        quantities = _posted_quantities(products, request.POST)
        if not form.is_valid():
            error_message = "Bitte die Mengen und den Grund prüfen."
            preview = selectors.preview_for_campaign(campaign, products, quantities)
            status_code = 400
        else:
            try:
                services.update_offline_order(
                    request, order.pk, expected=form.cleaned_data["expected"],
                    quantities=form.quantities(), reason=form.cleaned_data["reason"],
                )
            except ValidationError as error:
                form.add_error(None, error)
                error_message = " ".join(error.messages)
                preview = selectors.preview_for_campaign(campaign, products, quantities)
                status_code = 400
            else:
                messages.success(request, "Reservierung korrigiert.")
                return redirect("orders_admin:order_detail", order_id=order.pk)
    return render(request, "orders/admin_order_edit.html", {
        "order": order, "campaign": campaign, "products": products, "form": form,
        "preview": preview, "error_message": error_message,
    }, status=status_code)


def _offline_selection(request, campaign_id, member_id):
    campaign = None
    member = None
    error_message = ""
    status_code = 200
    try:
        if campaign_id:
            campaign = selectors.admin_offline_campaign(request, campaign_id)
        if campaign and member_id:
            member = selectors.admin_offline_member(request, member_id)
    except ValidationError as error:
        error_message = " ".join(error.messages)
        status_code = 400
    return campaign, member, error_message, status_code


def _render_offline_members(request, campaign, campaign_page, error_message, status_code=200):
    search = request.GET.get("q", "")[:120].strip()
    members = selectors.admin_offline_members(request, search)
    page = Paginator(members, PAGE_SIZE).get_page(request.GET.get("page"))
    return render(request, "orders/admin_order_create.html", {
        "campaigns": campaign_page, "campaign": campaign, "members": page, "search": search,
        "member_query": urlencode({"campaign": campaign.pk, "q": search} if search else {"campaign": campaign.pk}),
        "error_message": error_message,
    }, status=status_code)


def _offline_cart(request, campaign, products):
    form = OrderCreateForm(
        campaign, products, request.POST if request.method == "POST" else None,
        include_reason=True, initial={"submission_id": uuid4()}, auto_id="offline-order-%s",
    )
    return {
        "products": products,
        "form": form,
        "preview": selectors.preview_for_campaign(campaign, products, {}),
    }


def _preview_response(preview):
    response = JsonResponse(_preview_json(preview))
    response["X-Order-Preview"] = "1"
    response["Cache-Control"] = "private, no-store"
    return response


def _offline_cart_post(request, campaign, member, cart):
    action = request.POST.get("action")
    if action not in {"preview", "order"}:
        raise PermissionDenied
    quantities = _posted_quantities(cart["products"], request.POST)
    if action == "preview":
        cart["preview"] = selectors.preview_for_campaign(campaign, cart["products"], quantities)
        if request.headers.get("X-Order-Preview") == "1":
            return _preview_response(cart["preview"]), "", 200
        return None, "", 200
    form = cart["form"]
    if not form.is_valid():
        cart["preview"] = selectors.preview_for_campaign(campaign, cart["products"], quantities)
        return None, "Bitte die Mengen prüfen.", 400
    try:
        order = services.create_offline_order(
            request, campaign.pk, member.pk, form.quantities(),
            submission_id=form.cleaned_data["submission_id"],
            reason=form.cleaned_data.get("reason", ""),
        )
    except ValidationError as error:
        form.add_error(None, error)
        cart["preview"] = selectors.preview_for_campaign(campaign, cart["products"], quantities)
        return None, " ".join(error.messages), 400
    messages.success(request, "Offline-Bestellung erfasst.")
    return redirect("orders_admin:order_detail", order_id=order.pk), "", 200


def _offline_replay_order(request, campaign_id, member_id):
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
        return services.replay_offline_order(request, campaign.pk, member_id, quantities, submission_id)
    except (PermissionDenied, ValidationError):
        return None


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def order_create(request):
    campaign_id = (request.POST.get("campaign") or request.GET.get("campaign", "")) or ""
    member_id = (request.POST.get("member") or request.GET.get("member", "")) or ""
    replay = _offline_replay_order(request, campaign_id, member_id)
    if replay is not None:
        messages.success(request, "Offline-Bestellung erfasst.")
        return redirect("orders_admin:order_detail", order_id=replay.pk)
    campaigns = selectors.admin_offline_campaigns(request)
    campaign_page = Paginator(campaigns, PAGE_SIZE).get_page(request.GET.get("campaign_page"))
    campaign, member, error_message, status_code = _offline_selection(
        request, campaign_id, member_id,
    )
    form = None
    preview = None
    if campaign and member:
        products = selectors.decorate_campaign_products(
            campaign, list(selectors.campaign_products(campaign)),
        )
        cart = _offline_cart(request, campaign, products)
        if request.method == "POST":
            response, error_message, status_code = _offline_cart_post(
                request, campaign, member, cart,
            )
            if response is not None:
                return response
        form = cart["form"]
        preview = cart["preview"]
    elif campaign and request.method == "GET":
        member_scopes = selectors.member_scope_projection(request)
        if not selectors.member_scope_has_any(member_scopes):
            return render(request, "orders/admin_order_create.html", {
                "campaigns": [], "campaign": campaign, "member": None,
                "form": None, "preview": None, "error_message": error_message,
                "members": None,
            }, status=status_code)
        return _render_offline_members(request, campaign, campaign_page, error_message, status_code)
    return render(request, "orders/admin_order_create.html", {
        "campaigns": campaign_page if not campaign else [], "campaign": campaign, "member": member,
        "form": form, "preview": preview, "error_message": error_message,
        "members": None,
    }, status=status_code)


# --- Aggregation / export -----------------------------------------------------


@never_cache
@require_safe
def aggregation(request):
    if not access.can_manage_any(request):
        raise PermissionDenied
    campaign_id = request.GET.get("campaign", "")[:36].strip()
    scope = access.scopes(request)
    campaign_choices = Campaign.objects.filter(access.scope_filter(scope)).order_by("title", "pk")[:200]
    error_message = ""
    status_code = 200
    try:
        projection = selectors.aggregation_rows(request, campaign_id=campaign_id)
    except ValidationError as error:
        error_message = " ".join(error.messages)
        status_code = 400
        projection = {"rows": [], "campaign": None, "campaigns": campaign_choices, "truncated": False}
    page = Paginator(projection["rows"], selectors.AGGREGATION_PAGE_SIZE).get_page(request.GET.get("page"))
    query = urlencode({"campaign": campaign_id} if campaign_id else {})
    return render(request, "orders/aggregation.html", {
        "page": page, "campaign": projection["campaign"], "campaign_choices": campaign_choices,
        "campaign_id": campaign_id, "query_params": query, "error_message": error_message,
    }, status=status_code)


@never_cache
@csrf_protect
@require_POST
def aggregation_export(request):
    campaign_id = request.POST.get("campaign", "")[:36].strip()
    try:
        content = export.aggregation_csv(request, campaign_id=campaign_id)
    except ValidationError as error:
        return render(request, "orders/export_error.html", {
            "message": " ".join(error.messages),
            "back_url": reverse("orders_admin:aggregation"),
        }, status=400)
    response = HttpResponse(content, content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="sammelbestellungen-mengen.csv"'
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response
