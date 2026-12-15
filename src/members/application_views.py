from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import DatabaseError
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_http_methods, require_safe

from accounts import invitations, rate_limits

from . import applications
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
@require_safe
def review(request):
    applications.require_review(request)
    all_requests = MembershipApplication.objects.all()
    verified = all_requests.filter(verified_at__isnull=False).select_related("requested_type").order_by("-verified_at", "pk")
    return render(request, "members/application_admin.html", {
        "page_obj": Paginator(verified, 25).get_page(request.GET.get("page")),
        "waiting": all_requests.filter(verified_at__isnull=True, expires_at__gt=timezone.now()).count(),
        "expired": all_requests.filter(verified_at__isnull=True, expires_at__lte=timezone.now()).count(),
    })
