"""German role-administration screens; local synthetic environment only."""
from functools import wraps

from django import forms
from django.contrib.auth.hashers import UNUSABLE_PASSWORD_PREFIX
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError
from django.db.models import Exists, OuterRef
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods, require_safe

from . import member_base_role, role_admin
from .models import (
    DirectPermissionGrant,
    Role,
    RoleAdministration,
    RoleAssignment,
    RoleAuditEvent,
    RoleControl,
    User,
)
from .permissions import PermissionCode

PAGE_SIZE = 50


def choices(authority):
    return [(code, label) for code, label in PermissionCode.choices
            if code in role_admin.envelope(authority)]


def visible_roles(authority):
    allowed = role_admin.envelope(authority)
    return [
        role for role in Role.objects.filter(archived_at__isnull=True).annotate(
            has_live_assignments=Exists(role_admin.live_grants(RoleAssignment.objects.filter(role_id=OuterRef("pk")))),
        ).prefetch_related("permissions").order_by("name")
        if {item.permission for item in role.permissions.all()} <= allowed
    ]


def accounts(authority, *, administrators=False):
    query = User.objects.filter(is_active=True, email__endswith="@example.invalid")
    if administrators or not authority.recovery:
        query = query.exclude(pk=authority.user_id)
    if not administrators and not authority.recovery:
        query = query.exclude(pk__in=role_admin.managed_ids())
    return query.exclude(password__startswith=UNUSABLE_PASSWORD_PREFIX).order_by("email")


