"""Shared helpers for authorized collective-order admin views (#53-#57)."""
from django.core.exceptions import PermissionDenied, ValidationError

from . import access

PAGE_SIZE = 25
DETAIL_PAGE_SIZE = 20


def _require_global(request):
    if access.scopes(request) is not None:
        raise PermissionDenied


def _confirmed_form(form, message):
    if not form.is_valid() or not form.cleaned_data.get("confirm"):
        raise ValidationError(message)
    return form.cleaned_data
