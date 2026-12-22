"""Role administration with explicit, non-transitive delegation.

Local development and explicitly enabled production-like operations use the same
authorization model; unconfigured production settings fail closed.
"""
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from config.environment import isolated_local_development
from config.environment import production_operations_enabled as _production_operations_enabled

from . import mfa
from .models import (
    DirectPermissionGrant,
    Role,
    RoleAdministration,
    RoleAssignment,
    RoleAuditEvent,
    RoleControl,
    RolePermission,
    User,
)
from .permissions import CATALOG, PermissionCode

ADMIN_CODES = {PermissionCode.ROLES_MANAGE, PermissionCode.ROLES_ASSIGN}
BUSINESS_CODES = frozenset(CATALOG) - ADMIN_CODES
FINANCE_AUDITOR_TEMPLATE = "FINANCE_AUDITOR"
FINANCE_AUDITOR_NAME = "Kassenprüfer"


def local_enabled():
    return isolated_local_development()


def production_operations_enabled():
    return _production_operations_enabled()


def operations_enabled():
    return local_enabled() or production_operations_enabled()


def eligible_account(user):
    if not (user.is_active and user.has_usable_password()):
        return False
    if local_enabled():
        return user.email.endswith("@example.invalid")
    return production_operations_enabled() and not user.email.endswith("@example.invalid")


def accounts_queryset():
    if local_enabled():
        return User.objects.filter(is_active=True, email__endswith="@example.invalid")
    if production_operations_enabled():
        return User.objects.filter(is_active=True).exclude(email__endswith="@example.invalid")
    return User.objects.none()


class RecentMFARequired(PermissionDenied):
    """Current authority exists, but the write requires a fresh factor."""


class RoleChangeDenied(PermissionDenied):
    """Fixed, user-facing explanation after authenticating the administrator."""


def current_authority(request, *, write=False, capability=None, step_up=False):
    if not operations_enabled():
        raise PermissionDenied
    actor = mfa.current_account(request, lock=write)
    if (
        actor is None or not eligible_account(actor)
        or not mfa.verified_for(request, actor)
    ):
        raise PermissionDenied
    authority = RoleAdministration.objects.filter(user=actor, revoked_at__isnull=True).first()
    if authority is None:
        raise PermissionDenied
    if not authority.recovery:
        if not (authority.can_manage or authority.can_assign):
            raise PermissionDenied
        if capability and not getattr(authority, capability):
            raise RoleChangeDenied("Dein Konto besitzt nicht die erforderliche Verwaltungsberechtigung.")
    if step_up and not mfa.verified_for(request, actor, recent=True):
        raise RecentMFARequired
    return authority


def lock_control():
    control = RoleControl.objects.select_for_update().filter(pk=1).first()
    if control is None:
        raise PermissionDenied
    return control


def audit(actor, action, *, target=None, role=None, details=None):
    details = dict(details or {})
    if role is not None:
        details.setdefault("role_name", role.name)
    RoleAuditEvent.objects.create(
        actor=actor, action=action, target_user=target, role=role, details=details,
    )


def envelope(authority):
    if authority.recovery:
        return BUSINESS_CODES
    values = authority.delegable_codes
    if not isinstance(values, list) or not all(isinstance(code, str) for code in values):
        raise PermissionDenied
    if not set(values) <= BUSINESS_CODES:
        raise PermissionDenied
    return frozenset(values)


def check_codes(authority, codes):
    if not isinstance(codes, (list, tuple, set, frozenset)):
        raise PermissionDenied
    if not all(isinstance(code, str) for code in codes):
        raise PermissionDenied
    selected = set(codes)
    if not selected <= envelope(authority):
        raise RoleChangeDenied("Mindestens eines der Rechte liegt außerhalb deines ausdrücklich delegierbaren Vergaberahmens.")
    return selected


def live_grants(query):
    now = timezone.now()
    # Include future assignments: editing a role must not create delayed privilege escalation.
    return query.filter(revoked_at__isnull=True).filter(
        Q(valid_until__isnull=True) | Q(valid_until__gt=now)
    )


def managed_ids():
    return RoleAdministration.objects.filter(revoked_at__isnull=True).values("user_id")


