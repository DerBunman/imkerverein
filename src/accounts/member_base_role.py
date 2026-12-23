"""Explicit local configuration and provenance for automatic ordinary member grants."""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from . import invitations, role_admin
from .models import Role, RoleAssignment, RoleControl
from .permissions import CATALOG, PermissionCode

MAX_SYNC = 10000
SAFE_CODES = frozenset(code for code, rule in CATALOG.items() if not rule.privileged)


def safe_permission_labels():
    return [label for code, label in PermissionCode.choices if code in SAFE_CODES]


def role_options():
    """Explain exclusions without weakening the automatic grant policy."""
    options = []
    for role in Role.objects.filter(archived_at__isnull=True).prefetch_related("permissions").order_by("name"):
        permissions = list(role.permissions.all())
        reasons = []
        if not role.is_active:
            reasons.append("Rolle ist inaktiv")
        if not permissions:
            reasons.append("Keine Berechtigungen konfiguriert")
        blocked = [item.get_permission_display() for item in permissions if item.permission not in SAFE_CODES]
        if blocked:
            reasons.append("Privilegierte Rechte: " + ", ".join(blocked))
        options.append({"role": role, "eligible": not reasons, "reason": "; ".join(reasons)})
    return options


def eligible_roles():
    return [role for role in Role.objects.filter(is_active=True, archived_at__isnull=True)
            .prefetch_related("permissions").order_by("name")
            if role.permissions.all() and all(item.permission in SAFE_CODES for item in role.permissions.all())]


def valid_role(role):
    return bool(role and role.is_active and role.archived_at is None
                and (codes := set(role.permissions.values_list("permission", flat=True)))
                and codes <= SAFE_CODES)


def eligible_member(member):
    from members.member_invites import active, unique_address

    return bool(member and member.user_id and role_admin.eligible_account(member.user)
                and active(member) and unique_address(member)
                and member.user.email == member.contact_email.strip().lower()
                and invitations.has_verified_email(member.user))


def grant_scope(user, permission):
    """Automatic grants fail closed on membership loss even before lifecycle cleanup."""
    manual = Q(automatic_member_role=False)
    if permission not in SAFE_CODES or not role_admin.operations_enabled():
        return manual
    from members.models import Member

    member = Member.objects.filter(user_id=user.pk).select_related("user").first()
    if not eligible_member(member):
        return manual
    control = RoleControl.objects.filter(pk=1).first()
    if control is None or not control.member_base_role_id or not valid_role(control.member_base_role):
        return manual
    return manual | Q(automatic_member_role=True, role_id=control.member_base_role_id,
                      scope_resource="", scope_id="")


def assign_member(member, actor, *, control=None):
    """Caller holds RoleControl inside an atomic membership/activation transaction."""
    control = control or role_admin.lock_control()
    role = control.member_base_role
    if not valid_role(role) or not eligible_member(member):
        return False
    grants = RoleAssignment.objects.filter(user_id=member.user_id, role=role,
                                           automatic_member_role=True)
    if role_admin.live_grants(grants).exists():
        return False
    grant = RoleAssignment.objects.create(user_id=member.user_id, role=role, automatic_member_role=True)
    role_admin.audit(actor, "member_base.assign", target=member.user, role=role,
                     details={"grant_id": grant.pk, "member": str(member.pk)})
    return True


@transaction.atomic
def configure(request, *, role_id, expected, sync_existing):
    control = role_admin.lock_control()
    authority = role_admin.current_authority(request, write=True)
    if not authority.recovery:
        raise PermissionDenied
    if str(control.member_base_role_id or "") != expected:
        raise ValidationError("Die Einstellung wurde inzwischen geändert. Bitte neu laden.")
    role = Role.objects.select_for_update().filter(pk=role_id).first() if role_id else None
    if role_id and not valid_role(role):
        raise ValidationError("Nur aktive Rollen mit ausschließlich normalen Mitgliedsrechten sind zulässig.")
    previous = control.member_base_role_id
    if previous != role_id:
        old = role_admin.live_grants(RoleAssignment.objects.filter(automatic_member_role=True))
        now = timezone.now()
        for grant in old.select_related("user", "role"):
            grant.revoked_at = now
            grant.save(update_fields=["revoked_at"])
            role_admin.audit(authority.user, "member_base.revoke", target=grant.user, role=grant.role,
                             details={"grant_id": grant.pk})
        control.member_base_role = role
        control.save(update_fields=["member_base_role"])
    count = 0
    if role and sync_existing:
        from members.models import Member

        members = list(Member.objects.filter(user__isnull=False).select_related("user").order_by("pk")[:MAX_SYNC + 1])
        if len(members) > MAX_SYNC:
            raise ValidationError("Zu viele Konten für die gemeinsame Zuordnung.")
        for member in members:
            count += assign_member(member, authority.user, control=control)
    role_admin.audit(authority.user, "member_base.configure", role=role,
                     details={"previous": previous, "selected": role_id,
                              "sync_existing": sync_existing, "assigned": count})
    return count
