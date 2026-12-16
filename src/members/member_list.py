"""Shared search and ordering for the member list and authorized exports."""
from django.db.models import Q


def normalized_query(value):
    return value.strip()[:150]


def matching_members(members, query):
    if query:
        members = members.filter(
            Q(given_names__icontains=query) | Q(family_name__icontains=query)
            | Q(member_number__icontains=query) | Q(contact_email__icontains=query)
            | Q(organization_name__icontains=query)
        )
    return members.order_by("family_name", "given_names", "pk")
