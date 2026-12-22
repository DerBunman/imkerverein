"""Explicit local account locks, independent of the membership timeline."""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from accounts import invitations, mfa, role_admin
from accounts.models import DirectPermissionGrant, RoleAdministration, RoleAssignment, User
from accounts.permissions import PermissionCode

from . import import_service, member_admin, member_invites
from .models import Member, MemberChange
from .selectors import membership_snapshot


def can_manage(request, member):
    return all(member_admin.allowed(request, member, code) for code in (
        member_admin.MANAGE, member_admin.ACCOUNT_READ, PermissionCode.MEMBER_ACCOUNTS_MANAGE,
    ))


def latest_change(member):
    return member.changes.filter(action__in=(
        "account_locked", "account_unlocked", "lifecycle_access_revoked",
    )).order_by("-pk").first()


def revision(member, user):
    change = latest_change(member)
    return import_service.fingerprint({
        "member": member.pk, "user": user.pk, "active": user.is_active, "epoch": user.mfa_epoch,
        "archive": member.archived_at, "change": change.pk if change else None,
        "lifecycle": member.lifecycle_events.order_by("-pk").values_list("pk", flat=True).first(),
    })


def protected_target(request, user):
    return (user.pk == request.user.pk or user.is_staff or user.is_superuser
            or RoleAdministration.objects.filter(user=user, revoked_at__isnull=True).exists())


def live_privileged(user):
    return (
        role_admin.live_grants(RoleAssignment.objects.filter(
            user=user, role__permissions__permission__in=mfa.PRIVILEGED,
        )).exists()
        or role_admin.live_grants(DirectPermissionGrant.objects.filter(
            user=user, permission__in=mfa.PRIVILEGED,
        )).exists()
    )


def ordinary_manual_lock(member, user):
    change = latest_change(member)
    return bool(change and change.action == "account_locked"
                and change.details.get("user") == user.pk
                and change.details.get("epoch") == user.mfa_epoch)


def recovery_required(member, user):
    # Unknown/legacy locks and lifecycle locks must not bypass the existing
    # death-correction identity and Recovery boundary.
    return live_privileged(user) or (not user.is_active and not ordinary_manual_lock(member, user))


def check_target(request, member, user):
    if protected_target(request, user):
        raise ValidationError("Eigenes Konto und technische Verwaltungskonten sind hier geschützt.")
    if role_admin.local_enabled() and not user.email.endswith("@example.invalid"):
        raise ValidationError("Im lokalen Testbetrieb sind nur synthetische Konten zulässig.")
    if not user.is_active:
        status = membership_snapshot(member, timezone.localdate())["status"]
        if member.archived_at or status is None or status.status in {"ended", "excluded", "deceased", "dissolved"}:
            raise ValidationError("Entsperrung nicht möglich: beendete Mitgliedschaft, Archivierung oder ungeklärten Status zuerst klären.")
        if (not user.has_usable_password() or not member_invites.unique_address(member)
                or User.objects.normalize_email(member.contact_email) != user.email
                or not invitations.has_verified_email(user)):
            raise ValidationError("Vor der Entsperrung muss die verifizierte Kontobindung eindeutig sein.")


def require_recovery(request):
    authority = role_admin.current_authority(request, step_up=True)
    if not authority.recovery:
        raise PermissionDenied


def panel(request, member):
    if not member.user_id or not member_admin.allowed(request, member, member_admin.ACCOUNT_READ):
        return None
    if not can_manage(request, member):
        return {"blocked": "Für Sperren und Entsperren fehlen Mitglieder verwalten oder Mitgliederkonten sperren und entsperren."}
    user = member.user
    try:
        check_target(request, member, user)
    except ValidationError as error:
        return {"blocked": error.messages[0]}
    if recovery_required(member, user):
        try:
            require_recovery(request)
        except role_admin.RecentMFARequired:
            return {"blocked": "Für dieses Konto ist eine frische Recovery-MFA erforderlich.", "recent": True}
        except PermissionDenied:
            return {"blocked": "Für dieses Konto ist zusätzlich die Recovery-Administration erforderlich."}
    return {
        "action": "lock" if user.is_active else "unlock",
        "expected": revision(member, user),
        "label": "Konto sperren" if user.is_active else "Konto entsperren",
        "icon": "lock" if user.is_active else "unlock",
    }


@transaction.atomic
def change(request, key, *, action, expected, reason, confirmed):
    role_admin.lock_control()
    actor = member_admin.actor_for(request, lock=True)
    member = Member.objects.select_for_update().filter(pk=key).first()
    if actor is None or member is None or not can_manage(request, member) or not member.user_id:
        raise PermissionDenied
    user = User.objects.select_for_update().get(pk=member.user_id)
    if protected_target(request, user):
        raise PermissionDenied
    if expected != revision(member, user):
        raise ValidationError("Der Kontostatus wurde inzwischen geändert. Bitte neu laden.")
    if action not in {"lock", "unlock"} or (action == "lock") != user.is_active:
        raise ValidationError("Diese Kontoaktion ist nicht mehr verfügbar.")
    reason = (reason or "").strip()
    if not confirmed or not reason or len(reason) > 200:
        raise ValidationError("Bitte einen Grund angeben (maximal 200 Zeichen) und die Änderung bestätigen.")
    check_target(request, member, user)
    if recovery_required(member, user):
        require_recovery(request)
    user.is_active = action == "unlock"
    user.save(update_fields=["is_active"])
    # The auth hash incorporates this epoch. Even sessions not used during a
    # temporary lock remain invalid after unlocking. No grants are recreated.
    mfa.advance_epoch(user)
    member_invites.revoke_pending(member)
    audit_action = "account_locked" if action == "lock" else "account_unlocked"
    MemberChange.objects.create(member=member, actor=actor, action=audit_action, details={
        "user": user.pk, "epoch": user.mfa_epoch, "reason": reason,
        "previous_active": not user.is_active, "active": user.is_active,
    })
    role_admin.audit(actor, "member." + audit_action, target=user, details={
        "member": str(member.pk), "epoch": user.mfa_epoch,
    })
    return user.is_active
