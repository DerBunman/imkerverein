"""Explicit, deny-by-default equipment authorization (#78/#87).

Scope semantics for the operational codes:

- ``equipment.inventory.manage``: global, or scoped on an EquipmentType UUID or
  an EquipmentAsset UUID. Type creation is global-only; asset creation is global
  or type-scoped; type/asset editing follows the matching asset/type scope.
- ``equipment.reservation.manage``: global, or scoped on a type/asset UUID. For
  decisions and offline capture the member object scope (``members.read`` or
  ``members.manage``) is additionally required before any borrower identity is
  exposed.
- ``equipment.loan.issue`` / ``equipment.loan.return``: global, or scoped on a
  type/asset UUID like the #78 codes. Loan extension requests/decisions use the
  issue scope; returning an active loan requires the return scope. Both writes
  additionally require the borrower's member object scope before any identity
  is exposed or changed.

Ordinary members use the member service with no privileged code; they must be
active, bound and loan-eligible (see ``eligibility``).
"""
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from accounts import mfa, policy, role_admin
from accounts.models import DirectPermissionGrant, RoleAssignment, User
from accounts.permissions import PermissionCode
from members import member_admin
from members.models import Member
from members.selectors import active_member

INVENTORY_MANAGE = PermissionCode.EQUIPMENT_INVENTORY_MANAGE
RESERVATION_MANAGE = PermissionCode.EQUIPMENT_RESERVATION_MANAGE
LOAN_ISSUE = PermissionCode.EQUIPMENT_LOAN_ISSUE
LOAN_RETURN = PermissionCode.EQUIPMENT_LOAN_RETURN
EQUIPMENT_CODES = (INVENTORY_MANAGE, RESERVATION_MANAGE, LOAN_ISSUE, LOAN_RETURN)


def actor(request, *, lock=False):
    if not role_admin.operations_enabled():
        return None
    user = mfa.current_account(request, lock=lock)
    if user is None or not role_admin.eligible_account(user):
        return None
    if mfa.requires_mfa(user) and not mfa.verified_for(request, user):
        return None
    return user


def _context(actor_user, key=""):
    return policy.AccessContext(
        user_id=actor_user.pk, active_membership=True, resource="equipment",
        object_id=str(key), object_allowed=True,
    )


def scopes(request, code):
    """Fresh single-code object scopes; ``None`` means a global grant.

    Every call re-reads account, membership, MFA and grant state. Never cache
    this result across authorization or data-projection checks, even inside
    one GET/HEAD request: revocation and MFA/membership changes must apply to
    the next check on that same request.
    """
    if request.method in {"GET", "HEAD"}:
        return scopes_many(request, code)[code]
    user = actor(request)
    if user is None:
        return frozenset()
    return object_scopes_for(request, user, code)


def object_scopes_for(request, user, code):
    """Object scopes for an already-resolved actor; ``None`` means global."""
    return policy.object_scopes_request(request, code, context=_context(user))


def scopes_many(request, *codes):
    """Fresh, batched GET/HEAD projection; writes resolve each code fresh."""
    if request.method not in {"GET", "HEAD"}:
        return {code: scopes(request, code) for code in codes}
    return policy.local_object_scopes_batch_request(
        request, codes, resource="equipment", require_mfa=True,
    )


def _covers(scopes, *keys):
    if scopes is None:
        return True
    return any(str(key) in scopes for key in keys if key is not None)


def can_manage_type(request, type_):
    return _covers(scopes(request, INVENTORY_MANAGE), type_.pk)


def can_manage_asset(request, asset):
    return _covers(scopes(request, INVENTORY_MANAGE), asset.pk, asset.equipment_type_id)


def can_manage_reservations(request, asset):
    """Reservation stewardship scope for one asset (global, asset or type scope)."""
    return _covers(scopes(request, RESERVATION_MANAGE), asset.pk, asset.equipment_type_id)


def can_manage_reservations_for(request, user, asset):
    """Reservation stewardship scope for an already-resolved actor."""
    return _covers(object_scopes_for(request, user, RESERVATION_MANAGE), asset.pk,
                   asset.equipment_type_id)


def can_manage_asset_for(request, user, asset):
    """Inventory scope for an already-resolved actor (global, asset or type scope)."""
    return _covers(object_scopes_for(request, user, INVENTORY_MANAGE), asset.pk,
                   asset.equipment_type_id)


def can_manage_type_for(request, user, type_):
    return _covers(object_scopes_for(request, user, INVENTORY_MANAGE), type_.pk)


def global_inventory_for(request, user):
    return object_scopes_for(request, user, INVENTORY_MANAGE) is None