def target_account(authority, user_id, *, administrator=False):
    target = User.objects.select_for_update().filter(pk=user_id).first()
    if target is None or not eligible_account(target):
        raise RoleChangeDenied("Das Zielkonto ist nicht für die lokale Rechteverwaltung zugelassen.")
    # Recovery already holds the entire business permission envelope. Its
    # explicit business grants are not an escalation of administration authority.
    # Administration delegation is a separate, step-up protected operation.
    if target.pk == authority.user_id and (administrator or not authority.recovery):
        raise RoleChangeDenied("Die eigene Verwaltungsdelegation kann nicht geändert werden." if administrator else
                               "Nur Recovery-Administratoren dürfen eigene fachliche Rechte verwalten.")
    if not administrator and not authority.recovery and RoleAdministration.objects.filter(
        user=target, revoked_at__isnull=True,
    ).exists():
        raise RoleChangeDenied("Nur Recovery-Administratoren dürfen fachliche Rechte von Verwaltungskonten verwalten.")
    return target


def can_manage_member_target(request, user):
    """Member-bound business grants require object-specific member administration."""
    from members import member_admin
    from members.models import Member

    member = Member.objects.filter(user_id=user.pk).first()
    if member is None:
        # Unbound local technical accounts retain the explicit role delegation guard.
        return True
    return member_admin.allowed(request, member, member_admin.MANAGE)


def require_member_target(request, user):
    if not can_manage_member_target(request, user):
        raise RoleChangeDenied("Für dieses Mitglied fehlt die Berechtigung Mitglieder verwalten.")


def check_role_edit(authority, role):
    previous = set(role.permissions.values_list("permission", flat=True))
    check_codes(authority, previous)
    assignments = live_grants(role.assignments.all())
    if not authority.recovery:
        if assignments.filter(user_id=authority.user_id).exists():
            raise RoleChangeDenied("Diese Rolle ist deinem eigenen Konto zugeordnet. Eine Änderung könnte deine eigenen Rechte erhöhen.")
        if assignments.filter(user_id__in=managed_ids()).exists():
            raise RoleChangeDenied("Diese Rolle ist einem Verwaltungsadministrator zugeordnet und darf nur durch Recovery-Administratoren geändert werden.")
    if assignments.exclude(scope_resource="", scope_id="").exists():
        raise RoleChangeDenied("Diese Rolle besitzt objektbezogene Zuordnungen und kann hier nicht geändert werden.")
    # Never change rights of inactive accounts indirectly. Local synthetic mode
    # additionally keeps the @example.invalid boundary.
    invalid = assignments.exclude(user__is_active=True)
    if local_enabled():
        invalid = invalid.exclude(user__email__endswith="@example.invalid")
    if invalid.exists():
        raise PermissionDenied
    return previous


@transaction.atomic
def bootstrap_local(email):
    if not local_enabled():
        raise PermissionDenied
    control = lock_control()
    if control.initialized or RoleAdministration.objects.exists():
        raise PermissionDenied
    user = User.objects.select_for_update().filter(email__iexact=email).first()
    if user is None or not eligible_account(user) or not mfa.has_device(user):
        raise PermissionDenied
    RoleAdministration.objects.create(
        user=user, recovery=True, can_manage=True, can_assign=True,
    )
    control.initialized = True
    control.save(update_fields=["initialized"])
    audit(user, "recovery.bootstrap", target=user, details={"local_only": True})


@transaction.atomic
def bootstrap_production(email, password):
    """One-time creation of the first real recovery administrator."""
    if not production_operations_enabled():
        raise PermissionDenied
    email = User.objects.normalize_email(email)
    validate_email(email)
    if email.endswith("@example.invalid"):
        raise ValidationError("Für den Pilotbetrieb ist eine echte Administrator-Adresse erforderlich.")
    control = lock_control()
    if control.initialized or RoleAdministration.objects.exists():
        raise PermissionDenied
    if User.objects.filter(email__iexact=email).exists():
        raise PermissionDenied
    candidate = User(email=email)
    validate_password(password, user=candidate)
    user = User.objects.create_user(email, password=password)
    RoleAdministration.objects.create(
        user=user, recovery=True, can_manage=True, can_assign=True,
    )
    control.initialized = True
    control.save(update_fields=["initialized"])
    audit(user, "recovery.bootstrap", target=user, details={"mode": "production"})
    return user


