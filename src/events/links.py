"""Typed public calendar links for the shared rich-text target registry."""
import re

from django.urls import reverse

from .models import Event

EDITOR_TARGET_LIMIT = 30
EDITOR_SEARCH_LIMIT = 500
EVENT_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
EVENT_TARGET = re.compile(rf"event:{EVENT_ID.pattern}")


def public_event_url(key):
    """Resolve only current public, published and uncancelled events."""
    if not isinstance(key, str) or EVENT_ID.fullmatch(key) is None:
        return None
    if not Event.objects.filter(
        pk=key, audience="public", published=True, cancelled=False,
    ).exists():
        return None
    return reverse("public_event_detail", kwargs={"event_id": key})


def public_event_urls(keys):
    """Bounded batch resolution for public typed event links."""
    key_list = list(dict.fromkeys(
        key for key in keys if isinstance(key, str) and EVENT_ID.fullmatch(key) is not None
    ))
    if not key_list:
        return {}
    allowed = {
        str(pk) for pk in Event.objects.filter(
            pk__in=key_list, audience="public", published=True, cancelled=False,
        ).values_list("pk", flat=True)
    }
    return {
        key: reverse("public_event_detail", kwargs={"event_id": key})
        if key in allowed else None
        for key in key_list
    }


def public_targets(search=""):
    """Bounded editor choices from public target metadata only."""
    events = Event.objects.filter(
        audience="public", published=True, cancelled=False,
    ).order_by("starts_at", "pk").values_list("pk", "title")
    if not search:
        return [(f"event:{key}", title) for key, title in events[:EDITOR_TARGET_LIMIT]]
    needle = search.casefold()
    matches = []
    for key, title in events[:EDITOR_SEARCH_LIMIT]:
        if needle in title.casefold():
            matches.append((f"event:{key}", title))
            if len(matches) == EDITOR_TARGET_LIMIT:
                break
    return matches
