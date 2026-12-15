"""Read-only domain snapshots, not authentication or authorization decisions."""
from django.db.models import Q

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