@transaction.atomic
def save_role(request, *, role_id=None, name, description, office_hint, active, codes):
    control = lock_control()
    authority = current_authority(request, write=True, capability="can_manage")
    selected = check_codes(authority, codes)
    name = name.strip()
    if not name or len(name) > 120 or len(office_hint) > 120 or len(description) > 2000:
        raise ValidationError("Ungültige Rollenbeschreibung.")
    role = Role.objects.select_for_update().filter(pk=role_id, archived_at__isnull=True).first() if role_id else None
    if role_id and role is None:
        raise PermissionDenied
    before = {}
    if role is not None:
        previous = check_role_edit(authority, role)
        if control.member_base_role_id == role.pk:
            from .member_base_role import SAFE_CODES

            if not active or not selected or not selected <= SAFE_CODES:
                raise ValidationError("Die automatische Grundrolle muss aktiv bleiben und darf nur normale Mitgliedsrechte enthalten. Zuerst die automatische Zuordnung ändern.")
            if selected != previous and not authority.recovery:
                raise PermissionDenied
        if (
            not (authority.recovery or authority.can_assign)
            and (selected != previous or active != role.is_active)
            and live_grants(role.assignments.all()).exists()
        ):
            raise PermissionDenied
        if selected != previous or active != role.is_active:
            # Editing a live role can change effective rights just like assigning it.
            from members.models import Member

            affected = Member.objects.filter(
                user_id__in=live_grants(role.assignments.all()).values("user_id"),
            ).select_related("user")
            for member in affected:
                require_member_target(request, member.user)
        before = {
            "name": role.name, "description": role.description, "office_hint": role.office_hint,
            "active": role.is_active, "codes": sorted(previous),
        }
    else:
        role = Role()
    role.name = name
    role.description = description
    role.office_hint = office_hint
    role.is_active = active
    role.full_clean()
    role.save()
    role.permissions.exclude(permission__in=selected).delete()
    existing = set(role.permissions.values_list("permission", flat=True))
    RolePermission.objects.bulk_create([
        RolePermission(role=role, permission=code) for code in sorted(selected - existing)
    ])
    audit(authority.user, "role.update" if before else "role.create", role=role, details={
        "before": before,
        "after": {
            "name": name, "description": description, "office_hint": office_hint,
            "active": active, "codes": sorted(selected),
        },
    })
    return role


def _assignment_role(authority, role_id, valid_until):
    role = Role.objects.filter(pk=role_id, is_active=True, archived_at__isnull=True).first()
    if role is None:
        raise PermissionDenied
    if role.template_key == FINANCE_AUDITOR_TEMPLATE and valid_until is None:
        raise ValidationError("Für die Rolle „Kassenprüfer“ ist ein Ablaufdatum erforderlich.")
    selected = check_codes(authority, list(role.permissions.values_list("permission", flat=True)))
    if not selected:
        raise ValidationError("Die Rolle enthält keine Berechtigungen.")
    return role, selected


@transaction.atomic
def assign(request, *, user_id, role_id=None, permission=None, permissions=None, valid_until=None):
    lock_control()
    authority = current_authority(request, write=True, capability="can_assign")
    target = target_account(authority, user_id)
    require_member_target(request, target)
    from members.selectors import bound_account_allows

    if not bound_account_allows(target, timezone.localdate()):
        raise RoleChangeDenied("Für die Rechtevergabe ist eine aktive Mitgliedschaft erforderlich.")
    now = timezone.now()
    if valid_until is not None and (timezone.is_naive(valid_until) or valid_until <= now):
        raise ValidationError("Das Ablaufdatum muss in der Zukunft liegen.")
    if permission is not None and permissions is not None:
        raise ValidationError("Ungültige Rechteauswahl.")
    selected_codes = check_codes(authority, permissions if permissions is not None else ([permission] if permission is not None else []))
    if (role_id is not None) == bool(selected_codes):
        raise ValidationError("Eine Rolle oder mindestens ein Einzelrecht auswählen.")
    if role_id is not None:
        role, selected = _assignment_role(authority, role_id, valid_until)
        query = RoleAssignment.objects.filter(user=target, role=role, scope_resource="", scope_id="", automatic_member_role=False)
        if live_grants(query).exists():
            raise ValidationError("Die Rolle ist bereits zugeordnet.")
        grant = RoleAssignment.objects.create(
            user=target, role=role, valid_from=now, valid_until=valid_until,
        )
        action = "role.assign"
        audit(authority.user, action, target=target, role=role, details={
            "grant_id": grant.pk, "permission": None,
            "valid_until": valid_until.isoformat() if valid_until else None,
        })
        return grant
    existing = set(live_grants(DirectPermissionGrant.objects.filter(
        user=target, permission__in=selected_codes, scope_resource="", scope_id="",
    )).values_list("permission", flat=True))
    if existing:
        raise ValidationError("Mindestens ein ausgewähltes Einzelrecht ist bereits zugeordnet. Es wurde nichts geändert.")
    grants = []
    for code in sorted(selected_codes):
        grant = DirectPermissionGrant.objects.create(
            user=target, permission=code, valid_from=now, valid_until=valid_until,
        )
        audit(authority.user, "permission.assign", target=target, details={
            "grant_id": grant.pk, "permission": code,
            "valid_until": valid_until.isoformat() if valid_until else None,
        })
        grants.append(grant)
    return grants


