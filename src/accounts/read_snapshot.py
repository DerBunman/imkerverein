"""Request-scoped, read-only auth snapshot for one explicit synchronous GET/HEAD operation.

Only opt-in callers (for example the central portal search) enter this context.
The snapshot is a ContextVar and is reset on exit; it is never stored on the
request, shared across requests/tasks or used for mutations, locks or step-up.
Existing direct policy calls outside this scope remain fully fresh.
"""
from contextlib import contextmanager
from contextvars import ContextVar

_SNAPSHOT: ContextVar[dict | None] = ContextVar("club_read_auth_snapshot", default=None)


@contextmanager
def read_snapshot(user):
    if _SNAPSHOT.get() is not None or user is None or not getattr(user, "pk", None):
        yield
        return
    snapshot = {"user": user, "user_id": user.pk, "cache": {}}
    token = _SNAPSHOT.set(snapshot)
    try:
        yield
    finally:
        _SNAPSHOT.reset(token)


def cached(user, key, loader):
    snapshot = _SNAPSHOT.get()
    if snapshot is None or getattr(user, "pk", None) != snapshot["user_id"]:
        return loader()
    cache = snapshot["cache"]
    if key not in cache:
        cache[key] = loader()
    return cache[key]


def current_user(request):
    snapshot = _SNAPSHOT.get()
    if snapshot is None:
        return None
    request_user = getattr(request, "user", None)
    if request_user is None or not getattr(request_user, "is_authenticated", False):
        return None
    if request_user.pk != snapshot["user_id"]:
        return None
    return snapshot["user"]
