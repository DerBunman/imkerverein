"""Authorized administration UI for club circulars (#48)."""
from urllib.parse import urlencode

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from notifications import mail, outbox
from website import cms_views
from website.cms_forms import BoundedJSONField

from . import access, audit_history, recipients, rendering, selectors, services
from . import notifications as circular_notifications
from .forms import CircularForm, CircularSendForm, CreateCircularForm
from .models import EXCLUSION_LABEL_MAP, Circular, CircularDispatch

PAGE_SIZE = 25
MODE_LABELS = dict(Circular.RecipientMode.choices)


def _read_permissions(request):
    user = access.actor(request)
    permissions = access.permissions_for(request, user)
    if user is None or not permissions["read"]:
        raise PermissionDenied
    return user, permissions


def _excluded_rows(summary):
    if not isinstance(summary, dict):
        return []
    return [
        {"reason": reason, "label": EXCLUSION_LABEL_MAP.get(reason, reason), "count": count}
        for reason, count in summary.items() if count
    ]


def _dispatch_roles(dispatch):
    snapshot = dispatch.roles_snapshot
    if not isinstance(snapshot, list):
        return []
    rows = []
    for row in snapshot:
        if not isinstance(row, dict):
            continue
        name = row.get("name")
        count = row.get("recipient_count")
        rows.append({
            "name": name if isinstance(name, str) and name else "Rolle",
            "recipient_count": count if (
                isinstance(count, int) and not isinstance(count, bool) and count >= 0
            ) else None,
        })
    return rows


@never_cache
@require_safe
def index(request):
    _user, permissions = _read_permissions(request)
    search = request.GET.get("q", "")[:120].strip()
    status = request.GET.get("status", "").strip()
    if status not in {"", "draft", "confirmed", "issues"}:
        status = ""
    rows = selectors.admin_circulars(search, status).prefetch_related("roles")
    page = Paginator(rows, PAGE_SIZE).get_page(request.GET.get("page"))
    page_items = list(page)
    dispatch_map = {
        dispatch.circular_id: dispatch for dispatch in CircularDispatch.objects.filter(
            circular_id__in=[item.pk for item in page_items],
        ).only(
            "pk", "circular_id", "confirmed_at", "recipient_mode",
            "recipient_count", "validation_error",
        )
    }
    summaries = selectors.delivery_summaries([dispatch.pk for dispatch in dispatch_map.values()])
    entries = []
    for circular in page_items:
        dispatch = dispatch_map.get(circular.pk)
        if dispatch is not None:
            summary = summaries.get(dispatch.pk) or {"counts": {}, "errors": [], "total": 0}
            recipient_count = dispatch.recipient_count
            if dispatch.validation_error:
                status_info = {
                    "key": "issues", "label": "Mit Versandproblemen",
                    "icon": "alert-circle", "tone": "warning",
                }
                mode_label = "Nicht prüfbarer Snapshot"
                role_names = ""
            else:
                status_info = selectors.overall_status(summary)
                mode_label = MODE_LABELS.get(dispatch.recipient_mode, dispatch.recipient_mode)
                role_names = ""
        else:
            summary = None
            status_info = {"key": "draft", "label": "Entwurf", "icon": "edit", "tone": "warning"}
            recipient_count = None
            mode_label = circular.get_recipient_mode_display()
            role_names = (
                ", ".join(role.name for role in circular.roles.all())
                if circular.recipient_mode == Circular.RecipientMode.ROLES else ""
            )
        entries.append({
            "circular": circular, "dispatch": dispatch, "status": status_info,
            "recipient_count": recipient_count, "mode_label": mode_label,
            "role_names": role_names, "summary": summary,
        })
    query = urlencode({key: value for key, value in (("q", search), ("status", status)) if value})
    return render(request, "circulars/admin_list.html", {
        "page": page, "entries": entries, "search": search, "status": status,
        "query_params": query, "can_edit": permissions["edit"],
        "status_choices": (
            ("", "Alle"), ("draft", "Entwurf"), ("confirmed", "Bestätigt"),
            ("issues", "Mit Versandproblemen"),
        ),
    })


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def create(request):
    access.require_edit(request)
    form = CreateCircularForm(
        request.POST if request.method == "POST" else None, auto_id="circular-create-%s",
    )
    if request.method == "POST" and form.is_valid():
        try:
            circular = services.create_circular(request, subject=form.cleaned_data["subject"])
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Rundschreiben als Entwurf angelegt.")
            return redirect("circulars_admin:edit", circular_id=circular.pk)
    return render(request, "circulars/admin_create.html", {"form": form})


