from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods, require_safe

from accounts.audit_display import snapshot_changes

from . import audit_history
from . import type_admin as service
from .forms import DemoApprovalForm, MetadataForm, PolicyDraftForm, TypeCreateForm
from .models import MembershipType


@never_cache
@require_safe
def types(request):
    if not service.can_list(request):
        raise PermissionDenied
    kinds = service.visible_types(request)
    search = request.GET.get("q", "")[:120].strip()
    if search:
        kinds = kinds.filter(name__icontains=search)
    page = Paginator(kinds, 25).get_page(request.GET.get("page"))
    rows = [{"kind": kind, "latest": service.latest(kind), "current": service.current_version(kind)}
            for kind in page]
    return render(request, "members/types.html", {
        "rows": rows, "page": page, "search": search, "can_create": service.can_create(request),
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
              "approve_demo": "Regelversion freigegeben", "close_interval": "Gültigkeitszeitraum beendet"}
    labels = {"name": "Name", "description": "Beschreibung", "is_active": "Aktiv",
              "statutory_class": "Satzungsklasse", "colony_reporting_default": "Völkermeldepflicht (Grundregel)", "valid_from": "Gültig ab", "valid_until": "Gültig bis",
              "default_association_fee_group": "Verbandsgruppe", "approved": "Freigegeben", **dict(service.FLAGS)}
    result = []
    for event in events:
        details = event.details
        changes = snapshot_changes(details.get("before") or {}, details.get("after") or {}, labels)
        notes = []
        if details.get("version"):
            notes.append({"label": "Regelversion", "value": f"#{details['version']}"})
        if details.get("until"):
            notes.append({"label": "Gültig bis", "value": details["until"]})
        if not changes:
            notes.append({"label": "Details", "value": "Keine weiteren Änderungswerte gespeichert oder keine Wertänderung."})
        result.append({"title": titles.get(event.action, event.action), "created_at": event.created_at,
                       "actor": actor_labels[event.actor_id], "target": details.get("type_name") or kind.name,
                       "target_number": kind.key, "notes": notes, "changes": changes})
    return result


def detail_context(request, kind):
    can_manage = service.allowed(request, kind.key, service.MANAGE)
    can_approve = service.allowed(request, kind.key, service.APPROVE)
    if not (can_manage or can_approve):
        raise PermissionDenied
    latest = service.latest(kind)
    token = service.revision_token(kind)
    metadata = MetadataForm(initial={
        **service.snapshot(kind), "expected": token,
        "colony_reporting_default": "yes" if kind.colony_reporting_default is True else (
            "no" if kind.colony_reporting_default is False else ""
        ),
    })
    initial = {"expected": token, "valid_from": timezone.localdate()}
    if latest:
        initial.update({name: ("yes" if getattr(latest, name) is True else
                               "no" if getattr(latest, name) is False else "")
                        for name, _ in service.FLAGS})
        initial.update(valid_from=timezone.localdate() if latest.approved_at else (latest.valid_from or timezone.localdate()),
                       valid_until=None if latest.approved_at else latest.valid_until,
                       default_association_fee_group=latest.default_association_fee_group)
    if kind.statutory_class != "unclassified":
        for name in ("voting_eligible", "collective_orders_eligible", "equipment_loans_eligible"):
            if not initial.get(name):
                initial[name] = "yes"
        if not initial.get("local_fee_exempt"):
            initial["local_fee_exempt"] = "yes" if kind.statutory_class == "honorary" else "no"
    if not initial.get("colony_reporting_required") and kind.colony_reporting_default is not None:
        initial["colony_reporting_required"] = "yes" if kind.colony_reporting_default else "no"
    current = service.current_version(kind)
    audit_page = Paginator(kind.audit_events.select_related("actor").order_by("-pk"), 20).get_page(request.GET.get("audit_page"))
    return {
        "kind": kind, "can_manage": can_manage, "can_approve": can_approve,
        "metadata": metadata, "draft": PolicyDraftForm(initial=initial), "latest": latest,
        "current": current, "current_flags": service.flag_rows(current),
        "latest_flags": service.flag_rows(latest),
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
    action = request.POST.get("action")
    actions = {
        "metadata": ("metadata", MetadataForm, service.MANAGE, service.save_metadata),
        "draft": ("draft", PolicyDraftForm, service.MANAGE, service.save_draft),
        "approve": ("approval", DemoApprovalForm, service.APPROVE, service.approve_demo),
    }
    if action not in actions:
        raise PermissionDenied
    field, form_class, code, handler = actions[action]
    if not service.allowed(request, key, code):
        raise PermissionDenied
    form = form_class(request.POST)
    if form.is_valid():
        try:
            if action == "metadata" and "colony_reporting_default" not in request.POST:
                form.cleaned_data.pop("colony_reporting_default", None)
            handler(request, key, form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            return redirect("members:type_detail", key=key)
    ctx[field] = form
    return render(request, "members/type_detail.html", ctx, status=400)
