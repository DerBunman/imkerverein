"""Authorized admin views for collective-order campaigns and overview (#53-#57)."""
from urllib.parse import urlencode

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods, require_safe

from . import access, audit_history, selectors, services
from .admin_view_common import PAGE_SIZE, _confirmed_form, _require_global
from .forms import CampaignCancelForm, CampaignForm, CampaignProductForm, RevisionConfirmForm
from .models import Campaign, CampaignProduct, Order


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
        if action == "finalize":
            services.finalize_campaign_prices(
                request, campaign.pk, data["expected"],
                preview_token=request.POST.get("preview_token", ""),
            )
        else:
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
        hidden_labels = {
            "Offene verbindliche Bestellungen", "Automatisch bestätigte Bestellungen",
            "Unverbindliche Altreservierungen",
        }
        for entry in audit:
            entry["notes"] = [
                note for note in entry["notes"] if note["label"] not in hidden_labels
            ]
    finalization_preview = None
    finalization_error = ""
    if context["can_finalize"]:
        try:
            finalization_preview = services.finalize_campaign_preview(
                request, campaign.pk, campaign.revision,
            )
        except (PermissionDenied, ValidationError) as error:
            finalization_error = (
                " ".join(error.messages) if isinstance(error, ValidationError)
                else "Für die Vorschau der Endpreise ist ein Mitglieds-Scope erforderlich."
            )
    return render(request, "orders/admin_campaign_detail.html", {
        **context, "audit_page": audit_page, "audit": audit,
        "error_message": error_message, "has_member_scope": has_member_scope,
        "orders_count": orders_count, "finalization_preview": finalization_preview,
        "finalization_error": finalization_error,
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


@never_cache
@require_safe
def campaign_finalization_preview(request, campaign_id):
    campaign = selectors.admin_campaign(request, campaign_id)
    expected_raw = request.GET.get("expected", str(campaign.revision))
    try:
        expected = int(expected_raw)
    except (TypeError, ValueError):
        expected = campaign.revision
    raw_page = request.GET.get("page", "1")
    try:
        page = int(raw_page)
    except (TypeError, ValueError):
        page = 1
    try:
        if request.GET.get("format") == "csv":
            data = services.finalization_preview_csv(request, campaign.pk, expected)
            response = HttpResponse(data["csv_content"], content_type="text/csv; charset=utf-8")
            response["Content-Disposition"] = (
                f'attachment; filename="endpreis-vorschau-{campaign.pk}.csv"'
            )
            response["X-Finalization-Digest"] = data["snapshot"]["orders_digest"]
            response["X-Finalization-Preview-Token"] = data["preview_token"]
            response["X-Content-Type-Options"] = "nosniff"
            response["Cache-Control"] = "private, no-store"
            return response
        data = services.finalization_preview_page(request, campaign.pk, expected, page=page)
    except ValidationError as error:
        return render(request, "orders/export_error.html", {
            "message": " ".join(error.messages),
            "back_url": reverse("orders_admin:campaign_detail", kwargs={"campaign_id": campaign.pk}),
        }, status=400)
    return render(request, "orders/admin_campaign_finalization_preview.html", {
        **data,
        "campaign": campaign,
        "query_params": urlencode({"expected": data["snapshot"]["campaign_revision"]}),
    })
