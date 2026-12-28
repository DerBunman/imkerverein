"""Portal dashboard section composition and authorized providers."""
from dataclasses import replace

from django.urls import reverse
from django.utils import timezone

from equipment import dashboard as equipment_dashboard
from events import dashboard as event_dashboard
from fees import change_requests as fee_changes
from fees import dashboard as fee_dashboard
from members import colonies, colony_history, profile, profile_requests
from members import dashboard as members_dashboard
from members.selectors import club_membership_summary
from orders import dashboard as order_dashboard
from payments import dashboard as payment_dashboard

from . import cms, news
from .dashboard import DashboardItem, DashboardSection, board_member, seed_projection
from .portal_navigation import render_navigation_permissions
from .portal_registry import DASHBOARD
from .portal_state import (
    _active_state,
    _current_bound_member,
    member_render_scopes,
    read_projection,
    render_membership_allows,
)


def board_finance_section(request):
    if _current_bound_member(request) is None:
        return None
    return payment_dashboard.board_section(request)


def board_fee_section(request):
    if _current_bound_member(request) is None:
        return None
    return fee_dashboard.board_section(request)


def board_equipment_section(request):
    if _current_bound_member(request) is None:
        return None
    return equipment_dashboard.board_section(request)


def board_order_section(request):
    if _current_bound_member(request) is None:
        return None
    return order_dashboard.board_section(request)


def board_event_section(request):
    if _current_bound_member(request) is None:
        return None
    return event_dashboard.board_section(request)


def _member_dashboard_sections(request, bound_member, today):
    summary = club_membership_summary(today)
    membership_section = DashboardSection(
        "Mitglieder des Vereins", (), "", priority=9, membership_summary=summary,
    )
    history = colony_history.dashboard_history(bound_member, request.user, today)
    colony_section = (
        DashboardSection("Völkerbestand des Vereins", (), "", priority=10,
                         colony_history=history)
        if history is not None else None
    )
    scopes = member_render_scopes(request)
    if members_dashboard.scope_state(scopes)[0] == "global":
        membership_section = replace(
            membership_section,
            links=members_dashboard.membership_links(request),
        )
        if colony_section is not None:
            colony_section = replace(
                colony_section,
                links=members_dashboard.colony_links(request),
            )
    sections = [membership_section]
    if colony_section is not None:
        sections.append(colony_section)
    scoped_section = members_dashboard.board_section(
        request, bound_member, today=today,
    )
    if scoped_section is not None:
        sections.append(scoped_section)
    return sections


def _dashboard_sections(request, *, member=None):
    if not request.user.is_authenticated or not render_membership_allows(request):
        return []
    today = timezone.localdate()
    bound_member = board_member(request) if member is not None else None
    state = _active_state(request)
    if state is not None:
        state.bound_member = bound_member
    # The same response renders navigation below. Prime its grouped content
    # scopes before news providers would separately resolve the principal.
    if request.method in {"GET", "HEAD"}:
        projected = render_navigation_permissions(request)
        seed_projection(request, "board-navigation-flags", projected)
    sections = [section for provider in DASHBOARD.values() if (section := provider(request)) is not None]
    # The dashboard already resolved its own member; skip the extra profile
    # projection entirely for unbound accounts. The provider reauthorizes reads.
    if member is not None:
        if (section := profile_feedback_section(request)) is not None:
            sections.append(section)
        if (section := annual_feedback_section(request)) is not None:
            sections.append(section)
    if bound_member is not None:
        sections.extend(_member_dashboard_sections(request, bound_member, today))
    # Stable ties preserve the provider's domain-specific ordering (e.g. news recency).
    return [
        replace(section, items=tuple(sorted(section.items, key=lambda item: item.priority)))
        for section in sorted(sections, key=lambda section: section.priority)
    ]


def dashboard_sections(request, *, member=None):
    state = _active_state(request)
    if state is not None:
        return _dashboard_sections(request, member=member)
    with read_projection(request):
        return _dashboard_sections(request, member=member)


def colony_information_section(request):
    year = colonies.own_task_summary(request)["unconfirmed_year"]
    if year is None:
        return None
    target = reverse("accounts:colonies") + f"?jahr={year}"
    return DashboardSection("Völkermeldungen", (
        DashboardItem(
            title=f"Völkermeldung {year} möglich", url=target,
            description="Die Meldepflicht ist noch nicht bestätigt. Du kannst deine Völkerzahl bereits melden.",
            status="Meldepflicht ungeklärt",
        ),
    ), "", priority=5)


def profile_feedback_section(request):
    member = profile.render_authorized_member(request)
    if member is None:
        return None
    target = reverse("accounts:profile") + "#profile-requests"
    items = tuple(
        DashboardItem(
            title=item.get_field_display(), url=target,
            published_at=timezone.localtime(item.decided_at).date(),
            status=item.get_outcome_display(),
        )
        for item in profile_requests.recent_decisions(member, request.user)
    )
    if not items:
        return None
    return DashboardSection("Rückmeldungen zu deinen Änderungswünschen", items, "",
                            target, "Meine Änderungswünsche", priority=10)


def annual_feedback_section(request):
    member = profile.render_authorized_member(request)
    if member is None:
        return None
    target = reverse("accounts:colonies")
    items = tuple(
        DashboardItem(
            title=f"Jahresmeldung {item.assessment.campaign_id}",
            url=target + f"?jahr={item.assessment.campaign_id}#annual-change-history",
            status=fee_changes.status_label(item),
            published_at=timezone.localtime(item.feedback_at).date(),
            description=("Die korrigierte Jahresabrechnung steht unter Meine Beiträge bereit."
                         if item.billed_at else "Die Entscheidung ist in deinen Jahresmeldungen dokumentiert."),
        )
        for item in fee_changes.feedback(member)
    )
    if not items:
        return None
    return DashboardSection("Rückmeldungen zu deinen Jahresmeldungen", items, "",
                            target, "Meine Jahresmeldungen", priority=6)


def news_section(request, *, internal):
    if internal and not news.has_reader_access(request):
        return None
    detail_route = "website:news_internal_detail" if internal else "website:news_detail"
    list_route = "website:news_internal" if internal else "website:news_list"
    entries = news.visible(request, internal=internal, limit=5, summary=True)
    items = tuple(
        DashboardItem(
            title=entry["page"]["title"],
            url=reverse(detail_route, kwargs={"key": entry["key"]}),
            description=entry["page"]["description"],
            detail=cms.AUDIENCES[entry["page"]["audience"]] if internal else "",
            published_at=entry["published_at"],
        )
        for entry in entries
    )
    if internal:
        return DashboardSection("Interne Nachrichten", items, "Keine freigegebenen internen Nachrichten vorhanden.",
                                reverse(list_route), "Alle internen Nachrichten")
    return DashboardSection("Öffentliche Nachrichten", items, "Keine veröffentlichten Nachrichten vorhanden.",
                            reverse(list_route), "Alle öffentlichen Nachrichten")