def _edit_context(request, circular, form, *, message=""):
    permissions = access.permissions_for(request, access.actor(request))
    initial_rich = circular.rich
    if form is not None and form.is_bound and hasattr(form, "cleaned_data"):
        candidate = form.cleaned_data.get("rich")
        if candidate is not None:
            initial_rich = candidate
    try:
        editor_initial = rendering.validate_content(initial_rich) if initial_rich is not None else None
    except ValidationError:
        editor_initial = None
    link_warnings = (
        rendering.link_warnings(editor_initial)
        if editor_initial is not None else []
    )
    targets = cms_views.list_editor_targets(request, {"audience": "public"}) if permissions["edit"] else []
    unavailable_roles = list(circular.roles.filter(
        Q(is_active=False) | Q(archived_at__isnull=False),
    ).order_by("name", "pk"))
    return {
        "circular": circular, "form": form, "message": message,
        "permissions": permissions, "can_edit": permissions["edit"],
        "can_preview": permissions["read"], "can_send": permissions["send"],
        "editor_initial": editor_initial,
        "editor_targets": targets,
        "editor_target_groups": cms_views.group_editor_targets(targets),
        "editor_target_url": reverse("circulars_admin:editor_targets", kwargs={"circular_id": circular.pk}),
        "editor_link_check_url": reverse("circulars_admin:editor_link_check", kwargs={"circular_id": circular.pk}),
        "unavailable_roles": unavailable_roles,
        "link_warnings": link_warnings,
    }


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def edit(request, circular_id):
    access.require_edit(request)
    circular = get_object_or_404(Circular, pk=circular_id)
    if CircularDispatch.objects.filter(circular=circular).exists():
        if request.method == "POST":
            raise PermissionDenied
        messages.info(request, "Bestätigte Rundschreiben können nicht mehr bearbeitet werden.")
        return redirect("circulars_admin:detail", circular_id=circular.pk)
    payload = {
        "subject": circular.subject, "rich": circular.rich, "body": circular.body,
        "recipient_mode": circular.recipient_mode,
    }
    initial = {
        "expected": circular.revision, "subject": circular.subject,
        "rich": circular.rich, "body": circular.body,
        "recipient_mode": circular.recipient_mode,
        "roles": list(circular.roles.values_list("pk", flat=True)),
    }
    form = CircularForm(
        request.POST if request.method == "POST" else None, payload=payload,
        initial=initial, auto_id="circular-%s",
    )
    if request.method == "POST" and form.is_valid():
        try:
            updated = services.update_circular(
                request, circular.pk, form.cleaned_data["expected"], form.cleaned_data,
            )
        except ValidationError as error:
            form.add_error(None, error)
            if request.headers.get("Accept") == "application/json":
                return JsonResponse({"errors": form.errors.get_json_data()}, status=422)
        else:
            messages.success(request, "Rundschreiben-Entwurf gespeichert.")
            if request.headers.get("Accept") == "application/json":
                return JsonResponse({
                    "url": reverse("circulars_admin:detail", kwargs={"circular_id": updated.pk}),
                })
            return redirect("circulars_admin:detail", circular_id=updated.pk)
    if request.method == "POST" and request.headers.get("Accept") == "application/json":
        return JsonResponse({"errors": form.errors.get_json_data()}, status=422)
    return render(request, "circulars/admin_form.html", {
        **_edit_context(request, circular, form),
    })


def _detail_context(request, circular, permissions, *, error_message=""):
    dispatch = CircularDispatch.objects.filter(circular=circular).select_related("confirmed_by").first()
    if dispatch is not None:
        summary = selectors.delivery_summaries([dispatch.pk]).get(
            dispatch.pk, {"counts": {}, "errors": [], "total": 0},
        )
        state_rows = selectors.state_rows(summary)
        status_info = selectors.overall_status(summary)
        snapshot_valid = False
        try:
            _checked_subject, verified_html, _verified_plain = (
                circular_notifications.validate_dispatch_snapshot(dispatch)
            )
        except ValidationError:
            preview_html = ""
            status_info = {
                "key": "issues", "label": "Mit Versandproblemen",
                "icon": "alert-circle", "tone": "warning",
            }
            if not error_message:
                error_message = "Der gespeicherte Inhalt konnte nicht sicher dargestellt werden."
        else:
            snapshot_valid = True
            preview_html = verified_html
        subject = dispatch.subject
        mode_label = (
            MODE_LABELS.get(dispatch.recipient_mode, dispatch.recipient_mode)
            if snapshot_valid else "Nicht prüfbarer Snapshot"
        )
        role_rows = _dispatch_roles(dispatch) if snapshot_valid else []
        excluded_rows = _excluded_rows(dispatch.excluded_summary)
        recipient_count = dispatch.recipient_count
        excluded_total = dispatch.excluded_total
    else:
        dispatch = None
        summary = None
        state_rows = []
        status_info = {"key": "draft", "label": "Entwurf", "icon": "edit", "tone": "warning"}
        try:
            document = rendering.content_document(circular.rich, circular.body)
            preview_html = rendering.render_html(document, origin=rendering.canonical_origin())
        except ValidationError:
            preview_html = ""
        subject = circular.subject
        mode_label = circular.get_recipient_mode_display()
        role_rows = [
            {"name": role.name, "recipient_count": None} for role in circular.roles.all()
        ] if circular.recipient_mode == Circular.RecipientMode.ROLES else []
        excluded_rows = []
        recipient_count = None
        excluded_total = None
        if error_message == "" and not preview_html:
            error_message = "Der gespeicherte Inhalt konnte nicht sicher dargestellt werden."
    audit_page, audit = audit_history.paginated_entries(request, circular)
    return {
        "circular": circular, "dispatch": dispatch, "subject": subject,
        "preview_html": preview_html, "mode_label": mode_label, "role_rows": role_rows,
        "excluded_rows": excluded_rows, "recipient_count": recipient_count,
        "excluded_total": excluded_total, "status": status_info, "summary": summary,
        "state_rows": state_rows, "error_rows": summary["errors"] if summary else [],
        "error_message": error_message, "audit_page": audit_page, "audit": audit,
        "permissions": permissions, "can_edit": permissions["edit"],
        "can_send": permissions["send"],
    }


