"""Scope-filtered equipment board metrics without borrower or contact data."""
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


def _scope_available(scope):
    return scope is None or bool(scope)


def _equipment_metrics(counts):
    metric_specs = {
        "available": (
            "Verfügbar", "Nicht ausgeliehen oder reserviert im Berechtigungsumfang",
            "check-circle", "primary",
        ),
        "reserved": (
            "Reserviert", "Bestätigte Reservierung mit Ende in der Zukunft", "calendar", "",
        ),
        "loaned": ("Verliehen", "Aktive Ausleihe ohne Überfälligkeit", "wrench", ""),
        "overdue": (
            "Überfällig", "Aktive Ausleihe mit überschrittener Fälligkeit",
            "alert-circle", "",
        ),
        "maintenance": (
            "Wartung/defekt", "Status Wartung mit Grund und Zustand", "alert-circle", "",
        ),
        "retired": (
            "Ausgemustert", "Endgültig ausgemusterte Geräte", "circle-dash", "",
        ),
    }
    metrics = [
        DashboardMetric(label, counts[key], hint, icon, tone)
        for key, (label, hint, icon, tone) in metric_specs.items()
    ]
    unclear_count = counts[selectors.OVERVIEW_UNKNOWN_STATUS]
    if unclear_count:
        metrics.append(DashboardMetric(
            "Belegung nicht sichtbar", unclear_count,
            "Ohne vollständige Ausleih-/Reservierungssicht nicht als frei wertbar",
            "info",
        ))
    return tuple(metrics)


def _equipment_links(counts, permissions):
    unclear_count = counts[selectors.OVERVIEW_UNKNOWN_STATUS]
    links = [DashboardLink(
        "Geräteübersicht öffnen", reverse("equipment_admin:index"), "wrench",
    )]
    if unclear_count:
        links.append(DashboardLink(
            "Nicht sichtbare Belegung anzeigen",
            reverse("equipment_admin:index") + "?status=unclear", "filter",
        ))
    if permissions["can_inventory"]:
        links.append(DashboardLink(
            "Gerätebestand öffnen", reverse("equipment_admin:asset_list"), "file",
        ))
    if permissions["can_reservations"]:
        links.append(DashboardLink(
            "Reservierungen öffnen", reverse("equipment_admin:reservation_list"), "calendar",
        ))
    if permissions["can_loans"]:
        links.append(DashboardLink(
            "Ausleihen öffnen", reverse("equipment_admin:loan_list"), "wrench",
        ))
    return tuple(links)


def board_section(request, *, scopes=None, now=None, bound_member=BOARD_MEMBER_UNSET):
    del scopes, bound_member
    if not board_member_allowed(request):
        return None
    if not cached_projection(
        request, "equipment-board-has-grant",
        lambda: access.has_any_grant(request, *access.EQUIPMENT_CODES),
    ):
        return None
    scopes = cached_projection(
        request, "equipment-board-scopes", lambda: access.render_scopes(request),
    )
    if not any(_scope_available(scope) for scope in scopes.values()):
        return None
    now = now or timezone.now()
    counts, permissions = selectors.overview_status_counts(scopes, now=now)
    limited = any(scope is not None for scope in scopes.values())
    unclear_count = counts[selectors.OVERVIEW_UNKNOWN_STATUS]
    incomplete_occupancy = not (
        permissions["can_loans"] and permissions["can_reservations"]
    )
    status_label = ""
    status_tone = "neutral"
    status_icon = "info"
    if incomplete_occupancy or unclear_count:
        status_label = "Belegung teilweise nicht sichtbar – Scope unvollständig"
        status_tone = "warning"
        status_icon = "alert-circle"
    elif limited:
        status_label = "Eingeschränkter Berechtigungsumfang"
    empty_message = (
        "Keine Geräte im Berechtigungsumfang vorhanden."
        if not any(counts.values()) else ""
    )
    return DashboardSection(
        "Geräte im Überblick",
        (), empty_message,
        priority=23, metrics=_equipment_metrics(counts),
        links=_equipment_links(counts, permissions),
        as_of=timezone.localdate(now),
        note=("Gerätestatus und anonymisierte Belegung im eigenen Berechtigungs-Scope. "
              "Keine Ausleiher-, Kontakt- oder Einzelgerätedaten; unvollständige "
              "Belegungssichten werden nicht als frei gezählt."),
        key="board-equipment", icon="wrench",
        status_label=status_label, status_tone=status_tone, status_icon=status_icon,
    )
