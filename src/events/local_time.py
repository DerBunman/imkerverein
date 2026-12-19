"""Resolve user-entered Berlin wall times without silently guessing DST."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

BERLIN = ZoneInfo("Europe/Berlin")


class InvalidLocalTime(ValueError):
    """The input is not a valid or sufficiently specified Berlin wall time."""


def resolve_berlin_time(local_time: datetime, *, occurrence: str | None = None) -> datetime:
    """Return UTC; ambiguous wall times require the explicit earlier/later occurrence."""
    if local_time.tzinfo is not None:
        raise InvalidLocalTime("Eine lokale Uhrzeit ohne Zeitzone ist erforderlich.")
    if occurrence not in (None, "earlier", "later"):
        raise InvalidLocalTime("Ungültige Auswahl für die Zeitumstellung.")

    candidates = set()
    for fold in (0, 1):
        candidate = local_time.replace(tzinfo=BERLIN, fold=fold).astimezone(UTC)
        if candidate.astimezone(BERLIN).replace(tzinfo=None) == local_time:
            candidates.add(candidate)

    if not candidates:
        raise InvalidLocalTime("Diese Ortszeit existiert wegen der Zeitumstellung nicht.")
    if len(candidates) == 2:
        if occurrence is None:
            raise InvalidLocalTime("Bitte die frühere oder spätere Ortszeit auswählen.")
        return min(candidates) if occurrence == "earlier" else max(candidates)
    if occurrence is not None:
        raise InvalidLocalTime("Die Auswahl gilt nur für eine doppelte Ortszeit.")
    return candidates.pop()