@never_cache
@require_safe
def detail(request, circular_id):
    _user, permissions = _read_permissions(request)
    circular = get_object_or_404(Circular, pk=circular_id)
    return render(request, "circulars/admin_detail.html", _detail_context(
        request, circular, permissions,
    ))


def _preview_context(request, circular, permissions, state=None):
    state = state or {}
    form = state.get("form")
    error_message = state.get("error_message", "")
    status = state.get("status", 200)
    try:
        preview = services.preview_context(circular)
    except ValidationError as error:
        preview = None
        if not error_message:
            error_message = " ".join(error.messages)
    if preview is not None:
        preview_html = preview["body_html"]
        summary = recipients.plan_summary(preview["plan"])
        subject = preview["subject"]
        body_plain = preview["body_plain"]
        confirmation_value = preview["preview_token"]
        plan_count = preview["plan"].recipient_count
    else:
        preview_html = ""
        summary = None
        subject = circular.subject
        body_plain = circular.body
        confirmation_value = ""
        plan_count = 0
    send_form = None
    can_send = permissions["send"]
    transport_ready = mail.transport_ready()
    fence_active = outbox.restore_quarantine_active()
    if (
        preview is not None and can_send and plan_count > 0
        and body_plain.strip() and transport_ready and not fence_active
    ):
        send_form = form or CircularSendForm(
            initial={"expected": circular.revision, "preview_token": confirmation_value},
            auto_id="circular-send-%s",
        )
    return render(request, "circulars/admin_preview.html", {
        "circular": circular, "subject": subject, "preview_html": preview_html,
        "body_plain": body_plain, "summary": summary, "preview_token": confirmation_value,
        "has_preview": preview is not None, "empty_content": not body_plain.strip(),
        "send_form": send_form, "error_message": error_message,
        "permissions": permissions, "can_send": can_send,
        "can_publish": permissions["publish"], "can_send_grant": permissions["send_grant"],
        "transport_ready": transport_ready, "fence_active": fence_active,
        "send_available": send_form is not None,
    }, status=status)


@never_cache
@require_safe
def preview(request, circular_id):
    _user, permissions = _read_permissions(request)
    circular = get_object_or_404(Circular, pk=circular_id)
    if CircularDispatch.objects.filter(circular=circular).exists():
        messages.info(request, "Dieses Rundschreiben wurde bereits bestätigt.")
        return redirect("circulars_admin:detail", circular_id=circular.pk)
    return _preview_context(request, circular, permissions)


@never_cache
@csrf_protect
@require_POST
def send(request, circular_id):
    access.require_send(request)
    circular = get_object_or_404(Circular, pk=circular_id)
    permissions = access.permissions_for(request, access.actor(request))
    form = CircularSendForm(request.POST, auto_id="circular-send-%s")
    if not form.is_valid():
        return _preview_context(request, circular, permissions, {
            "form": form,
            "error_message": "Bitte den Sofortversand ausdrücklich bestätigen und die Vorschau neu laden.",
            "status": 400,
        })
    try:
        dispatch = services.confirm_and_send(
            request, circular.pk,
            expected=form.cleaned_data["expected"],
            preview_token=form.cleaned_data["preview_token"],
        )
    except ValidationError as error:
        message = " ".join(error.messages)
        if CircularDispatch.objects.filter(circular=circular).exists():
            messages.error(request, message)
            return redirect("circulars_admin:detail", circular_id=circular.pk)
        return _preview_context(request, circular, permissions, {
            "error_message": message, "status": 409,
        })
    messages.success(
        request,
        "Rundschreiben bestätigt. Der Versand wird über die Mailwarteschlange zugestellt; "
        "eine Zustellung ist damit nicht garantiert.",
    )
    return redirect("circulars_admin:detail", circular_id=dispatch.circular_id)


@never_cache
@require_safe
def editor_targets(request, circular_id):
    access.require_edit(request)
    get_object_or_404(Circular, pk=circular_id)
    search = request.GET.get("q", "")[:120].strip()
    targets = cms_views.list_editor_targets(request, {"audience": "public"}, search)
    return JsonResponse({"targets": targets})


@never_cache
@csrf_protect
@require_POST
def editor_link_check(request, circular_id):
    access.require_edit(request)
    get_object_or_404(Circular, pk=circular_id)
    try:
        value = BoundedJSONField(required=True).clean(request.POST.get("rich"))
        warnings = rendering.link_warnings(value)
    except ValidationError:
        return JsonResponse({"error": "Der Inhalt konnte nicht geprüft werden."}, status=400)
    return JsonResponse({"warnings": warnings})
