from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import DatabaseError
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from accounts import invitations, rate_limits
from notifications import outbox
from notifications.models import OutboxMessage

from . import applications, member_admin
from .application_forms import ApplicationForm
from .models import MembershipApplication


def require_available():
    if not applications.available():
        raise Http404


def limited(request, wait):
    response = render(request, "members/application_result.html", {"limited": True}, status=429)
    response["Retry-After"] = str(wait)
    return response


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "HEAD", "POST"])
def apply(request):
    require_available()
    if request.method != "POST":
        return render(request, "members/application_form.html", {"form": ApplicationForm()})
    wait = rate_limits.retry_after(request, "application", request.POST.get("email", ""))
    if wait:
        return limited(request, wait)
    if request.POST.get("website"):
        request.session["membership_application_submitted"] = True
        return redirect("member_applications:submitted")
    form = ApplicationForm(request.POST)
    if form.is_valid():
        try:
            applications.submit(form.cleaned_data)
        except (ValidationError, DatabaseError):
            form.add_error(None, "Antrag konnte nicht entgegengenommen werden. Bitte später erneut versuchen.")
            return render(request, "members/application_form.html", {"form": form}, status=503)
        request.session["membership_application_submitted"] = True
        return redirect("member_applications:submitted")
    return render(request, "members/application_form.html", {"form": form}, status=400)


@never_cache
@require_safe
def submitted(request):
    require_available()
    if request.method == "GET" and request.session.pop("membership_application_submitted", False):
        return render(request, "members/application_result.html", {"submitted": True})
    return redirect("member_applications:apply")


@never_cache
@require_safe
@sensitive_variables("token")
def open_link(request, token):
    require_available()
    # GET only transfers a digest into the browser session, never verifies the application.
    if request.method == "GET":
        request.session.pop(applications.PENDING, None)
        proof = invitations.token_digest(token)
        if applications.usable(proof) is not None:
            request.session.cycle_key()
            request.session[applications.PENDING] = proof
    response = redirect("member_applications:confirm")
    response["Referrer-Policy"] = "no-referrer"
    return response


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "HEAD", "POST"])
def confirm(request):
    require_available()
    proof = request.session.get(applications.PENDING)
    if request.method == "POST":
        wait = rate_limits.retry_after(request, "app_confirm")
        if wait:
            return limited(request, wait)
        if applications.confirm(proof):
            request.session.pop(applications.PENDING, None)
            request.session["membership_application_verified"] = True
            return redirect("member_applications:confirmed")
    if applications.usable(proof) is None:
        request.session.pop(applications.PENDING, None)
        return render(request, "members/application_result.html", {"invalid": True})
    return render(request, "members/application_confirm.html")


@never_cache
@require_safe
def confirmed(request):
    require_available()
    if request.method == "GET" and request.session.pop("membership_application_verified", False):
        return render(request, "members/application_result.html", {"confirmed": True})
    return redirect("member_applications:apply")


@never_cache
@csrf_protect
@require_POST
def resend(request, key):
    if not applications.can_resend(request):
        raise PermissionDenied
    wait = rate_limits.retry_after(request, "app_resend", str(key))
    if wait:
        messages.error(request, "Versandlimit erreicht. Bitte später erneut versuchen.")
    else:
        try:
            applications.resend(request, key)
        except ValidationError as error:
            messages.error(request, error.messages[0])
        except DatabaseError:
            messages.error(request, "Mailauftrag konnte nicht gespeichert werden. Bitte später erneut versuchen.")
        else:
            messages.success(request, "Bestätigungsmail erneut beauftragt. Der neue Link ist 24 Stunden gültig.")
    return redirect("member_application_admin:index")


@never_cache
@require_safe
def review(request):
    applications.require_review(request)
    all_requests = MembershipApplication.objects.select_related("decision")
    now = timezone.now()
    pending_only = request.GET.get("status") == "offen"
    visible = applications.pending_decisions().select_related("decision") if pending_only else all_requests
    page_obj = Paginator(visible.order_by("-created_at", "pk"), 25).get_page(request.GET.get("page"))
    rows = list(page_obj.object_list)
    keys = {item.pk: outbox.digest(str(item.pk), "application.event") for item in rows}
    jobs = {job.dedup_key: job for job in OutboxMessage.objects.filter(
        kind="application", dedup_key__in=keys.values(),
    ).only("dedup_key", "state", "attempts", "error_code", "available_at", "expires_at", "created_at")}
    labels = {
        "pending": "Wartet auf Versand", "sending": "Versand läuft",
        "sent": "Vom Mailserver angenommen", "dead": "Versand fehlgeschlagen",
        "uncertain": "Versand unklar", "cancelled": "Versand abgebrochen", "expired": "Versandfrist abgelaufen",
    }
    can_resend = applications.can_resend(request) and applications.available()
    for item in rows:
        item.verification_label = ("E-Mail bestätigt" if item.verified_at else
                                   "Bestätigungsfrist abgelaufen" if item.expires_at <= now else
                                   "E-Mail noch nicht bestätigt")
        job = jobs.get(keys[item.pk])
        item.mail_label = labels.get(job.state, "Unbekannt") if job else "Kein Versandstatus verfügbar"
        item.mail_attempts = job.attempts if job else 0
        item.mail_error = job.error_code if job else ""
        item.mail_next = job.available_at if job and job.state == "pending" else None
        item.mail_created = job.created_at if job else None
        item.can_resend = bool(can_resend and not item.verified_at and (
            job is None or (job.state != "sending" and (job.state != "pending" or job.expires_at <= now))
        ))
    page_obj.object_list = rows
    return render(request, "members/application_admin.html", {
        "page_obj": page_obj,
        "pending_only": pending_only,
        "filter_query": "status=offen" if pending_only else "",
        "can_decide": member_admin.can_decide(request),
        "verified": all_requests.filter(verified_at__isnull=False).count(),
        "waiting": all_requests.filter(verified_at__isnull=True, expires_at__gt=now).count(),
        "expired": all_requests.filter(verified_at__isnull=True, expires_at__lte=now).count(),
    })
