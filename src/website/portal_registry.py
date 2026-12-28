"""Code-owned portal adapter registries, contracts and route helpers.

Registration is code-owned, never user data. The public facade
``website.portal`` re-exports these registries and helpers so existing callers
and test seams keep the same objects.
"""
from collections.abc import Callable
from dataclasses import dataclass

from django.http import HttpRequest
from django.urls import ResolverMatch

GROUPS = (
    ("member", "Mitgliederbereich"),
    ("website", "Webseitenverwaltung"),
    ("club", "Vereinsverwaltung"),
    ("administration", "Administration"),
    ("account", "Mein Konto"),
)


@dataclass(frozen=True)
class NavigationAdapter:
    key: str
    group: str
    route: str
    label: str
    allowed: Callable[[HttpRequest], bool]
    matches: Callable[[ResolverMatch], bool]
    kwargs: tuple[tuple[str, str], ...] = ()
    icon: str = "file"


@dataclass(frozen=True)
class TaskSource:
    navigation_key: str
    title: str
    route: str
    count: Callable[[HttpRequest], int]
    description: str = ""
    query: str = ""
    query_for: Callable[[HttpRequest], str] | None = None


NAVIGATION = {}
DASHBOARD = {}
TASKS = {}


def register_task(key, source):
    """Register a code-owned, independently authorized actionable count."""
    if key in TASKS or source.navigation_key not in NAVIGATION:
        raise ValueError(f"Invalid or duplicate portal task adapter: {key}")
    TASKS[key] = source


def register_navigation(adapter):
    """Call from implemented modules at startup; supply trusted policy and route matcher."""
    if adapter.key in NAVIGATION or adapter.group not in dict(GROUPS):
        raise ValueError(f"Invalid or duplicate portal navigation adapter: {adapter.key}")
    NAVIGATION[adapter.key] = adapter


def register_dashboard(key, provider):
    """Provider returns an authorized personal section, or None when not available."""
    if key in DASHBOARD:
        raise ValueError(f"Duplicate dashboard adapter: {key}")
    DASHBOARD[key] = provider


def route_matches(namespace, *names, prefix=None):
    return lambda match: match.namespace == namespace and (
        match.url_name in names or (prefix is not None and (match.url_name or "").startswith(prefix))
    )
