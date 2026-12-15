"""Read-only domain snapshots, not authentication or authorization decisions."""
from django.db.models import Q
from django.utils import timezone

from .models import MembershipPolicyVersion, MembershipTypeVersion


def effective_period(queryset, day):
    return queryset.filter(valid_from__lte=day).filter(
        Q(valid_until__isnull=True) | Q(valid_until__gt=day),
    ).first()


def membership_snapshot(member, day):
    """Missing intervals and unresolved policies stay unknown; never infer rights."""
    membership = effective_period(member.memberships.all(), day)
    status = effective_period(member.status_periods.all(), day)
    award = effective_period(member.honorary_awards.all(), day)
    return {
        "membership": membership,
        "status": status,
        "honorary_award": award,
    }


def approved_type_version(membership_type, day):
    return effective_period(
        MembershipTypeVersion.objects.filter(membership_type=membership_type, approved_at__isnull=False),
        day,
    )


def honorary_policy(day):
    policy = effective_period(MembershipPolicyVersion.objects.filter(approved_at__isnull=False), day)
    return policy.mode if policy else "unconfirmed"

def active_member(member, day):
    """Both independently recorded effective periods are required."""
    if member is None or member.archived_at:
        return False
    snapshot = membership_snapshot(member, day)
    return bool(snapshot["membership"] and snapshot["status"] and snapshot["status"].status == "active")


def bound_account_allows(user, day):
    """Reject invalid real bindings; unbound synthetic adapters retain their own guards."""
    from .models import Member

    member = Member.objects.filter(user_id=user.pk).first()
    return member is None or active_member(member, day)


def account_login_allowed(user):
    """Deny ended member logins even before scheduled cleanup or on legacy rows.

    Technical administration is independently protected; a pre-existing
    authority conflict requires explicit transfer, never an implicit lock.
    """
    from accounts.models import RoleAdministration

    from .models import Member

    member = Member.objects.filter(user_id=user.pk).first()
    if member is None:
        return True
    status = effective_period(member.status_periods.all(), timezone.localdate())
    if not member.archived_at and (status is None or status.status not in {"ended", "excluded", "deceased", "dissolved"}):
        return True
    return (user.is_staff or user.is_superuser
            or RoleAdministration.objects.filter(user=user, revoked_at__isnull=True).exists())
