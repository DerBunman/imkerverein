from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import (
    LoginView,
    LogoutView,
    PasswordResetConfirmView,
    PasswordResetView,
)
from django.core.exceptions import ImproperlyConfigured
from django.http import HttpResponseRedirect
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from . import mfa, portal_redirect
from .forms import ClubPasswordResetForm, EmailLoginForm
from .rate_limits import retry_after
from .reset_tokens import token_generator


class LimitedPostMixin:
    rate_action = ""
    identity_field = ""

    def post(self, request, *args, **kwargs):
        identity = request.POST.get(self.identity_field, "") if self.identity_field else ""
        wait = retry_after(request, self.rate_action, identity)
        if wait:
            response = render(request, "accounts/rate_limited.html", status=429)
            response["Retry-After"] = str(wait)
            return response
        return super().post(request, *args, **kwargs)


class ClubLoginView(LimitedPostMixin, LoginView):
    authentication_form = EmailLoginForm
    template_name = "accounts/login.html"
    rate_action = "login"
    identity_field = "username"
    next_page = reverse_lazy("accounts:home")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Django supplies the request host as site_name without django.contrib.sites.
        # Leave that key to the shared, published club identity context processor.
        context.pop("site_name", None)
        return context

    def form_valid(self, form):
        response = super().form_valid(form)
        self.request.session.pop(mfa.MARKER, None)
        self.request.session.pop(mfa.PENDING, None)
        self.request.session.pop(portal_redirect.RETURN_TO, None)
        self.request.session[mfa.LOGIN_PENDING] = self.request.user.pk
        if mfa.requires_mfa(self.request.user):
            portal_redirect.remember_destination(self.request, self.get_redirect_url())
            return redirect("accounts:mfa_challenge" if mfa.has_device(self.request.user) else "accounts:mfa_setup")
        mfa.complete_login(self.request)
        return response


class ClubLogoutView(LogoutView):
    next_page = reverse_lazy("accounts:login")


def reset_origin(request):
    if settings.AUTH_LOCAL_RESET_ORIGIN:
        # Local-only settings guard the dev DB; Django validates the host.
        return request.get_host(), request.is_secure()
    try:
        origin = urlsplit(settings.AUTH_RESET_ORIGIN)
        valid = (
            origin.scheme == "https"
            and origin.hostname in settings.ALLOWED_HOSTS
            and not origin.username
            and not origin.password
            and origin.port in (None, 443)
            and origin.path in ("", "/")
            and not origin.query
            and not origin.fragment
        )
    except ValueError:
        valid = False
    if not valid:
        raise ImproperlyConfigured("Password reset requires an approved HTTPS origin.")
    return origin.netloc, True


class ClubPasswordResetView(LimitedPostMixin, PasswordResetView):
    token_generator = token_generator
    form_class = ClubPasswordResetForm
    template_name = "accounts/password_reset.html"
    email_template_name = "accounts/password_reset_email.txt"
    subject_template_name = "accounts/password_reset_subject.txt"
    success_url = reverse_lazy("accounts:password_reset_done")
    rate_action = "reset"
    identity_field = "email"

    def form_valid(self, form):
        if settings.AUTH_RESET_EMAIL_ENABLED:
            domain, use_https = reset_origin(self.request)
            form.save(
                domain_override=domain,
                use_https=use_https,
                subject_template_name=self.subject_template_name,
                email_template_name=self.email_template_name,
                from_email=self.from_email,
                request=self.request,
                token_generator=self.token_generator,
            )
        # Identical response for absent, inactive and unusable-password accounts.
        # SMTP timing remains a residual enumeration risk until the outbox (#06).
        return HttpResponseRedirect(self.get_success_url())


class ClubPasswordResetConfirmView(LimitedPostMixin, PasswordResetConfirmView):
    token_generator = token_generator
    template_name = "accounts/password_reset_confirm.html"
    success_url = reverse_lazy("accounts:password_reset_complete")
    post_reset_login = False
    rate_action = "confirm"

    def get_user(self, uidb64):
        user = super().get_user(uidb64)
        from members.selectors import account_login_allowed

        if user is not None and user.is_active and user.has_usable_password() and account_login_allowed(user):
            return user
        return None


@never_cache
@require_safe
@login_required(login_url="accounts:login")
def home(request, section="dashboard"):
    # Authentication alone does not grant access to protected club data.
    user = mfa.current_account(request)
    if user is None:
        return redirect("accounts:login")
    enabled = mfa.has_device(user)
    if mfa.requires_mfa(user) and not mfa.verified_for(request, user):
        portal_redirect.remember_destination(request, request.get_full_path())
        return redirect("accounts:mfa_challenge" if enabled else "accounts:mfa_setup")
    if section == "security":
        from members import email_changes

        return render(request, "accounts/security.html", {"mfa_enabled": enabled,
                      "can_change_email": email_changes.eligible_member(user) is not None})
    if section == "profile":
        from . import profile_views

        return profile_views.page(request, user)

    from members.models import Member
    from members.selectors import active_member, membership_snapshot

    member = Member.objects.filter(user_id=user.pk).first()
    today = timezone.localdate()
    if member is not None and not active_member(member, today):
        status = membership_snapshot(member, today)["status"]
        return render(request, "accounts/restricted_home.html", {"membership_status": status})

    from website import portal

    with portal.read_projection(request):
        return render(request, "accounts/home.html", {
            "dashboard_sections": portal.dashboard_sections(request, member=member),
        })
