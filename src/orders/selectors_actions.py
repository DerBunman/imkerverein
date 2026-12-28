"""Order audit queries, pending counts and actionable campaign selectors (#53-#57)."""
from django.db.models import Q
from django.utils import timezone

from . import access
from .models import Campaign, Order, OrderAudit
from .selectors_admin import actionable_campaign_filter


def campaign_audit(campaign, *, visible_members=None):
    rows = OrderAudit.objects.filter(campaign=campaign)
    if visible_members is not None:
        rows = rows.filter(~Q(action__startswith="order_") | Q(order__member_id__in=visible_members))
    return rows.select_related("actor").order_by("-created_at", "-id")


def order_audit(order):
    return OrderAudit.objects.filter(order=order).select_related("actor").order_by("-created_at", "-id")


def pending_admin_count(request, scopes=None):
    """Actionable campaign obligations in the caller's orders.manage scope."""
    now = timezone.now()
    if scopes is None:
        # GET/HEAD projection; writes/direct checks resolve independently.
        if request.method in {"GET", "HEAD"}:
            scopes = access.scopes(request)
        else:
            user = access.actor(request)
            scopes = frozenset() if user is None else access.object_scopes_for(request, user)
    if scopes is not None and not scopes:
        return 0
    return Campaign.objects.filter(access.scope_filter(scopes)).filter(
        actionable_campaign_filter(now),
    ).count()


def pending_member_count(request, member=None):
    if member is None:
        member = access.current_member(request)
    if member is None:
        return 0
    return Order.objects.filter(
        member=member, status="reserved",
        campaign__status__in=("closed", "fulfilling"),
        campaign__prices_finalized_at__isnull=False,
    ).count()


def pending_member_count_for_user(request):
    """Display count for a GET projection that already verified the bound member."""
    return Order.objects.filter(
        member__user_id=request.user.pk, status="reserved",
        campaign__status__in=("closed", "fulfilling"),
        campaign__prices_finalized_at__isnull=False,
    ).count()


def action_campaigns(request, scopes=None):
    now = timezone.now()
    if scopes is None:
        scopes = access.scopes(request)
    if scopes is not None and not scopes:
        return Campaign.objects.none()
    return Campaign.objects.filter(access.scope_filter(scopes)).filter(
        actionable_campaign_filter(now),
    ).order_by("order_closes_at", "title", "pk")
