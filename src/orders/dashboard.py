"""Scoped collective-order board counts without foreign order/member data."""
from django.db.models import Count, Q
from django.urls import reverse
from django.utils import timezone

from website.dashboard import (
    BOARD_MEMBER_UNSET,
    DashboardLink,
    DashboardMetric,
    DashboardSection,
    board_member_allowed,
    cached_projection,
)

from . import access, selectors
from .models import Campaign

_UNSET = object()


def board_scopes(request):
    """Fresh orders.manage scopes; shared only inside one HTTP render."""
    return cached_projection(request, "orders-board-scopes", lambda: access.scopes(request))


def board_section(request, *, scopes=_UNSET, bound_member=BOARD_MEMBER_UNSET):
    del scopes, bound_member
    if not board_member_allowed(request):
        return None
    if not cached_projection(
        request, "orders-board-has-grant", lambda: access.has_any_grant(request),
    ):
        return None
    scopes = board_scopes(request)
    if scopes is not None and not scopes:
        return None
    now = timezone.now()
    campaigns = Campaign.objects.filter(access.scope_filter(scopes))
    counts = campaigns.aggregate(
        total=Count("pk"),
        open=Count("pk", filter=Q(status="open")),
        draft=Count("pk", filter=Q(status="draft")),
        orderable=Count("pk", filter=selectors.orderable_campaign_filter(now)),
        pending=Count("pk", filter=selectors.actionable_campaign_filter(now)),
    )
    limited = scopes is not None
    metrics = (
        DashboardMetric(
            "Kampagnen im Scope", counts["total"], "Sichtbarer Berechtigungsumfang",
            "tag", "primary",
        ),
        DashboardMetric(
            "Entwürfe", counts["draft"], "Noch nicht veröffentlicht", "edit",
        ),
        DashboardMetric(
            "Bestellbar", counts["orderable"],
            "Offenes Bestellfenster, Preise nicht finalisiert", "check-circle",
        ),
        DashboardMetric(
            "Kampagnen mit Handlungsbedarf", counts["pending"],
            "Bestellschluss oder Preisfeststellung ausstehend", "clock",
        ),
    )
    links = (
        DashboardLink("Bestellverwaltung öffnen", reverse("orders_admin:index"), "tag"),
        DashboardLink(
            "Kampagnen mit Handlungsbedarf",
            reverse("orders_admin:campaign_list") + "?action=1", "filter",
        ),
        DashboardLink("Mengenauswertung öffnen", reverse("orders_admin:aggregation"), "table"),
    )
    return DashboardSection(
        "Bestellungen im Überblick",
        (),
        "Keine Bestellkampagnen im Berechtigungsumfang vorhanden." if counts["total"] == 0 else "",
        priority=24, metrics=metrics, links=links,
        as_of=timezone.localdate(now),
        note=("Aggregierte Kampagnenzahlen im eigenen Orders-Scope. Keine fremden Bestell-, "
              "Mitglieder- oder Zahlungsdaten; Aufgaben bleiben im Bereich „Offene Aufgaben“."),
        key="board-orders", icon="tag",
        status_label=("Eingeschränkter Berechtigungsumfang" if limited else ""),
        status_tone="neutral", status_icon="info",
    )
