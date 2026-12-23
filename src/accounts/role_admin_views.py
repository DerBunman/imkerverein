"""German role-administration screens; local synthetic environment only."""
from functools import wraps

from django import forms
from django.contrib import messages
from django.contrib.auth.hashers import UNUSABLE_PASSWORD_PREFIX
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods, require_safe

from . import audit_display, member_base_role, role_admin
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
from .widgets import PermissionCheckboxSelect

PAGE_SIZE = 50


def choices(authority):
    return [
        (code, label)
        for code, label in PermissionCode.choices if code in role_admin.envelope(authority)
    ]


def visible_roles(authority):
    allowed = role_admin.envelope(authority)
    return [
        role for role in Role.objects.filter(archived_at__isnull=True).annotate(
            has_live_assignments=Exists(role_admin.live_grants(RoleAssignment.objects.filter(role_id=OuterRef("pk")))),
        ).prefetch_related("permissions").order_by("name")
        if {item.permission for item in role.permissions.all()} <= allowed
    ]


def accounts(authority, *, administrators=False):
    query = role_admin.accounts_queryset()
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
        label="Berechtigungen", required=False, widget=PermissionCheckboxSelect,
    )

    def __init__(self, authority, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["codes"].choices = choices(authority)
        self.fields["codes"].help_text = (
            "Nicht privilegierte Mitgliedsrechte sind normale Mitgliedsfunktionen ohne MFA und können in der "
            "automatischen Grundrolle verwendet werden. Privilegierte Rechte erfordern MFA und ggf. Objekt-Scope; "
            "sie werden separat vergeben."
        )


def member_identities(request, user_ids):
    """Names/links require the existing member object scope, not role authority alone."""
    from members import member_admin

    return {member.user_id: member for member in member_admin.visible(request).filter(user_id__in=user_ids)}


def account_identity(user, members):
    member = members.get(user.pk)
    return {
        "name": f"{member.given_names} {member.family_name}" if member else user.email,
        "email": user.email,
        "member": member,
    }


def audit_entries(request, events):
    events = list(events)
    user_ids = {key for event in events for key in (event.actor_id, event.target_user_id) if key}
    return audit_display.role_entries(events, member_identities(request, user_ids))


class IdentityChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        identity = getattr(self, "identities", {}).get(obj.pk)
        return f"{identity.given_names} {identity.family_name} – {obj.email}" if identity else obj.email


class GrantForm(forms.Form):
    user = IdentityChoiceField(label="Mitglied / Benutzerkonto", queryset=User.objects.none())
    role = forms.ChoiceField(label="Rolle", required=False)
    permissions = forms.MultipleChoiceField(
        label="Einzelrechte", required=False, widget=PermissionCheckboxSelect,
    )
    valid_until = forms.DateTimeField(
        label="Gültig bis (optional, Ortszeit)", required=False,
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
    )

    def __init__(self, authority, *args, request=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["user"].queryset = accounts(authority)
        self.fields["role"].choices = [("", "Keine Rolle")] + [
            (str(role.pk), role.name) for role in visible_roles(authority)
            if role.is_active and role.permissions.all()
        ]
        self.fields["permissions"].choices = choices(authority)
        if request is not None:
            self.fields["user"].identities = member_identities(request, self.fields["user"].queryset.values("pk"))
        self.fields["user"].empty_label = "Bitte Konto auswählen"
        if authority.recovery:
            self.fields["user"].help_text = "Als Recovery-Administrator kannst du auch dein eigenes Konto auswählen."

    def clean(self):
        data = super().clean()
        if bool(data.get("role")) == bool(data.get("permissions")):
            raise ValidationError("Eine Rolle oder mindestens ein Einzelrecht auswählen.")
        return data


class AuthorityForm(forms.Form):
    user = IdentityChoiceField(label="Mitglied / Benutzerkonto", queryset=User.objects.none())
    recovery = forms.BooleanField(label="Recovery-Administration", required=False)
    can_manage = forms.BooleanField(label="Rollen pflegen", required=False)
    can_assign = forms.BooleanField(label="Rollen und Einzelrechte zuweisen", required=False)
    codes = forms.MultipleChoiceField(
        label="Ausdrücklich delegierbare Rechte", required=False, widget=PermissionCheckboxSelect,
    )

    def __init__(self, authority, *args, request=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["user"].queryset = accounts(authority, administrators=True).filter(
            mfa_device__isnull=False,
        )
        if request is not None:
            self.fields["user"].identities = member_identities(request, self.fields["user"].queryset.values("pk"))
        self.fields["user"].empty_label = "Bitte MFA-Konto auswählen"
        self.fields["codes"].choices = choices(authority)


def step_up_return_to(request, kwargs):
    """Return to a safe GET view; never replay a rejected mutation."""
    if request.method in {"GET", "HEAD"}:
        return request.get_full_path()
    name = request.resolver_match.view_name if request.resolver_match else ""
    if name in {"member_admin:account_access", "member_admin:rights"}:
        anchor = "#member-online-account" if name.endswith("account_access") else "#member-rights"
        return reverse("member_admin:detail", kwargs={"key": kwargs["key"]}) + anchor
    if name == "accounts:role_account":
        return reverse(name, kwargs={"user_id": kwargs["user_id"]})
    if name in {"accounts:role_authority", "accounts:role_authority_revoke"}:
        return reverse("accounts:role_authority")
    return reverse("accounts:role_admin")


def explain_denial(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        try:
            return view(request, *args, **kwargs)
        except role_admin.RecentMFARequired:
            return render(request, "accounts/role_admin_denied.html", {
                "recent_required": True, "mfa_return_to": step_up_return_to(request, kwargs),
            }, status=403)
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
    from members import member_admin

    authority = role_admin.current_authority(request)
    allowed = role_admin.envelope(authority)
    roles = visible_roles(authority)
    role_ids = [role.pk for role in roles]
    targets = accounts(authority)
    query = request.GET.get("q", "").strip()[:150]
    if query:
        matching = member_admin.visible(request).filter(
            Q(given_names__icontains=query) | Q(family_name__icontains=query),
        ).values("user_id")
        targets = targets.filter(Q(email__icontains=query) | Q(pk__in=matching))
    people = Paginator(targets, PAGE_SIZE).get_page(request.GET.get("people"))
    ids = [user.pk for user in people]
    role_grants = list(role_admin.live_grants(RoleAssignment.objects.filter(
        user_id__in=ids, role_id__in=role_ids, scope_resource="", scope_id="",
    )).select_related("user", "role").order_by("role__name", "pk"))
    permission_grants = list(role_admin.live_grants(DirectPermissionGrant.objects.filter(
        user_id__in=ids, permission__in=allowed, scope_resource="", scope_id="",
    )).select_related("user").order_by("permission", "pk"))
    identities = member_identities(request, ids)
    rows = []
    for user in people:
        identity = account_identity(user, identities)
        member = identity["member"]
        identity.update({
            "roles": [grant for grant in role_grants if grant.user_id == user.pk],
            "permissions": [grant for grant in permission_grants if grant.user_id == user.pk],
            "url": (reverse("member_admin:detail", kwargs={"key": member.pk}) + "#member-rights"
                    if member else reverse("accounts:role_account", kwargs={"user_id": user.pk})),
        })
        rows.append(identity)
    administrators = (
        RoleAdministration.objects.filter(revoked_at__isnull=True)
        .select_related("user").order_by("user__email")[:PAGE_SIZE] if authority.recovery else []
    )
    events_page = Paginator(
        RoleAuditEvent.objects.select_related("actor", "target_user", "role").order_by("-created_at", "-pk"),
        PAGE_SIZE,
    ).get_page(request.GET.get("audit_page")) if authority.recovery else None
    events = audit_entries(request, events_page) if events_page is not None else []
    admin_identities = member_identities(request, [item.user_id for item in administrators])
    for item in administrators:
        item.identity = account_identity(item.user, admin_identities)
    control = RoleControl.objects.filter(pk=1).select_related("member_base_role").first()
    return render(request, "accounts/role_admin.html", {
        "authority": authority, "roles": roles, "role_grants": role_grants,
        "permission_grants": permission_grants, "administrators": administrators,
        "people": people, "account_rows": rows, "query": query,
        "events": events, "events_page": events_page, "recent": role_admin.mfa.is_verified(request, recent=True),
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
    form = GrantForm(authority, request.POST if request.method == "POST" else None, request=request)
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
    form = AuthorityForm(authority, request.POST if request.method == "POST" else None, request=request)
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
        "base_role_options": member_base_role.role_options(), "show_base_role_options": True,
        "safe_permission_labels": member_base_role.safe_permission_labels(),
    })


class AccountGrantForm(forms.Form):
    roles = forms.MultipleChoiceField(label="Weitere Rollen", required=False, widget=forms.CheckboxSelectMultiple)
    permissions = forms.MultipleChoiceField(label="Zusätzliche Einzelrechte", required=False,
                                           widget=forms.CheckboxSelectMultiple)
    valid_until = forms.DateTimeField(label="Gültig bis (optional)", required=False,
                                     widget=forms.DateTimeInput(attrs={"type": "datetime-local"}))

    def __init__(self, authority, user, *args, **kwargs):
        super().__init__(*args, **kwargs)
        assigned = set(role_admin.live_grants(RoleAssignment.objects.filter(
            user=user, automatic_member_role=False, scope_resource="", scope_id="",
        )).values_list("role_id", flat=True))
        self.fields["roles"].choices = [(str(role.pk), role.name) for role in visible_roles(authority)
                                       if role.is_active and role.permissions.all() and role.pk not in assigned]
        direct = set(role_admin.live_grants(DirectPermissionGrant.objects.filter(
            user=user, scope_resource="", scope_id="",
        )).values_list("permission", flat=True))
        self.fields["permissions"].choices = [(code, label) for code, label in choices(authority) if code not in direct]

    def clean(self):
        data = super().clean()
        if not data.get("roles") and not data.get("permissions"):
            raise ValidationError("Mindestens eine Rolle oder ein Einzelrecht auswählen.")
        return data


def rights_panel(request, user, *, member=None):
    """Only existing target/authority envelope; no additional permissions granted."""
    try:
        authority = role_admin.current_authority(request)
    except PermissionDenied:
        return None
    if user is None:
        return {"offline": True} if member else None
    if not accounts(authority).filter(pk=user.pk).exists():
        return None
    roles = visible_roles(authority)
    allowed = role_admin.envelope(authority)
    grants = role_admin.live_grants(RoleAssignment.objects.filter(
        user=user, role_id__in=[role.pk for role in roles], scope_resource="", scope_id="",
    )).select_related("role").order_by("role__name", "pk")
    direct = role_admin.live_grants(DirectPermissionGrant.objects.filter(
        user=user, permission__in=allowed, scope_resource="", scope_id="",
    )).order_by("permission", "pk")
    from members.selectors import bound_account_allows

    can_manage_member = role_admin.can_manage_member_target(request, user)
    can_assign = ((authority.recovery or authority.can_assign) and can_manage_member
                  and bound_account_allows(user, timezone.localdate()))
    return {
        "user": user, "roles": grants, "permissions": direct, "can_assign": can_assign,
        "missing_member_manage": not can_manage_member,
        "can_view_audit": authority.recovery,
        "audit_entries": audit_entries(request, RoleAuditEvent.objects.filter(target_user=user)
            .select_related("actor", "target_user", "role").order_by("-created_at", "-pk")[:20]) if authority.recovery else [],
        "form": AccountGrantForm(authority, user) if can_assign else None,
        "now": timezone.now(),
        "action": (reverse("member_admin:rights", kwargs={"key": member.pk}) if member
                   else reverse("accounts:role_account", kwargs={"user_id": user.pk})),
    }


@transaction.atomic
def change_account_rights(request, *, user_id=None, member_key=None):
    """Resolve the target on the server under the shared mutation lock."""
    role_admin.lock_control()
    authority = role_admin.current_authority(request, write=True, capability="can_assign")
    if member_key is not None:
        from members import member_admin
        from members.models import Member

        member = get_object_or_404(Member.objects.select_for_update(), pk=member_key)
        if not member_admin.allowed(request, member, member_admin.MANAGE):
            raise role_admin.RoleChangeDenied("Für dieses Mitglied fehlt die Berechtigung Mitglieder verwalten.")
        user_id = member.user_id
    target = role_admin.target_account(authority, user_id)
    role_admin.require_member_target(request, target)
    from members.selectors import bound_account_allows

    if not bound_account_allows(target, timezone.localdate()):
        raise PermissionDenied
    if request.POST.get("expected_user") != str(target.pk):
        raise ValidationError("Das Zielkonto wurde geändert. Bitte neu laden.")
    action = request.POST.get("action")
    if action == "assign":
        form = AccountGrantForm(authority, target, request.POST)
        if not form.is_valid():
            raise ValidationError(" ".join(str(error) for errors in form.errors.values() for error in errors))
        data = form.cleaned_data
        for role_id in sorted(set(data["roles"])):
            role_admin.assign(request, user_id=target.pk, role_id=int(role_id), valid_until=data["valid_until"])
        if data["permissions"]:
            role_admin.assign(request, user_id=target.pk, permissions=data["permissions"], valid_until=data["valid_until"])
    elif action == "revoke":
        kind = request.POST.get("kind")
        if kind not in {"role", "permission"}:
            raise PermissionDenied
        try:
            grant_id = int(request.POST.get("grant", ""))
        except ValueError as error:
            raise PermissionDenied from error
        model = RoleAssignment if kind == "role" else DirectPermissionGrant
        if not model.objects.filter(pk=grant_id, user=target, scope_resource="", scope_id="").exists():
            raise PermissionDenied
        role_admin.revoke(request, kind=kind, grant_id=grant_id)
    else:
        raise PermissionDenied


def save_account_rights(request, **target):
    try:
        change_account_rights(request, **target)
    except (ValidationError, IntegrityError) as error:
        messages.error(request, " ".join(error.messages) if isinstance(error, ValidationError)
                       else "Die Zuordnung konnte nicht gespeichert werden.")
    else:
        messages.success(request, "Rollen und Rechte aktualisiert.")


@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
@explain_denial
def account_rights(request, user_id):
    authority = role_admin.current_authority(request)
    user = get_object_or_404(accounts(authority), pk=user_id)
    if request.method == "POST":
        save_account_rights(request, user_id=user.pk)
        return redirect("accounts:role_account", user_id=user.pk)
    identity = account_identity(user, member_identities(request, [user.pk]))
    return render(request, "accounts/account_rights.html", {
        "identity": identity, "rights": rights_panel(request, user),
    })