def can_manage_inventory(request):
    allowed = scopes(request, INVENTORY_MANAGE)
    return allowed is None or bool(allowed)


def can_manage_reservation_list(request):
    allowed = scopes(request, RESERVATION_MANAGE)
    return allowed is None or bool(allowed)


def can_issue_for(request, user, asset):
    """Loan issue scope for an already-resolved actor (global, asset or type)."""
    return _covers(object_scopes_for(request, user, LOAN_ISSUE), asset.pk,
                   asset.equipment_type_id)


def can_return_for(request, user, asset):
    """Loan return scope for an already-resolved actor (global, asset or type)."""
    return _covers(object_scopes_for(request, user, LOAN_RETURN), asset.pk,
                   asset.equipment_type_id)


def can_manage_loan_notice_for(request, user, asset):
    """Manual loan notice tasks may be documented by either operational loan scope."""
    return _covers(object_scopes_for(request, user, LOAN_ISSUE), asset.pk,
                   asset.equipment_type_id) or _covers(
        object_scopes_for(request, user, LOAN_RETURN), asset.pk, asset.equipment_type_id,
    )


def can_manage_loan_transfer_for(request, user, asset):
    """Telephone reports and steward decisions use either operational loan scope."""
    return can_manage_loan_notice_for(request, user, asset)


def can_issue(request):
    allowed = scopes(request, LOAN_ISSUE)
    return allowed is None or bool(allowed)


def can_return(request):
    allowed = scopes(request, LOAN_RETURN)
    return allowed is None or bool(allowed)


def can_manage_loan_list(request):
    return has_any_grant(request, LOAN_ISSUE, LOAN_RETURN) and any(
        value is None or bool(value) for value in loan_scopes(request).values()
    )


def loan_scopes(request):
    """Fresh issue/return scopes, batched for GET/HEAD reads only."""
    return scopes_many(request, LOAN_ISSUE, LOAN_RETURN)


def covers_asset(scope, asset):
    """Whether a resolved scope set covers an asset (None => global)."""
    return _covers(scope, asset.pk, asset.equipment_type_id)


def can_view_loan_for(request, user, asset):
    """Either loan scope for reading one asset's loans within member scope."""
    return _covers(object_scopes_for(request, user, LOAN_ISSUE), asset.pk,
                   asset.equipment_type_id) or _covers(
        object_scopes_for(request, user, LOAN_RETURN), asset.pk, asset.equipment_type_id,
    )


def can_view_member(request, member):
    user = actor(request)
    if user is None or member is None:
        return False
    return (member_admin.allowed(request, member, member_admin.READ)
            or member_admin.allowed(request, member, member_admin.MANAGE))


def current_member(request):
    """The bound, active member behind the current account, or ``None``."""
    user = actor(request)
    if user is None:
        return None
    member = Member.objects.filter(user_id=user.pk).first()
    return member if active_member(member, timezone.localdate()) else None


def render_scopes(request):
    """Fresh batched presentation projection for menu/detail rendering.

    Callers may reuse the returned dict within one projection operation, but no
    request-wide authorization cache is kept.
    """
    return scopes_many(request, *EQUIPMENT_CODES)


def can_manage_any(request):
    """Fresh portal/navigation check for any equipment management code."""
    if not has_any_grant(request, *EQUIPMENT_CODES):
        return False
    return any(value is None or bool(value) for value in render_scopes(request).values())


def has_any_grant(request, *codes):
    """Cheap single-query existence check for any active equipment grant.

    A definitive "no grants" result is equivalent to an empty object scope for
    every code, regardless of membership or MFA, so callers may skip the full
    membership/MFA/scope projection. Automatic member-role assignments are
    included so a present automatic grant still falls through to the
    authoritative projection instead of being missed here.
    """
    if not request.user.is_authenticated or request.user.pk is None:
        return False
    now = timezone.now()
    active = Q(valid_from__lte=now, revoked_at__isnull=True) & (
        Q(valid_until__isnull=True) | Q(valid_until__gt=now)
    )
    scope = Q(scope_resource="", scope_id="") | Q(scope_resource="equipment")
    role_grant = RoleAssignment.objects.filter(
        active & scope, user_id=OuterRef("pk"), role__is_active=True,
        role__permissions__permission__in=codes,
    )
    direct_grant = DirectPermissionGrant.objects.filter(
        active & scope, user_id=OuterRef("pk"), permission__in=codes,
    )
    return User.objects.filter(pk=request.user.pk).filter(
        Q(Exists(role_grant)) | Q(Exists(direct_grant)),
    ).exists()