@transaction.atomic
def revoke(request, *, kind, grant_id):
    lock_control()
    authority = current_authority(request, write=True, capability="can_assign")
    if kind not in ("role", "permission"):
        raise PermissionDenied
    model = RoleAssignment if kind == "role" else DirectPermissionGrant
    grant = model.objects.filter(pk=grant_id, revoked_at__isnull=True).first()
    if grant is None or grant.scope_resource or grant.scope_id:
        raise PermissionDenied
    target = target_account(authority, grant.user_id)
    require_member_target(request, target)
    role = grant.role if kind == "role" else None
    codes = list(role.permissions.values_list("permission", flat=True)) if role else [grant.permission]
    check_codes(authority, codes)
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    audit(authority.user, f"{kind}.revoke", target=target, role=role, details={
        "grant_id": grant.pk, "permission": grant.permission if kind == "permission" else None,
    })


@transaction.atomic
def set_authority(request, *, user_id, recovery, can_manage, can_assign, codes):
    lock_control()
    actor = current_authority(request, write=True, step_up=True)
    if not actor.recovery:
        raise PermissionDenied
    target = target_account(actor, user_id, administrator=True)
    if not mfa.has_device(target):
        raise ValidationError("Das Zielkonto benötigt bereits einen Authenticator.")
    selected = check_codes(actor, codes)
    if not recovery and not (can_manage or can_assign):
        raise ValidationError("Mindestens eine Verwaltungsberechtigung auswählen.")
    previous = RoleAdministration.objects.filter(user=target).first()
    # Recovery authority is explicitly granted, never inferred from ordinary role codes.
    if previous and previous.revoked_at is None and previous.recovery and not recovery:
        raise ValidationError("Recovery-Zuordnung zuerst ausdrücklich widerrufen.")
    before = authority_snapshot(previous)
    authority, _ = RoleAdministration.objects.update_or_create(user=target, defaults={
        "recovery": recovery, "can_manage": recovery or can_manage,
        "can_assign": recovery or can_assign, "delegable_codes": [] if recovery else sorted(selected),
        "revoked_at": None,
    })
    audit(actor.user, "authority.set", target=target, details={
        "before": before, "after": authority_snapshot(authority),
    })


def authority_snapshot(authority):
    if authority is None:
        return {}
    return {
        "recovery": authority.recovery, "can_manage": authority.can_manage,
        "can_assign": authority.can_assign, "codes": authority.delegable_codes,
        "revoked": authority.revoked_at is not None,
    }


@transaction.atomic
def revoke_authority(request, *, user_id):
    lock_control()
    actor = current_authority(request, write=True, step_up=True)
    if not actor.recovery or actor.user_id == user_id:
        raise PermissionDenied
    target = RoleAdministration.objects.filter(user_id=user_id, revoked_at__isnull=True).first()
    if target is None:
        raise PermissionDenied
    if target.recovery:
        others = accounts_queryset().filter(
            role_administration__recovery=True, role_administration__revoked_at__isnull=True,
            mfa_device__isnull=False,
        ).exclude(pk=target.user_id)
        if not any(eligible_account(item) for item in others):
            raise PermissionDenied
    before = authority_snapshot(target)
    target.revoked_at = timezone.now()
    target.save(update_fields=["revoked_at"])
    audit(actor.user, "authority.revoke", target=target.user, details={
        "before": before, "after": authority_snapshot(target),
    })


@transaction.atomic
def archive_role(request, *, role_id):
    """Remove an unused role from normal administration, retaining its history."""
    control = lock_control()
    authority = current_authority(request, write=True, capability="can_manage")
    role = Role.objects.select_for_update().filter(pk=role_id, archived_at__isnull=True).first()
    if role is None:
        raise PermissionDenied
    check_codes(authority, list(role.permissions.values_list("permission", flat=True)))
    if control.member_base_role_id == role.pk:
        raise ValidationError("Zuerst die automatische Grundrollenzuordnung deaktivieren.")
    if live_grants(role.assignments.all()).exists():
        raise ValidationError("Die Rolle ist noch zugeordnet. Entziehe zuerst alle aktuellen und zukünftigen Zuordnungen.")
    role.archived_at = timezone.now()
    role.is_active = False
    role.save(update_fields=["archived_at", "is_active"])
    audit(authority.user, "role.archive", role=role, details={
        "name": role.name, "archived_at": role.archived_at.isoformat(),
    })
