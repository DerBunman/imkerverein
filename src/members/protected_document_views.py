from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.text import slugify
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods, require_safe

from accounts.audit_display import snapshot_changes

from . import audit_history, member_admin
from . import protected_documents as service


class CreateForm(forms.Form):
    title = forms.CharField(label="Bezeichnung", max_length=180)
    upload = forms.FileField(label="PDF (maximal 4 MiB)")


class RevisionForm(forms.Form):
    expected = forms.IntegerField(min_value=0, widget=forms.HiddenInput)
    upload = forms.FileField(label="Neue PDF-Version (maximal 4 MiB)")
    reason = forms.CharField(label="Änderungsgrund", max_length=300)


class ApprovalForm(forms.Form):
    expected = forms.IntegerField(min_value=0, widget=forms.HiddenInput)
    reason = forms.CharField(label="Begründung", max_length=300)
    confirm = forms.BooleanField(label="Aktion ausdrücklich bestätigen")


def listing(request, *, administrative, audience=None):
    docs = service.visible(request, administrative=administrative, audience=audience)
    query = request.GET.get("q", "").strip()[:150]
    if query:
        docs = docs.filter(title__icontains=query)
    page = Paginator(docs, 25).get_page(request.GET.get("page"))
    return render(request, "members/protected_documents.html", {
        "page_obj": page, "query": query, "administrative": administrative,
        "can_create": administrative and service.can_create(request),
        "heading": "Dokumente verwalten" if administrative else (
            "Meine Dokumente" if audience == "own" else "Vereinsdokumente" if audience == "shared" else "Geschützte Dokumente"
        ),
    })


@never_cache
@require_safe
def index(request, audience=None):
    return listing(request, administrative=False, audience=audience)


@never_cache
@require_safe
def admin_index(request):
    return listing(request, administrative=True)


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "HEAD", "POST"])
def create(request, member_key=None):
    if not service.can_create(request):
        raise PermissionDenied
    owner = get_object_or_404(member_admin.visible(request), pk=member_key) if member_key else None
    service.check_owner_access(request, owner)
    form = CreateForm(request.POST, request.FILES) if request.method == "POST" else CreateForm()
    if request.method == "POST" and form.is_valid():
        try:
            doc = service.create(request, owner=owner, **form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Persönliches Dokument bereitgestellt." if owner else
                             "Dokument als Entwurf gespeichert.")
            return redirect("protected_docs:detail", key=doc.pk)
    return render(request, "members/protected_document_create.html", {"owner": owner, "form": form},
                  status=400 if request.method == "POST" else 200)


def audit_entries(request, doc, events):
    labels = {"title": "Bezeichnung", "owner": "Zuordnung", "draft": "Entwurfsversion",
              "published": "Freigegebene Version"}
    titles = {"create": "Dokument angelegt", "revision": "Neue Version hochgeladen",
              "publish": "Version freigegeben", "withdraw": "Freigabe zurückgenommen",
              "create_personal": "Persönliches Dokument bereitgestellt",
              "revision_personal": "Neue persönliche Version bereitgestellt",
              "recall_personal": "Persönliches Dokument zurückgezogen",
              "publish_personal": "Persönliches Dokument bereitgestellt"}
    events = list(events)
    actors = audit_history.actor_labels(request, {event.actor_id: event.actor for event in events},
                                        reveal_account=True)
    return [{
        "title": titles.get(event.action, event.action), "actor": actors[event.actor_id],
        "created_at": event.created_at, "target": doc.title,
        "changes": snapshot_changes(event.before, event.after, labels),
        "notes": [{"label": "Grund", "value": event.reason}] if event.reason else [],
    } for event in events]


def detail_context(request, doc):
    actor = member_admin.actor_for(request)
    manage = service.allowed(request, actor, service.MANAGE, doc.pk)
    approve = service.allowed(request, actor, service.APPROVE, doc.pk)
    initial = {"expected": doc.generation}
    events = Paginator(doc.events.select_related("actor").order_by("-pk"), 20).get_page(request.GET.get("audit"))
    versions = Paginator(doc.revisions.defer("payload").order_by("-number"), 20).get_page(request.GET.get("page"))
    return {
        "doc": doc, "manage": manage, "approve": manage if doc.owner_id else approve,
        "revision_form": RevisionForm(initial=initial),
        "approval_form": ApprovalForm(initial=initial), "withdraw_form": ApprovalForm(initial=initial, prefix="withdraw"),
        "events": audit_entries(request, doc, events), "audit_page": events, "versions": versions,
    }


def apply_action(request, doc, ctx):
    action = request.POST.get("action")
    if action == "revision":
        field = "revision_form"
        form = RevisionForm(request.POST, request.FILES)
        handler = service.upload_revision
    elif action in {"publish", "withdraw"}:
        field = "withdraw_form" if action == "withdraw" else "approval_form"
        form = ApprovalForm(request.POST, prefix="withdraw" if action == "withdraw" else None)
        handler = service.publish
    else:
        raise PermissionDenied
    required_flag = "manage" if action == "revision" else "approve"
    if not ctx[required_flag]:
        raise PermissionDenied
    if form.is_valid():
        try:
            if action == "revision":
                handler(request, doc.pk, **form.cleaned_data)
            else:
                handler(request, doc.pk, withdraw=action == "withdraw", **form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Dokumentstand gespeichert.")
            return redirect("protected_docs:detail", key=doc.pk)
    ctx[field] = form
    return render(request, "members/protected_document_detail.html", ctx, status=400)


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "HEAD", "POST"])
def detail(request, key):
    doc = service.admin_document(request, key)
    ctx = detail_context(request, doc)
    if request.method == "POST":
        return apply_action(request, doc, ctx)
    return render(request, "members/protected_document_detail.html", ctx)


def pdf_response(doc, revision_id):
    if revision_id is None:
        raise Http404
    response = HttpResponse(service.download_bytes(doc, revision_id), content_type="application/pdf")
    name = (slugify(doc.title)[:100] or "dokument") + ".pdf"
    response["Content-Disposition"] = f'attachment; filename="{name}"'
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "sandbox; default-src 'none'"
    return response


@never_cache
@require_safe
def download(request, key):
    doc = service.reader_document(request, key)
    return pdf_response(doc, doc.published_id)


@never_cache
@require_safe
def preview(request, key, revision):
    doc = service.admin_document(request, key)
    return pdf_response(doc, revision)
