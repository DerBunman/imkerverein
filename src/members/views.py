from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods, require_safe

from accounts.audit_display import snapshot_changes

from . import audit_history, member_admin, member_list
from . import type_admin as service
from .forms import (
    CancelScheduledForm,
    DemoApprovalForm,
    MetadataForm,
    PolicyDraftForm,
    TypeCreateForm,
)
from .models import MembershipType, MembershipTypeVersion
from .selectors import approved_type_version


@never_cache
@require_safe
def types(request):
    if not service.can_list(request):
        raise PermissionDenied
    kinds = service.visible_types(request)
    search = request.GET.get("q", "")[:120].strip()
    if search:
        kinds = kinds.filter(name__icontains=search)
    pending_only = request.GET.get("status") == "freigabe"
    candidates = service.approval_candidates(request)
    if pending_only:
        kinds = kinds.filter(pk__in=candidates.values("membership_type_id"))
    page = Paginator(service.list_projection(kinds, timezone.localdate()), 25).get_page(request.GET.get("page"))
    page.object_list = list(page.object_list)
    ids = {pk for kind in page for pk in (kind.latest_id, kind.current_id) if pk is not None}
    versions = MembershipTypeVersion.objects.in_bulk(ids)
    rows = [{
        "kind": kind, "latest": versions.get(kind.latest_id), "current": versions.get(kind.current_id),
        "reporting_required": service.effective_flags(kind, versions.get(kind.current_id))["colony_reporting_required"],
    } for kind in page]
    query = request.GET.copy()
    query.pop("page", None)
    return render(request, "members/types.html", {
        "rows": rows, "page": page, "search": search, "can_create": service.can_create(request),
        "pending_only": pending_only, "pending_approvals": service.pending_approval_count(request),
        "filter_query": query.urlencode(),
    })


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def type_create(request):
    if not service.can_create(request):
        raise PermissionDenied
    form = TypeCreateForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        try:
            kind = service.create_type(request, form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            return redirect("members:type_detail", key=kind.key)
    return render(request, "members/type_create.html", {"form": form})


def type_audit_entries(request, kind, events):
    events = list(events)
    actors = {event.actor_id: event.actor for event in events}
    actor_labels = audit_history.actor_labels(request, actors, reveal_account=True)
    titles = {"create": "Typ angelegt", "metadata": "Stammdaten geändert", "draft": "Entwurf gespeichert",
              "approve_demo": "Regelversion freigegeben", "close_interval": "Gültigkeitszeitraum beendet",
              "supersede": "Regelversion am selben Tag ersetzt", "cancel_scheduled": "Geplante Regel aufgehoben",
              "restore_interval": "Vorherige Gültigkeit verlängert", "limit_interval": "Gültigkeit begrenzt"}
    labels = {"name": "Name", "description": "Beschreibung", "is_active": "Aktiv",
              "statutory_class": "Satzungsklasse", "colony_reporting_default": "Völkermeldepflicht (Grundregel)", "valid_from": "Gültig ab", "valid_until": "Gültig bis",
              "default_association_fee_group": "Verbandsgruppe", "approved": "Freigegeben", "superseded": "Aufgehoben / ersetzt", **dict(service.FLAGS)}
    result = []
    for event in events:
        details = event.details
        changes = snapshot_changes(details.get("before") or {}, details.get("after") or {}, labels)
        notes = []
        if details.get("version"):
            notes.append({"label": "Regelversion", "value": f"#{details['version']}"})
        if details.get("until"):
            notes.append({"label": "Gültig bis", "value": details["until"]})
        if details.get("reason"):
            notes.append({"label": "Grund", "value": details["reason"]})
        if details.get("successor"):
            notes.append({"label": "Nachfolgende Version", "value": f"#{details['successor']}"})
        if not changes:
            notes.append({"label": "Details", "value": "Keine weiteren Änderungswerte gespeichert oder keine Wertänderung."})
        result.append({"title": titles.get(event.action, event.action), "created_at": event.created_at,
                       "actor": actor_labels[event.actor_id], "target": details.get("type_name") or kind.name,
                       "target_number": kind.key, "notes": notes, "changes": changes})
    return result


def draft_initial(kind, latest, current, token):
    today = timezone.localdate()
    # Do not silently use a scheduled future policy as today's baseline.
    source = latest if latest and not latest.approved_at else current
    initial = {"expected": token, "valid_from": today}
    if source:
        initial.update({name: ("yes" if getattr(source, name) is True else
                               "no" if getattr(source, name) is False else "")
                        for name, _ in service.FLAGS})
        initial.update(valid_from=today if source.approved_at else (source.valid_from or today),
                       valid_until=None if source.approved_at else source.valid_until,
                       default_association_fee_group=source.default_association_fee_group)
    if kind.statutory_class != "unclassified":
        for name in ("voting_eligible", "collective_orders_eligible", "equipment_loans_eligible"):
            if not initial.get(name):
                initial[name] = "yes"
        if not initial.get("local_fee_exempt"):
            initial["local_fee_exempt"] = "yes" if kind.statutory_class == "honorary" else "no"
    if not initial.get("colony_reporting_required") and kind.colony_reporting_default is not None:
        initial["colony_reporting_required"] = "yes" if kind.colony_reporting_default else "no"
    return initial


def affected_members(request, kind):
    scopes = member_admin.scopes_many(request, member_admin.READ, member_admin.MANAGE)
    read, manage = scopes[member_admin.READ], scopes[member_admin.MANAGE]
    if read is not None and manage is not None and not (read or manage):
        return None
    members = member_admin.visible_from_scopes(read, manage)
    return member_list.matching_members(
        members, "", kind=kind.key, status="active", day=timezone.localdate(),
    ).count()


def policy_comparison(kind, data):
    day = data.get("valid_from") or timezone.localdate()
    current = approved_type_version(kind, day)
    before = service.effective_flags(kind, current)
    before["default_association_fee_group"] = current.default_association_fee_group if current else ""
    return snapshot_changes(before, data, {
        **dict(service.FLAGS), "default_association_fee_group": "Verbandsgruppe (Vorschlag)",
    })


def detail_context(request, kind):
    can_manage = service.allowed(request, kind.key, service.MANAGE)
    can_approve = service.allowed(request, kind.key, service.APPROVE)
    if not (can_manage or can_approve):
        raise PermissionDenied
    latest = service.latest(kind)
    current = service.current_version(kind)
    token = service.revision_token(kind)
    metadata = MetadataForm(initial={
        **service.snapshot(kind), "expected": token,
        "colony_reporting_default": "yes" if kind.colony_reporting_default is True else (
            "no" if kind.colony_reporting_default is False else ""
        ),
    })
    initial = draft_initial(kind, latest, current, token)
    values = service.effective_flags(kind, current)
    pending = latest if latest and not latest.approved_at else None
    pending_actionable = bool(pending and can_approve and service.approval_candidates(request).filter(pk=pending.pk).exists())
    audit_page = Paginator(kind.audit_events.select_related("actor").order_by("-pk"), 20).get_page(request.GET.get("audit_page"))
    return {
        "kind": kind, "can_manage": can_manage, "can_approve": can_approve,
        "metadata": metadata, "draft": PolicyDraftForm(initial=initial), "latest": latest,
        "current": current, "current_flags": [(label, values[field]) for field, label in service.FLAGS],
        "latest_flags": service.flag_rows(latest), "pending": pending,
        "pending_actionable": pending_actionable,
        "pending_changes": policy_comparison(kind, {**service.version_snapshot(pending), "valid_from": pending.valid_from}) if pending else [],
        "scheduled": kind.versions.filter(approved_at__isnull=False, superseded=False,
                                          valid_from__gt=timezone.localdate()).order_by("valid_from")[:20],
        "revision_token": token, "today": timezone.localdate(),
        "affected_count": affected_members(request, kind),
        "editing": request.GET.get("edit") == "rules",
        "latest_complete": service.complete(latest),
        "approval": DemoApprovalForm(initial={"expected": token, "version": latest.pk if latest else 0}),
        "history": Paginator(kind.versions.order_by("-pk"), 20).get_page(request.GET.get("page")),
        "audit": type_audit_entries(request, kind, audit_page), "audit_page": audit_page,
    }


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def type_detail(request, key):
    # Check scopes before looking up the object or disclosing its metadata.
    if not any(service.allowed(request, key, code) for code in (service.MANAGE, service.APPROVE)):
        raise PermissionDenied
    kind = MembershipType.objects.filter(key=key).first()
    if kind is None:
        raise PermissionDenied
    ctx = detail_context(request, kind)
    if request.method == "GET":
        return render(request, "members/type_detail.html", ctx)
    actions = {
        "edit": ("draft", PolicyDraftForm, service.MANAGE, None),
        "preview": ("draft", PolicyDraftForm, service.MANAGE, None),
        "save_and_approve": ("draft", PolicyDraftForm, service.MANAGE, service.save_and_approve),
        "metadata": ("metadata", MetadataForm, service.MANAGE, service.save_metadata),
        "draft": ("draft", PolicyDraftForm, service.MANAGE, service.save_draft),
        "approve": ("approval", DemoApprovalForm, service.APPROVE, service.approve_demo),
        "cancel_scheduled": ("cancellation", CancelScheduledForm, service.APPROVE, service.cancel_scheduled),
    }
    return handle_type_action(request, kind, ctx, actions)


def handle_type_action(request, kind, ctx, actions):
    action = request.POST.get("action")
    if action not in actions:
        raise PermissionDenied
    key = kind.key
    field, form_class, code, handler = actions[action]
    if not service.allowed(request, key, code):
        raise PermissionDenied
    form = form_class(request.POST)
    if form.is_valid():
        try:
            if action == "metadata" and "colony_reporting_default" not in request.POST:
                form.cleaned_data.pop("colony_reporting_default", None)
            if action in {"preview", "edit"}:
                return render_policy_preview(request, kind, ctx, form, preview=action == "preview")
            handler(request, key, form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            return redirect("members:type_detail", key=key)
    ctx[field] = form
    ctx["editing"] = field == "draft"
    return render(request, "members/type_detail.html", ctx, status=400)


def render_policy_preview(request, kind, ctx, form, *, preview):
    data = form.cleaned_data
    if service.revision_token(kind) != data["expected"]:
        raise ValidationError("Der Stand wurde inzwischen geändert. Bitte neu laden.")
    if preview:
        end = service.policy_end(kind, data["valid_from"], data["valid_until"])
        ctx.update(preview_changes=policy_comparison(kind, data), preview_date=data["valid_from"],
                   preview_end=end, limited_by_plan=end != data["valid_until"])
    ctx.update(draft=form, editing=True, preview=preview)
    return render(request, "members/type_detail.html", ctx)
