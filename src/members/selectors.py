"""Read-only domain snapshots, not authentication or authorization decisions."""
from django.db.models import (
    Count,
    Exists,
    OuterRef,
    Prefetch,
    Q,
    Subquery,
    prefetch_related_objects,
)
from django.db.models.functions import Coalesce
from django.utils import timezone

from .models import (
    HonoraryAward,
    Membership,
    MembershipPolicyVersion,
    MembershipStatusPeriod,
    MembershipType,
    MembershipTypeVersion,
)


def effective_periods(queryset, day):
    return queryset.filter(valid_from__lte=day).filter(
        Q(valid_until__isnull=True) | Q(valid_until__gt=day),
    )


def effective_period(queryset, day):
    return effective_periods(queryset, day).first()


def membership_snapshots(members, day):
    """Bounded list projection; never pass preloaded facts into write services."""
    prefetch_related_objects(
        members,
        Prefetch("memberships", queryset=effective_periods(
            Membership.objects.select_related("membership_type"), day
        ).order_by("pk"), to_attr="_effective_memberships"),
        Prefetch("status_periods", queryset=effective_periods(
            MembershipStatusPeriod.objects.all(), day
        ).order_by("pk"), to_attr="_effective_statuses"),
        Prefetch("honorary_awards", queryset=effective_periods(
            HonoraryAward.objects.all(), day
        ).order_by("pk"), to_attr="_effective_awards"),
    )
    return {member.pk: {
        "membership": next(iter(member._effective_memberships), None),
        "status": next(iter(member._effective_statuses), None),
        "honorary_award": next(iter(member._effective_awards), None),
    } for member in members}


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
    membership = effective_period(member.memberships.all(), day)
    status = effective_period(member.status_periods.all(), day)
    return bool(membership and status and status.status == "active")


def member_rights_suspended(member):
    """Separate B03 flag: suspended member rights, independent of membership status."""
    return bool(member is not None and getattr(member, "rights_suspended", False))


def bound_account_state(user, day):
    """Return ``(binding_allows, active_bound_member)`` in one bounded query.

    Unbound synthetic adapters remain allowed by the existing membership
    adapter and are reported separately as not bound to an active member.
    """
    from accounts import read_snapshot

    def load():
        from .models import Member, Membership, MembershipStatusPeriod

        effective = Q(valid_until__isnull=True) | Q(valid_until__gt=day)
        row = Member.objects.filter(user_id=user.pk).values("archived_at").annotate(
            has_membership=Exists(
                Membership.objects.filter(
                    member_id=OuterRef("pk"), valid_from__lte=day,
                ).filter(effective),
            ),
            has_active_status=Exists(
                MembershipStatusPeriod.objects.filter(
                    member_id=OuterRef("pk"), status="active", valid_from__lte=day,
                ).filter(effective),
            ),
        ).order_by().first()
        if row is None:
            return True, False
        active = row["archived_at"] is None and row["has_membership"] and row["has_active_status"]
        return active, active
    return read_snapshot.cached(user, ("bound_account_state", day), load)


def bound_account_allows(user, day):
    """Reject invalid real bindings; unbound synthetic adapters retain their own guards."""
    return bound_account_state(user, day)[0]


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


def club_membership_summary(day, *, members=None):
    """Current active memberships by recorded type; no account or personal data."""
    active_status = effective_periods(
        MembershipStatusPeriod.objects.filter(member_id=OuterRef("member_id"), status="active"), day,
    )
    filters = {"membership_type_id": OuterRef("pk"), "member__archived_at__isnull": True}
    if members is not None:
        filters["member_id__in"] = members.order_by().values("pk")
    counts = effective_periods(Membership.objects.filter(**filters), day).filter(
        Exists(active_status),
    ).order_by().values("membership_type_id").annotate(
        total=Count("pk"),
    ).values("total")
    types = MembershipType.objects.annotate(
        active_count=Coalesce(Subquery(counts), 0),
    ).order_by("name", "pk").values("name", "is_active", "active_count")
    rows = tuple(
        {"name": row["name"], "count": row["active_count"]}
        for row in types if row["is_active"] or row["active_count"]
    )
    return {"total": sum(row["count"] for row in rows), "types": rows, "as_of": day}
