"""Shared search, historical membership filters and ordering."""
from urllib.parse import urlencode

from django.db.models import Exists, OuterRef, Q

from .models import Membership, MembershipStatusPeriod, MembershipType
from .selectors import effective_periods

STATUS_CHOICES = (
    ("", "Alle Status"), *MembershipStatusPeriod._meta.get_field("status").choices,
    ("unknown", "Ungeklärt"), ("archived", "Archiviert"),
)


def normalized_query(value):
    return value.strip()[:150]


def type_choices():
    return (
        ("", "Alle Mitgliedschaftstypen"),
        *MembershipType.objects.order_by("name", "pk").values_list("key", "name"),
    )


def filter_params(data):
    return {
        "q": normalized_query(data.get("q", "")),
        "kind": data.get("kind", "")[:40],
        "status": data.get("status", "")[:16],
    }


def query_string(params):
    return urlencode({key: value for key, value in params.items() if value})


def _filter_status(members, status, day):
    if not status:
        return members
    archived = Q(archived_at__date__lte=day)
    if status == "archived":
        return members.filter(archived)
    periods = effective_periods(MembershipStatusPeriod.objects.filter(member_id=OuterRef("pk")), day)
    members = members.exclude(archived)
    if status == "unknown":
        return members.filter(~Exists(periods))
    return members.filter(Exists(periods.filter(status=status)))


def matching_members(members, query, *, kind="", status="", day=None):
    if query:
        members = members.filter(
            Q(given_names__icontains=query) | Q(family_name__icontains=query)
            | Q(member_number__icontains=query) | Q(contact_email__icontains=query)
            | Q(organization_name__icontains=query)
        )
    if kind:
        periods = effective_periods(Membership.objects.filter(
            member_id=OuterRef("pk"), membership_type__key=kind,
        ), day)
        members = members.filter(Exists(periods))
    members = _filter_status(members, status, day)
    return members.order_by("family_name", "given_names", "pk")
