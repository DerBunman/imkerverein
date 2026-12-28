"""Per-request read projection state and membership resolution for the portal.

State is shared only inside one synchronous GET/HEAD render scope via a
context variable and is never stored on the request or across requests.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from django.http import HttpRequest
from django.utils import timezone

from members import member_admin
from members.selectors import bound_account_allows

from .dashboard import board_member, cached_projection, policy_projection_scope

_BOARD_MEMBER_UNSET = object()


@dataclass
class _PortalReadState:
    request: HttpRequest
    membership_allows: bool | None = None
    navigation: dict | None = None
    member_scopes: dict | None = None
    tasks: tuple | None = None
    equipment_pending: dict | None = None
    orders_pending: dict | None = None
    equipment_scopes: dict | None = None
    bound_member: object = _BOARD_MEMBER_UNSET


_READ_STATE: ContextVar[_PortalReadState | None] = ContextVar(
    "portal_read_state", default=None,
)


def _active_state(request):
    state = _READ_STATE.get()
    return state if state is not None and state.request is request else None


@contextmanager
def read_projection(request):
    """Share one fresh GET/HEAD projection only for this synchronous operation.

    The state lives in a context variable and is reset on exit; it is never
    stored on the request, passed across requests or used for authorization of
    writes/object access. Within this single synchronous render scope, render
    helpers intentionally share one read-only snapshot; callers must not
    mutate authorization facts inside the scope and expect cached render values
    to refresh. Public checks outside the scope are fresh. Current callers are
    synchronous; async tasks must not inherit/reuse the mutable state across
    task boundaries.
    """
    current = _active_state(request)
    if current is not None:
        yield current
        return
    with policy_projection_scope(request):
        token = _READ_STATE.set(_PortalReadState(request=request))
        try:
            yield _READ_STATE.get()
        finally:
            _READ_STATE.reset(token)


def member_render_scopes(request):
    state = _active_state(request)
    if state is not None:
        if state.member_scopes is None:
            state.member_scopes = cached_projection(
                request, "member-board-scopes",
                lambda: member_admin.scopes_many(
                    request, member_admin.READ, member_admin.MANAGE,
                ),
            )
        return state.member_scopes
    return member_admin.scopes_many(request, member_admin.READ, member_admin.MANAGE)


def render_membership_allows(request):
    state = _active_state(request)
    if state is not None:
        if state.membership_allows is None:
            state.membership_allows = bound_account_allows(
                request.user, timezone.localdate(),
            )
        return state.membership_allows
    return bound_account_allows(request.user, timezone.localdate())


def _current_bound_member(request):
    """Fresh verified bound active member; cached only per HTTP render scope."""
    state = _active_state(request)
    if state is not None and state.bound_member is not _BOARD_MEMBER_UNSET:
        return state.bound_member
    value = board_member(request) if request.user.is_authenticated else None
    if state is not None:
        state.bound_member = value
    return value
