"""Aggregated upcoming-event board metrics in the visible audience scope."""
from django.db.models import Count, Min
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

from . import access, manual_delivery, selectors


def board_section(request, *, now=None, bound_member=BOARD_MEMBER_UNSET):
    del bound_member
    if not board_member_allowed(request):
        return None
    if not cached_projection(
        request, "events-board-has-grant",
        lambda: manual_delivery.has_any_events_grant(request),
    ):
        return None
    actor = cached_projection(request, "events-board-actor", lambda: access.actor(request))
    if actor is None:
        return None
    scopes = selectors.visible_event_scopes(request)
    if not any(value is None or bool(value) for value in scopes.values()):
        return None
    now = now or timezone.now()
    upcoming = selectors.upcoming_published_events(request, now=now)
    data = upcoming.aggregate(total=Count("pk"), next_starts_at=Min("starts_at"))
    total = data["total"] or 0
    next_at = data["next_starts_at"]
    next_label = (
        timezone.localtime(next_at).strftime("%d.%m.%Y %H:%M") if next_at else "—"
    )
    today = timezone.localdate(now)
    metrics = (
        DashboardMetric(
            "Kommende veröffentlichte Termine", total,
            f"Stichtag {today.strftime('%d.%m.%Y')} · sichtbarer Zielgruppen-Scope",
            "calendar", "primary",
        ),
        DashboardMetric(
            "Frühester Termin", next_label,
            "Nur Datum und Uhrzeit; keine Teilnehmer- oder Einzelterminangaben",
            "clock",
        ),
    )
    return DashboardSection(
        "Termine im Überblick",
        (),
        ("Keine kommenden veröffentlichten Termine im sichtbaren Zielgruppen-Scope."
         if total == 0 else ""),
        priority=25, metrics=metrics,
        links=(DashboardLink("Termine öffnen", reverse("events:calendar"), "calendar"),),
        as_of=today,
        note=("Nur veröffentlichte, nicht abgesagte kommende Termine im sichtbaren "
              "Zielgruppen-Scope (öffentlich, Mitglieder, Vorstand). Keine Titel, "
              "Teilnehmer- oder Einzeltermindaten im Dashboard."),
        key="board-events", icon="calendar",
    )
