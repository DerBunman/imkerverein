"""B07 re-entry display: earlier membership periods remain stored, shown for 10 years."""
from datetime import timedelta

from django.utils import timezone

DISPLAY_YEARS = 10
CORRECTION_KINDS = ("death_correct", "resign_correct", "event_correct")
SEPARATION_KINDS = ("resign", "exclude", "death", "dissolve", "rejoin", "archive")
TERMINAL_STATUSES = ("ended", "deceased", "excluded", "dissolved")


def add_years(day, years):
    """Calendar-year addition; 29 February maps to 28 February in a non-leap target year."""
    try:
        return day.replace(year=day.year + years)
    except ValueError:
        return day.replace(year=day.year + years, day=28)


def rejoin_dates(member):
    """Sorted effective dates of all uncorrected re-entry events."""
    return sorted(set(
        member.lifecycle_events.filter(kind="rejoin")
        .exclude(related_events__kind__in=CORRECTION_KINDS)
        .values_list("effective_date", flat=True)
    ))


def latest_rejoin(member):
    """Latest effective re-entry event that was not itself corrected."""
    return (
        member.lifecycle_events.filter(kind="rejoin")
        .exclude(related_events__kind__in=CORRECTION_KINDS)
        .order_by("-effective_date", "-pk")
        .first()
    )


def following_rejoin(day, rejoins):
    """First re-entry on or after a reference day (the transition that ends that period)."""
    if day is None:
        return None
    for rejoin in rejoins:
        if rejoin >= day:
            return rejoin
    return None


def date_visible(member, day, today, rejoins=None):
    """Whether content tied to a date is inside its 10-year window.

    Each earlier membership period is visible only until 10 years after the
    re-entry that immediately follows it. A later re-entry never reactivates an
    older period whose own window has already expired. Content after the latest
    re-entry (current membership) has no following re-entry and stays visible.
    """
    if day is None:
        return True
    if rejoins is None:
        rejoins = rejoin_dates(member)
    following = following_rejoin(day, rejoins)
    if following is None:
        return True
    return today < add_years(following, DISPLAY_YEARS)


def date_hidden(member, day, today, rejoins=None):
    """Inverse of ``date_visible`` for regular, non-archive views."""
    return not date_visible(member, day, today, rejoins=rejoins)


def expired_cutoff(member, today=None, rejoins=None):
    """Latest expired re-entry date; all history dated on/before it is hidden.

    Expired windows always form a prefix of the ordered re-entry dates because
    the 10-year window length is identical for every transition. A later
    re-entry beyond the cutoff stays visible and never reactivates older dates.
    """
    today = today or timezone.localdate()
    if rejoins is None:
        rejoins = rejoin_dates(member)
    expired = [rejoin for rejoin in rejoins if today >= add_years(rejoin, DISPLAY_YEARS)]
    return max(expired) if expired else None


def _separation_dates(member, rejoin_date):
    """Dates where a real membership exit/re-entry or terminal status separates intervals."""
    dates = set(
        member.lifecycle_events.filter(
            kind__in=SEPARATION_KINDS, effective_date__lte=rejoin_date,
        ).exclude(related_events__kind__in=CORRECTION_KINDS)
        .values_list("effective_date", flat=True)
    )
    for start, end in member.status_periods.filter(
        status__in=TERMINAL_STATUSES,
    ).values_list("valid_from", "valid_until"):
        if start and start <= rejoin_date:
            dates.add(start)
        if end and end <= rejoin_date:
            dates.add(end)
    return dates


def _merged_periods(member, rejoin_date):
    rows = (
        member.memberships.filter(
            superseded=False, valid_until__isnull=False, valid_until__lte=rejoin_date,
        )
        .select_related("membership_type")
        .order_by("valid_from", "pk")
    )
    separation = _separation_dates(member, rejoin_date)
    merged = []
    for row in rows:
        if merged:
            current = merged[-1]
            if current["until"] == row.valid_from and row.valid_from not in separation:
                current["until"] = row.valid_until
                if row.membership_type.name not in current["names"]:
                    current["names"].append(row.membership_type.name)
                continue
        merged.append({
            "from": row.valid_from,
            "until": row.valid_until,
            "names": [row.membership_type.name],
        })
    return merged


def _period_output(period):
    return {
        "from": period["from"],
        "last_day": period["until"] - timedelta(days=1),
        "type_name": " → ".join(period["names"]),
    }


def earlier_periods(member, rejoin_date):
    """Documented earlier membership intervals, merging contiguous type changes.

    Actual exits and re-entries remain separate periods, even when they fall on the
    same calendar day. Stored rows are never modified or deleted.
    """
    return [_period_output(period) for period in _merged_periods(member, rejoin_date)]


def reentry_history(member, day=None):
    """Return the visible earlier membership periods or ``None`` without a re-entry.

    Each earlier period is shown only until 10 years after its own following
    re-entry; the window is half-open (hidden on the 10th anniversary). Later
    re-entries do not reactivate older expired periods. Stored membership rows are
    never deleted or modified.
    """
    if member is None:
        return None
    event = latest_rejoin(member)
    if event is None:
        return None
    day = day or timezone.localdate()
    rejoin_date = event.effective_date
    rejoins = rejoin_dates(member)
    visible_until = add_years(rejoin_date, DISPLAY_YEARS)
    visible = day < visible_until
    merged = _merged_periods(member, rejoin_date)
    visible_periods = [
        _period_output(period) for period in merged
        if date_visible(member, period["until"], day, rejoins=rejoins)
    ]
    return {
        "event": event,
        "rejoin_date": rejoin_date,
        "visible_until": visible_until,
        "visible": visible,
        "periods": visible_periods if visible else (),
        "has_hidden_periods": bool(len(visible_periods) < len(merged) or not visible),
    }


def hidden_cutoff(history):
    """Rejoin date whose earlier periods must be hidden in regular views, else ``None``."""
    if history and not history["visible"]:
        return history["rejoin_date"]
    return None
