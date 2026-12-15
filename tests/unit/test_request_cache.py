from types import SimpleNamespace

import pytest

from accounts.request_cache import read_cached


@pytest.mark.parametrize("method", ["GET", "HEAD"])
def test_read_cache_is_request_and_key_local(method):
    calls = []

    def load():
        calls.append(True)
        return len(calls)

    request = SimpleNamespace(method=method)
    assert read_cached(request, ("account", 1), load) == 1
    assert read_cached(request, ("account", 1), load) == 1
    assert read_cached(request, ("account", 2), load) == 2
    assert read_cached(SimpleNamespace(method=method), ("account", 1), load) == 3


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_write_never_reuses_read_snapshot(method):
    request = SimpleNamespace(method="GET")
    assert read_cached(request, "key", lambda: "read") == "read"
    request.method = method
    assert read_cached(request, "key", lambda: "fresh") == "fresh"
    assert read_cached(request, "key", lambda: "new") == "new"
