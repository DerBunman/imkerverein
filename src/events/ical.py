"""Bounded public iCalendar serialization without attendee data."""
from datetime import UTC

from django.utils import timezone

MAX_EVENTS = 500


def escape(value):
    value = value.replace("\\", "\\\\").replace("\r\n", "\n").replace("\r", "\n").replace(
        "\n", "\\n",
    ).replace(",", "\\,").replace(";", "\\;")
    return "".join(char if ord(char) >= 32 and ord(char) != 127 else " " for char in value)


def fold(line):
    """Fold on UTF-8 character boundaries, at most 75 octets per content line."""
    pieces = []
    current = ""
    size = 0
    for character in line:
        width = len(character.encode("utf-8"))
        if size + width > 75:
            pieces.append(current)
            current = " "
            size = 1
        current += character
        size += width
    pieces.append(current)
    return "\r\n".join(pieces)


def utc(value):
    return value.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def render(events):
    stamp = utc(timezone.now())
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Imkerverein//Termine//DE", "CALSCALE:GREGORIAN"]
    for event in events:
        lines.extend([
            "BEGIN:VEVENT", f"UID:{event.pk}@imkerverein", f"DTSTAMP:{stamp}",
            f"DTSTART:{utc(event.starts_at)}", f"DTEND:{utc(event.ends_at)}",
            f"SUMMARY:{escape(event.title)}",
            f"STATUS:{'CANCELLED' if event.cancelled else 'CONFIRMED'}",
            "END:VEVENT",
        ])
    lines.append("END:VCALENDAR")
    return "\r\n".join(fold(line) for line in lines) + "\r\n"