class RoleForm(forms.Form):
    name = forms.CharField(label="Rollenname", max_length=120)
    description = forms.CharField(
        label="Beschreibung", max_length=2000, required=False, widget=forms.Textarea(attrs={"rows": 3}),
    )
    office_hint = forms.CharField(label="Vereinsfunktion (Hinweis)", max_length=120, required=False)
    active = forms.BooleanField(label="Aktiv", required=False, initial=True)
    codes = forms.MultipleChoiceField(
        label="Berechtigungen", required=False, widget=forms.CheckboxSelectMultiple,
    )

    def __init__(self, authority, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["codes"].choices = choices(authority)


class GrantForm(forms.Form):
    user = forms.ModelChoiceField(label="Benutzerkonto", queryset=User.objects.none())
    role = forms.ChoiceField(label="Rolle", required=False)
    permissions = forms.MultipleChoiceField(
        label="Einzelrechte", required=False, widget=forms.CheckboxSelectMultiple,
    )
    valid_until = forms.DateTimeField(
        label="Gültig bis (optional, Ortszeit)", required=False,
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
    )

    def __init__(self, authority, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["user"].queryset = accounts(authority)
        self.fields["role"].choices = [("", "Keine Rolle")] + [
            (str(role.pk), role.name) for role in visible_roles(authority)
            if role.is_active and role.permissions.all()
        ]
        self.fields["permissions"].choices = choices(authority)
        self.fields["user"].empty_label = "Bitte Konto auswählen"
        if authority.recovery:
            self.fields["user"].help_text = "Als Recovery-Administrator kannst du auch dein eigenes Konto auswählen."

    def clean(self):
        data = super().clean()
        if bool(data.get("role")) == bool(data.get("permissions")):
            raise ValidationError("Eine Rolle oder mindestens ein Einzelrecht auswählen.")
        return data


class AuthorityForm(forms.Form):
    user = forms.ModelChoiceField(label="Benutzerkonto", queryset=User.objects.none())
    recovery = forms.BooleanField(label="Recovery-Administration", required=False)
    can_manage = forms.BooleanField(label="Rollen pflegen", required=False)
    can_assign = forms.BooleanField(label="Rollen und Einzelrechte zuweisen", required=False)
    codes = forms.MultipleChoiceField(
        label="Ausdrücklich delegierbare Rechte", required=False, widget=forms.CheckboxSelectMultiple,
    )

    def __init__(self, authority, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["user"].queryset = accounts(authority, administrators=True).filter(
            mfa_device__isnull=False,
        )
        self.fields["user"].empty_label = "Bitte MFA-Konto auswählen"
        self.fields["codes"].choices = choices(authority)


def explain_denial(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        try:
            return view(request, *args, **kwargs)
        except role_admin.RecentMFARequired:
            return render(request, "accounts/role_admin_denied.html", {"recent_required": True}, status=403)
        except role_admin.RoleChangeDenied as error:
            return render(request, "accounts/role_admin_denied.html", {"detail": str(error)}, status=403)
        except PermissionDenied:
            return render(request, "accounts/role_admin_denied.html", status=403)
    return wrapped


def add_service_error(form, error):
    if isinstance(error, ValidationError):
        form.add_error(None, " ".join(error.messages))
    else:
        form.add_error(None, "Änderung nicht zulässig oder bereits vorhanden.")


@never_cache
@require_safe
@explain_denial
def overview(request):
    authority = role_admin.current_authority(request)
    allowed = role_admin.envelope(authority)
    roles = visible_roles(authority)
    role_ids = [role.pk for role in roles]
    targets = accounts(authority)
    role_grants = Paginator(role_admin.live_grants(RoleAssignment.objects.filter(
        user__in=targets, role_id__in=role_ids, scope_resource="", scope_id="",
    )).select_related("user", "role").order_by("user__email", "pk"), PAGE_SIZE).get_page(
        request.GET.get("roles")
    )
    permission_grants = Paginator(role_admin.live_grants(DirectPermissionGrant.objects.filter(
        user__in=targets, permission__in=allowed, scope_resource="", scope_id="",
    )).select_related("user").order_by("user__email", "pk"), PAGE_SIZE).get_page(
        request.GET.get("permissions")
    )
    administrators = (
        RoleAdministration.objects.filter(revoked_at__isnull=True)
        .select_related("user").order_by("user__email")[:PAGE_SIZE] if authority.recovery else []
    )
    events = (
        RoleAuditEvent.objects.select_related("actor", "target_user", "role")
        .order_by("-created_at", "-pk")[:PAGE_SIZE] if authority.recovery else []
    )
    control = RoleControl.objects.filter(pk=1).select_related("member_base_role").first()
    return render(request, "accounts/role_admin.html", {
        "authority": authority, "roles": roles, "role_grants": role_grants,
        "permission_grants": permission_grants, "administrators": administrators,
        "events": events, "recent": role_admin.mfa.is_verified(request, recent=True),
        "base_role": control.member_base_role if control else None,
    })


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
@explain_denial
def role_edit(request, role_id=None):
    authority = role_admin.current_authority(request, capability="can_manage")
    role = None
    if role_id is not None:
        role = next((item for item in visible_roles(authority) if item.pk == role_id), None)
        if role is None:
            raise PermissionDenied
    initial = {
        "name": role.name, "description": role.description, "office_hint": role.office_hint,
        "active": role.is_active, "codes": list(role.permissions.values_list("permission", flat=True)),
    } if role else {"active": True}
    form = RoleForm(
        authority, request.POST if request.method == "POST" else None, initial=initial,
    )
    if request.method == "POST" and form.is_valid():
        try:
            role_admin.save_role(request, role_id=role_id, **form.cleaned_data)
        except (ValidationError, IntegrityError) as error:
            add_service_error(form, error)
        else:
            return redirect("accounts:role_admin")
    return render(request, "accounts/role_admin_form.html", {
        "form": form, "heading": "Rolle bearbeiten" if role else "Rolle anlegen", "recovery_business_grants": authority.recovery,
    })


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
@explain_denial
def grant_create(request):
    authority = role_admin.current_authority(request, capability="can_assign")
    form = GrantForm(authority, request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            role_admin.assign(
                request, user_id=data["user"].pk, role_id=int(data["role"]) if data["role"] else None,
                permissions=data["permissions"], valid_until=data["valid_until"],
            )
        except (ValidationError, IntegrityError) as error:
            add_service_error(form, error)
        else:
            return redirect("accounts:role_admin")
    return render(request, "accounts/role_admin_form.html", {
        "form": form, "heading": "Rolle oder Einzelrechte zuweisen", "recovery_business_grants": authority.recovery,
        "no_targets": not form.fields["user"].queryset.exists(),
        "target_hint": "Es gibt kein geeignetes aktives Testkonto mit einem verwendbaren Passwort."
                       if authority.recovery else "Es gibt kein anderes aktives Testkonto ohne Verwaltungsdelegation mit einem verwendbaren Passwort.",
    })


@never_cache
@csrf_protect
@require_http_methods(["POST"])
@explain_denial
def grant_revoke(request, kind, grant_id):
    role_admin.revoke(request, kind=kind, grant_id=grant_id)
    return redirect("accounts:role_admin")


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
@explain_denial
def authority_edit(request):
    authority = role_admin.current_authority(request)
    if not authority.recovery:
        raise PermissionDenied
    form = AuthorityForm(authority, request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data.copy()
        data["user_id"] = data.pop("user").pk
        try:
            role_admin.set_authority(request, **data)
        except (ValidationError, IntegrityError) as error:
            add_service_error(form, error)
        else:
            return redirect("accounts:role_admin")
    return render(request, "accounts/role_admin_form.html", {
        "form": form, "heading": "Verwaltungsrechte delegieren", "step_up_required": True,
        "no_targets": not form.fields["user"].queryset.exists(),
        "target_hint": "Es gibt kein anderes aktives Testkonto mit eingerichtetem Authenticator. Melde dich mit einem zweiten Konto an und richte dort zuerst MFA ein.",
    })


@never_cache
@csrf_protect
@require_http_methods(["POST"])
@explain_denial
def authority_revoke(request, user_id):
    role_admin.revoke_authority(request, user_id=user_id)
    return redirect("accounts:role_admin")


@never_cache
@csrf_protect
@require_http_methods(["POST"])
@explain_denial
def role_archive(request, role_id):
    try:
        role_admin.archive_role(request, role_id=role_id)
    except ValidationError as error:
        return render(request, "accounts/role_admin_denied.html", {
            "detail": " ".join(error.messages),
        }, status=409)
    return redirect("accounts:role_admin")


class BaseRoleForm(forms.Form):
    role = forms.ChoiceField(label="Automatische Grundrolle", required=False)
    expected = forms.CharField(required=False, widget=forms.HiddenInput)
    sync_existing = forms.BooleanField(
        label="Auch bereits aktivierte, berechtigte Mitgliedskonten zuordnen", required=False,
        help_text="Kann bewusst erneut ausgeführt werden. Manuelle Rollen und Einzelrechte bleiben erhalten.",
    )
    confirm = forms.BooleanField(label="Ich bestätige die Änderung der automatischen Rechtezuordnung.")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["role"].choices = [("", "Keine automatische Grundrolle")] + [
            (str(role.pk), role.name) for role in member_base_role.eligible_roles()
        ]


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
@explain_denial
def base_role_edit(request):
    authority = role_admin.current_authority(request)
    if not authority.recovery:
        raise PermissionDenied
    control = RoleControl.objects.filter(pk=1).first()
    if control is None:
        raise PermissionDenied
    current = str(control.member_base_role_id or "")
    form = BaseRoleForm(request.POST if request.method == "POST" else None,
                        initial={"role": current, "expected": current})
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            member_base_role.configure(request, role_id=int(data["role"]) if data["role"] else None,
                                       expected=data["expected"], sync_existing=data["sync_existing"])
        except (ValidationError, IntegrityError) as error:
            add_service_error(form, error)
        else:
            return redirect("accounts:role_admin")
    return render(request, "accounts/role_admin_form.html", {
        "form": form, "heading": "Automatische Grundrolle festlegen", "recovery_business_grants": True,
    })
