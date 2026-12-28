"""Shared helpers and constants for equipment views."""
from uuid import UUID

from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator

from . import access, selectors

PAGE_SIZE = selectors.PAGE_SIZE
SEARCH_MIN_LENGTH = 2
MEMBER_SEARCH_LIMIT = 20


def _member_or_deny(request):
    if not access.actor(request):
        raise PermissionDenied
    member = access.current_member(request)
    if member is None:
        raise PermissionDenied
    return member


def _validation_text(error):
    return " ".join(error.messages)


def _as_uuid(value):
    try:
        return UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


def _extensions_page(request, reservation):
    return Paginator(reservation.extensions.order_by("-created_at", "pk"), PAGE_SIZE).get_page(
        request.GET.get("extensions"),
    )
