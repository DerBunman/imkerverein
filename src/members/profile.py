"""Own-member profile projection and explicitly allowlisted contact changes."""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from accounts import mfa, policy, role_admin
from accounts.permissions import PermissionCode
from accounts.request_cache import read_cached

from . import audit_history, member_admin
from .models import Member, MemberChange
from .selectors import active_member, membership_snapshots

CONTACT_FIELDS = ("street", "postal_code", "locality", "phone", "mobile")


def _allows(request, user, member, code):
    return policy.allows_request(request, code, context=policy.AccessContext(
        user_id=user.pk, active_membership=True, resource="profile",
        object_id=str(member.pk), object_allowed=True, is_owner=member.user_id == user.pk,
    ))


def _member_access(request, user, *, lock=False):
    if user is None or not role_admin.operations_enabled() or not role_admin.eligible_account(user):
        return None, "unavailable"
    qs = Member.objects.select_for_update() if lock else Member.objects
    member = qs.filter(user_id=user.pk).first()
    if member is None:
        return None, "unbound"
    if not active_member(member, timezone.localdate()):
        return None, "inactive"
    if not _allows(request, user, member, PermissionCode.PROFILE_READ_OWN):
        return None, "missing_read"
    return member, ""


def authorized_member(request, user, *, lock=False):
    member, _ = _member_access(request, user, lock=lock)
    return member


def render_access(request):
    """Shared presentation projection; never an endpoint or write guard."""
    return read_cached(request, "profile-render-access", lambda: policy.local_owner_profile_permissions(
        request, (PermissionCode.PROFILE_READ_OWN, PermissionCode.PROFILE_EDIT_OWN),
    ))


def render_authorized_member(request):
    """Own-profile projection for shared navigation and dashboard rendering only."""
    if request.method not in {"GET", "HEAD"}:
        return authorized_member(request, request.user)
    member, granted = render_access(request)
    return member if PermissionCode.PROFILE_READ_OWN in granted else None


def render_editable_member(request):
    if request.method not in {"GET", "HEAD"}:
        member = authorized_member(request, request.user)
        return member if can_edit_member(request, request.user, member) else None
    member, granted = render_access(request)
    required = {PermissionCode.PROFILE_READ_OWN, PermissionCode.PROFILE_EDIT_OWN}
    return member if required <= granted else None


def can_edit_member(request, user, member):
    return member is not None and _allows(request, user, member, PermissionCode.PROFILE_EDIT_OWN)


def editable_member(request, user, *, lock=False):
    member = authorized_member(request, user, lock=lock)
    if not can_edit_member(request, user, member):
        raise PermissionDenied
    return member


def projection(request, user):
    member, reason = _member_access(request, user)
    if member is None:
        return {"profile_unavailable_reason": reason}
    return {
        "member": member,
        "snapshot": membership_snapshots([member], timezone.localdate())[member.pk],
        "can_edit": _allows(request, user, member, PermissionCode.PROFILE_EDIT_OWN),
    }


@transaction.atomic
def update_contact(request, data):
    role_admin.lock_control()
    user = mfa.current_account(request, lock=True)
    member = editable_member(request, user, lock=True)
    if member_admin.revision(member) != data["expected"]:
        raise ValidationError("Die Stammdaten wurden inzwischen geändert. Bitte neu laden.")
    # Only these five fields can be changed through the self-service endpoint.
    changed = [key for key in CONTACT_FIELDS if getattr(member, key) != data[key]]
    if changed:
        changes = audit_history.field_changes(member, data, changed)
        for key in changed:
            setattr(member, key, data[key])
        member.save(update_fields=changed)
        MemberChange.objects.create(
            member=member, actor=user, action="contact",
            details={"fields": sorted(changed), "changes": changes, "source": "self_service"},
        )
    return member
