"""Bounded member/colony board statistics for the portal dashboard."""
from django.urls import reverse
from django.utils import timezone

from accounts.permissions import PermissionCode
from website.dashboard import (
    BOARD_MEMBER_UNSET,
    DashboardCell,
    DashboardColumn,
    DashboardLink,
    DashboardMetric,
    DashboardRow,
    DashboardSection,
    board_member,
    cached_projection,
)

READ = PermissionCode.MEMBERS_READ
MANAGE = PermissionCode.MEMBERS_MANAGE


def scope_state(scopes):
    """Classify member visibility as global, scoped or unavailable."""
    if not scopes or READ not in scopes or MANAGE not in scopes:
        return "none", None
    values = (scopes.get(READ), scopes.get(MANAGE))
    if any(value is None for value in values):
        return "global", None
    keys = set()
    for value in values:
        if value:
            keys.update(value)
    if not keys:
        return "none", None
    return "scoped", frozenset(keys)


def _resolve_scopes(request, scopes=None):
    del scopes
    from . import member_admin

    return cached_projection(
        request, "member-board-scopes",
        lambda: member_admin.scopes_many(request, READ, MANAGE),
    )


def membership_links(request, *, scopes=None, bound_member=BOARD_MEMBER_UNSET):
    del scopes, bound_member
    if board_member(request) is None:
        return ()
    state, _ = scope_state(_resolve_scopes(request))
    if state == "none":
        return ()
    return (
        DashboardLink("Mitgliederliste öffnen", reverse("member_admin:index"), "member"),
    )


def colony_links(request, *, scopes=None, bound_member=BOARD_MEMBER_UNSET):
    del scopes, bound_member
    if board_member(request) is None:
        return ()
    state, _ = scope_state(_resolve_scopes(request))
    if state == "none":
        return ()
    return (
        DashboardLink("Jahresmeldungen öffnen", reverse("member_admin:colony_index"), "calendar"),
    )


def board_section(
        request, member, *, today=None, scopes=None, bound_member=BOARD_MEMBER_UNSET):
    """Scoped board statistics; global club cards remain the club-wide view."""
    del scopes, bound_member
    verified_member = board_member(request)
    if verified_member is None or member is None or verified_member.pk != member.pk:
        return None
    today = today or timezone.localdate()
    resolved_scopes = _resolve_scopes(request)
    state, _ = scope_state(resolved_scopes)
    if state != "scoped":
        return None
    from . import member_admin
    from .colony_history import club_history
    from .selectors import club_membership_summary

    members = member_admin.visible_from_scopes(resolved_scopes[READ], resolved_scopes[MANAGE])
    summary = club_membership_summary(today, members=members)
    history = club_history(today, members=members)
    current = history["current"]
    previous = history["previous"]
    change = history["change"]
    change_percent = history["change_percent"]

    def count_label(value):
        return "unbekannt" if value is None else value

    change_text = count_label(change)
    if change is not None and change > 0:
        change_text = f"+{change}"
    metric_hint = f"Stichtag {today.strftime('%d.%m.%Y')}"
    metrics = (
        DashboardMetric(
            "Aktive Mitglieder im Umfang", summary["total"],
            f"{metric_hint} · einschließlich Offline-Mitglieder", "member", "primary",
        ),
        DashboardMetric(
            "Gemeldete Völker", count_label(current["count"]),
            f"{metric_hint} · {current['status']}", "hive",
        ),
        DashboardMetric(
            "Eingegangene Meldungen", count_label(current["reporters"]),
            "Mitglieder mit Jahresmeldung im Berechtigungsumfang", "check-circle",
        ),
        DashboardMetric(
            "Veränderung zum Vorjahr", change_text,
            ("Vorjahr unbekannt" if change is None or previous is None else
             f"Vorjahr: {count_label(previous['count'])}"
             + (f" · {change_percent:+.1f} %" if change_percent is not None else "")
             + " · ggf. vorläufig"),
            "refresh",
        ),
    )
    rows = tuple(
        DashboardRow(row["name"], (DashboardCell(row["count"], True),))
        for row in summary["types"]
    )
    return DashboardSection(
        "Mitglieder und Völker im Berechtigungsumfang",
        (), "Keine Mitgliedschaftstypen im Berechtigungsumfang vorhanden.",
        priority=11, metrics=metrics,
        columns=(DashboardColumn("Aktive Mitgliedschaften", True),),
        rows=rows,
        links=membership_links(request) + colony_links(request),
        as_of=today,
        note=("Aktive Mitgliedschaften und gemeldete Völker im eingeschränkten "
              "Mitglieds-Scope. Fehlende Meldungen werden nicht als 0 gezählt."),
        key="board-members", icon="member",
        status_label="Eingeschränkter Berechtigungsumfang",
        status_tone="neutral", status_icon="info",
    )
