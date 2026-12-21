"""Aggregated contribution board statistics; no individual fee data."""
from django.db.models import Count, Q
from django.urls import reverse
from django.utils import timezone

from members import dashboard as members_dashboard
from members import member_admin
from website.dashboard import (
    BOARD_MEMBER_UNSET,
    DashboardLink,
    DashboardMetric,
    DashboardSection,
    board_member_allowed,
    cached_projection,
)


def board_permissions(request):
    """Fresh global fee projections; shared only within one HTTP render."""
    flags = cached_projection(request, "board-navigation-flags", lambda: None)
    if flags is not None:
        return bool(flags.get("fees")), bool(flags.get("annual-adjust"))
    from . import access, batch

    def load():
        granted = access.global_permissions(
            request, codes=(access.MANAGE, access.APPROVE, batch.ADJUST),
        )
        return bool({access.MANAGE, access.APPROVE} & granted), batch.ADJUST in granted

    return cached_projection(request, "fees-board-permissions", load)


def board_section(request, *, flags=None, member_scopes=None, bound_member=BOARD_MEMBER_UNSET):
    del flags, member_scopes, bound_member
    if not board_member_allowed(request):
        return None
    from payments import dashboard as payment_dashboard

    from . import change_requests, reminders
    from .models import FeeSchedule

    fees_read, adjust = board_permissions(request)
    payments_manage = payment_dashboard.board_permissions(request)[1]
    if not (fees_read or adjust):
        return None

    today = timezone.localdate()
    metrics = []
    links = []
    tariffs_total = None
    if fees_read:
        counts = FeeSchedule.objects.aggregate(
            total=Count("pk"),
            approved=Count("pk", filter=Q(approved_at__isnull=False)),
            drafts=Count("pk", filter=Q(approved_at__isnull=True)),
        )
        tariffs_total = counts["total"]
        metrics.extend((
            DashboardMetric(
                "Jahrestarife gesamt", counts["total"], "Alle gespeicherten Tarifversionen",
                "file", "primary",
            ),
            DashboardMetric(
                "Freigegebene Tarife", counts["approved"], "Aktuell freigegebene Versionen",
                "check-circle",
            ),
            DashboardMetric(
                "Tarifentwürfe", counts["drafts"], "Noch nicht freigegeben",
                "edit",
            ),
        ))
        links.append(DashboardLink("Beitragsverwaltung öffnen", reverse("fees:index"), "tag"))

    if payments_manage:
        metrics.append(DashboardMetric(
            "Offene Zahlungserinnerungen", reminders.render_count(request),
            "Fällige offene Forderungen; informative Kennzahl, Aufgaben bleiben getrennt",
            "mail",
        ))
        links.append(DashboardLink(
            "Zahlungserinnerungen öffnen", reverse("payments:fee_reminders"), "mail",
        ))

    scopes = None
    if adjust:
        scopes = cached_projection(
            request, "member-board-scopes",
            lambda: member_admin.scopes_many(request, member_admin.READ, member_admin.MANAGE),
        )
    member_state, _ = (
        members_dashboard.scope_state(scopes) if scopes is not None else ("none", None)
    )
    member_scope = member_state != "none"
    if adjust and member_scope:
        members = member_admin.visible_from_scopes(
            scopes[member_admin.READ], scopes[member_admin.MANAGE],
        )
        metrics.append(DashboardMetric(
            "Offene Änderungsanträge", change_requests.pending(members).count(),
            "Im Mitglieds-Berechtigungsumfang; informative Kennzahl, Aufgabe bleibt getrennt",
            "clock",
        ))
        links.append(DashboardLink(
            "Änderungsanträge öffnen",
            reverse("member_admin:colony_batch") + "?aenderungsantraege=1", "link",
        ))
    if not metrics:
        return None
    status = ""
    if adjust and member_state == "scoped":
        status = "Eingeschränkter Mitglieds-Scope für Änderungsanträge"
    has_other_metrics = payments_manage or (adjust and member_scope)
    empty_message = (
        "Keine Jahrestarife vorhanden."
        if fees_read and tariffs_total == 0 and not has_other_metrics else ""
    )
    return DashboardSection(
        "Beiträge im Überblick",
        (), empty_message,
        priority=22, metrics=tuple(metrics),
        links=tuple(links), as_of=today,
        note=("Tarife, Erinnerungen und offene Änderungsanträge werden nur im jeweiligen "
              "globalen Berechtigungsumfang aggregiert. Offene Aufgaben bleiben im Bereich "
              "„Offene Aufgaben“ und werden hier nicht als Aufgaben gezählt."),
        key="board-fees", icon="tag",
        status_label=status, status_tone="neutral", status_icon="info",
    )
