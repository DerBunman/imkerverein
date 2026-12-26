"""B08 portal member directory: active bound members only, allowlisted contact fields."""
from django.core.exceptions import PermissionDenied
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from accounts import mfa, role_admin

from .models import Member, Membership, MembershipStatusPeriod
from .selectors import active_member

PAGE_SIZE = 25
DISPLAY_FIELDS = (
    "pk", "person_kind", "organization_name", "given_names", "family_name",
    "street", "postal_code", "locality", "phone", "mobile", "contact_email",
)


def actor(request):
    if not role_admin.operations_enabled():
        return None
    user = mfa.current_account(request)
    if user is None or not role_admin.eligible_account(user):
        return None
    if mfa.requires_mfa(user) and not mfa.verified_for(request, user):
        return None
    return user


def current_member(request):
    user = actor(request)
    if user is None:
        return None
    member = Member.objects.filter(user_id=user.pk).first()
    return member if active_member(member, timezone.localdate()) else None


def require_member(request):
    member = current_member(request)
    if member is None:
        raise PermissionDenied
    return member


def can_view(request):
    return current_member(request) is not None


def directory_members(day=None):
    """Effective active, non-archived memberships; contact fields only in one query."""
    day = day or timezone.localdate()
    effective = Q(valid_until__isnull=True) | Q(valid_until__gt=day)
    membership = Membership.objects.filter(
        member_id=OuterRef("pk"), valid_from__lte=day,
    ).filter(effective)
    status = MembershipStatusPeriod.objects.filter(
        member_id=OuterRef("pk"), status="active", valid_from__lte=day,
    ).filter(effective)
    return (
        Member.objects.filter(
            Q(archived_at__isnull=True), Exists(membership), Exists(status),
        )
        .only(*DISPLAY_FIELDS)
        .order_by("family_name", "given_names", "pk")
    )
