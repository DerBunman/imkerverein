"""Shared, code-owned portal dashboard section data structures."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class DashboardItem:
    title: str
    url: str = ""
    description: str = ""
    detail: str = ""
    published_at: date | None = None
    due_at: date | None = None
    status: str = ""
    priority: int = 100
    task_count: int = 0


@dataclass(frozen=True)
class DashboardMetric:
    label: str
    value: str | int
    hint: str = ""
    icon: str = "info"
    tone: str = ""


@dataclass(frozen=True)
class DashboardColumn:
    label: str
    numeric: bool = False


@dataclass(frozen=True)
class DashboardCell:
    value: str | int
    numeric: bool = False


@dataclass(frozen=True)
class DashboardRow:
    label: str
    cells: tuple[DashboardCell, ...]


@dataclass(frozen=True)
class DashboardLink:
    label: str
    url: str
    icon: str = "arrow-right"


@dataclass(frozen=True)
class DashboardSection:
    title: str
    items: tuple[DashboardItem, ...]
    empty_message: str
    archive_url: str = ""
    archive_label: str = ""
    priority: int = 100
    colony_history: dict | None = None
    membership_summary: dict | None = None
    # Informative board/statistics section fields (never task counters).
    metrics: tuple[DashboardMetric, ...] = ()
    columns: tuple[DashboardColumn, ...] = ()
    rows: tuple[DashboardRow, ...] = ()
    links: tuple[DashboardLink, ...] = ()
    as_of: date | None = None
    note: str = ""
    key: str = ""
    icon: str = ""
    status_label: str = ""
    status_tone: str = "neutral"
    status_icon: str = "info"


BOARD_MEMBER_UNSET = object()
_POLICY_CACHE: ContextVar[tuple[object, dict] | None] = ContextVar(
    "dashboard_policy_cache", default=None,
)


@contextmanager
def policy_projection_scope(request):
    """Share fresh policy projections only within one synchronous render."""
    current = _POLICY_CACHE.get()
    if current is not None and current[0] is request:
        yield current[1]
        return
    cache = {}
    token = _POLICY_CACHE.set((request, cache))
    try:
        yield cache
    finally:
        _POLICY_CACHE.reset(token)


def cached_projection(request, key, loader):
    """Fresh by default; share only inside the explicit HTTP render scope."""
    if getattr(request, "method", None) not in {"GET", "HEAD"}:
        return loader()
    current = _POLICY_CACHE.get()
    if current is None or current[0] is not request:
        return loader()
    cache = current[1]
    if key not in cache:
        cache[key] = loader()
    return cache[key]


def seed_projection(request, key, value):
    """Seed a server-verified projection into the active HTTP render scope."""
    if getattr(request, "method", None) not in {"GET", "HEAD"}:
        return
    current = _POLICY_CACHE.get()
    if current is not None and current[0] is request:
        current[1][key] = value


def board_member(request):
    """Fresh verified bound active member; cached only per HTTP render scope."""
    def load():
        from django.utils import timezone

        from accounts import mfa
        from members.models import Member
        from members.selectors import bound_account_state

        user = mfa.current_account(request)
        if user is None:
            return None
        today = timezone.localdate()
        allowed, active_bound = bound_account_state(user, today)
        if not allowed or not active_bound:
            return None
        return Member.objects.filter(user_id=user.pk).first()

    return cached_projection(request, "board-member", load)


def board_member_allowed(request, *, bound_member=BOARD_MEMBER_UNSET):
    """Fail closed unless the request has a fresh bound active-member context.

    Direct calls always verify account, session, membership and binding
    afresh. Any injected bound_member value is ignored; the HTTP render scope
    may reuse the same fresh result within one synchronous dashboard render.
    """
    del bound_member
    return board_member(request) is not None
