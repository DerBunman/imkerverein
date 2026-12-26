"""Manual B03 suspension and restoration of member rights, independent of membership status."""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from accounts import role_admin

from . import import_service, member_admin
from .models import Member, MemberChange

AUDIT_ACTIONS = ("rights_suspended", "rights_restored")
MAX_REASON = 300


def can_manage(request, member):
    return member is not None and member.archived_at is None and member_admin.allowed(
        request, member, member_admin.MANAGE,
    )


def revision(member):
    latest = member.changes.filter(action__in=AUDIT_ACTIONS).order_by("-pk").values_list(
        "pk", flat=True,
    ).first()
    return import_service.fingerprint({
        "member": member.pk, "archived": member.archived_at,
        "suspended": member.rights_suspended, "change": latest,
    })


def panel(request, member):
    """Presentation state for the member detail; write endpoints recheck independently."""
    if not member_admin.allowed(request, member, member_admin.MANAGE):
        return None
    if member.archived_at:
        return {"blocked": "Archivierte Mitglieder können hier nicht geändert werden."}
    suspended = bool(member.rights_suspended)
    return {
        "action": "restore" if suspended else "suspend",
        "expected": revision(member),
        "label": "Ruhen aufheben" if suspended else "Rechte ruhen lassen",
        "icon": "unlock" if suspended else "lock",
    }


@transaction.atomic
def change(request, key, *, action, expected, reason, confirmed):
    role_admin.lock_control()
    actor = member_admin.actor_for(request, lock=True)
    member = Member.objects.select_for_update().filter(pk=key).first()
    if actor is None or member is None or not member_admin.allowed(
        request, member, member_admin.MANAGE,
    ):
        raise PermissionDenied
    if member.archived_at:
        raise ValidationError("Archivierte Mitglieder können hier nicht geändert werden.")
    if expected != revision(member):
        raise ValidationError("Der Stand wurde inzwischen geändert. Bitte neu laden.")
    if action not in {"suspend", "restore"} or (action == "suspend") == member.rights_suspended:
        raise ValidationError("Diese Aktion ist nicht mehr verfügbar.")
    reason = (reason or "").strip()
    if not confirmed or not reason or len(reason) > MAX_REASON:
        raise ValidationError(
            f"Bitte einen Grund angeben (maximal {MAX_REASON} Zeichen) und die Änderung bestätigen."
        )
    before = member.rights_suspended
    member.rights_suspended = action == "suspend"
    member.save(update_fields=["rights_suspended"])
    MemberChange.objects.create(
        member=member, actor=actor,
        action="rights_suspended" if member.rights_suspended else "rights_restored",
        details={"before": before, "after": member.rights_suspended, "reason": reason},
    )
    return member.rights_suspended
