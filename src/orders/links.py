"""Typed campaign links for the shared rich-text target registry (#53)."""
import re

from django.urls import reverse
from django.utils import timezone

from . import access
from .eligibility import member_orders_eligible

EDITOR_TARGET_LIMIT = 30
EDITOR_SEARCH_LIMIT = 500
CAMPAIGN_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
CAMPAIGN_TARGET = re.compile(rf"campaign:{CAMPAIGN_ID.pattern}")


def _eligible_member(request):
    if request is None:
        return None
    member = access.current_member(request)
    if member is None or not member_orders_eligible(member, timezone.localdate()):
        return None
    return member


def _active_member_campaigns(now=None):
    from .models import Campaign

    now = now or timezone.now()
    return Campaign.objects.filter(
        visibility="members", status="open",
        order_opens_at__lte=now, order_closes_at__gt=now,
        prices_finalized_at__isnull=True,
    ).order_by("order_closes_at", "title", "pk")


def _active_campaign_keys(keys=None, now=None):
    if keys is not None:
        keys = [
            key for key in keys
            if isinstance(key, str) and CAMPAIGN_ID.fullmatch(key) is not None
        ]
        if not keys:
            return set()
    rows = _active_member_campaigns(now)
    if keys is not None:
        rows = rows.filter(pk__in=keys)
    return {str(pk) for pk in rows.values_list("pk", flat=True)}


class CampaignLinkResolver:
    """Request-local batched campaign eligibility and status projection."""

    def __init__(self, request, *, keys=None):
        self.request = request
        self.keys = keys
        self._member_checked = False
        self._member = None
        self._allowed = None

    def _load(self):
        if self._allowed is None:
            if not self._member_checked:
                self._member = _eligible_member(self.request)
                self._member_checked = True
            self._allowed = set() if self._member is None else _active_campaign_keys(self.keys)
        return self._allowed

    def url(self, key):
        if not isinstance(key, str) or CAMPAIGN_ID.fullmatch(key) is None:
            return None
        if key not in self._load():
            return None
        return reverse("orders:campaign_detail", kwargs={"campaign_id": key})


def campaign_url_resolver(request):
    return CampaignLinkResolver(request)


def member_campaign_url(key, request):
    """Resolve only currently open, member-visible campaigns for eligible readers."""
    return CampaignLinkResolver(request, keys=(key,)).url(key)


def _campaign_targets(campaigns, search=""):
    if not search:
        return [
            (f"campaign:{pk}", title)
            for pk, title in campaigns.values_list("pk", "title")[:EDITOR_TARGET_LIMIT]
        ]
    needle = search.casefold()
    matches = []
    for pk, title in campaigns.values_list("pk", "title")[:EDITOR_SEARCH_LIMIT]:
        if needle in title.casefold():
            matches.append((f"campaign:{pk}", title))
            if len(matches) == EDITOR_TARGET_LIMIT:
                break
    return matches


def _can_edit_content(request):
    if request is None:
        return False
    from accounts.permissions import PermissionCode
    from website import cms

    scopes = cms.permission_scopes_many(request, PermissionCode.CONTENT_EDIT, PermissionCode.CONTENT_PUBLISH)
    return any(value is None or bool(value) for value in scopes.values())


def member_targets(request, search=""):
    """Bounded choices for one eligible, active, bound member."""
    if _eligible_member(request) is None:
        return []
    return _campaign_targets(_active_member_campaigns(), search)


def editor_targets(request, search=""):
    """Editorial picker choices only for authorized content editors/publishers."""
    if not _can_edit_content(request):
        return []
    return _campaign_targets(_active_member_campaigns(), search)
