"""Read-only, request-local memoization. Never cache a mutation or a lock."""


def read_cached(request, key, load):
    if request is None or getattr(request, "method", None) not in {"GET", "HEAD"}:
        return load()
    cache = getattr(request, "_club_read_cache", None)
    if cache is None:
        cache = request._club_read_cache = {}
    if key not in cache:
        cache[key] = load()
    return cache[key]
