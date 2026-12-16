"""Bounded annual read projections; callers authorize the member or aggregate audience."""
from django.db.models import Count, Exists, F, OuterRef, Q, Subquery, Sum

from .models import ColonyCount, ColonyReportingYear, Membership, MembershipStatusPeriod
from .selectors import effective_periods

HISTORY_YEARS = 10


def reported_counts():
    return ColonyCount.objects.filter(
        current_revision__isnull=False, current_revision__report_id=F("pk"),
    )


def annual_campaigns(today):
    return ColonyReportingYear.objects.filter(
        year__gte=today.year - HISTORY_YEARS + 1, year__lte=today.year,
    )


def annual_history(member, today):
    reports = reported_counts().filter(member=member)
    latest = reports.filter(current_revision__reference_date__lte=today).order_by(
        "-reporting_year_id",
    ).values(
        "reporting_year_id", "current_revision__count", "current_revision__reference_date",
        "current_revision__reported_at",
    ).first()
    annual = reports.filter(reporting_year_id=OuterRef("pk"))
    day = OuterRef("reference_date")
    membership = effective_periods(Membership.objects.filter(member=member), day)
    status = effective_periods(MembershipStatusPeriod.objects.filter(
        member=member, status__in=("active", "suspended"),
    ), day)
    campaigns = annual_campaigns(today).annotate(
        count=Subquery(annual.values("current_revision__count")[:1]),
        eligible=Exists(membership) & Exists(status),
    ).values("year", "reference_date", "count", "eligible")
    rows = annual_rows(campaigns, today, archived_at=member.archived_at)
    return {
        "latest": latest, "current": rows[-1], **year_comparison(rows),
        "rows": rows, "chart": chart_geometry(rows),
    }


def annual_rows(campaigns, today, *, archived_at=None):
    by_year = {row["year"]: row for row in campaigns}
    start = min(by_year, default=today.year)
    return [year_row(year, by_year.get(year), today, archived_at) for year in range(start, today.year + 1)]


def year_row(year, campaign, today, archived_at):
    row = {"year": year, "count": None, "reporters": None, "reference_date": None}
    if campaign is None:
        row["status"] = "Nicht eingerichtet"
        return row
    row["reference_date"] = campaign["reference_date"]
    if campaign["reference_date"] > today:
        row["status"] = "Stichtag noch nicht erreicht"
        return row
    row["count"] = campaign["count"]
    row["reporters"] = campaign.get("reporters")
    eligible = campaign.get("eligible", True) and (
        archived_at is None or archived_at.date() > campaign["reference_date"]
    )
    if row["count"] is not None:
        row["status"] = "Gemeldet"
    elif not eligible:
        row["status"] = "Nicht Mitglied zum Stichtag"
    else:
        row["status"] = "Keine Meldung"
    return row


def year_change(rows):
    if len(rows) < 2:
        return None
    current, previous = rows[-1]["count"], rows[-2]["count"]
    return current - previous if current is not None and previous is not None else None


def year_comparison(rows):
    previous = rows[-2] if len(rows) > 1 else None
    change = year_change(rows)
    previous_count = previous["count"] if previous else None
    percentage = round(100 * change / previous_count, 1) if change is not None and previous_count else None
    return {"previous": previous, "change": change, "change_percent": percentage}


def club_history(today, *, members=None):
    """Two bounded projections, using the same historical eligibility as the board overview."""
    campaigns = list(annual_campaigns(today).values("year", "reference_date"))
    day = OuterRef("reporting_year__reference_date")
    member_id = OuterRef("member_id")
    membership = effective_periods(Membership.objects.filter(member_id=member_id), day)
    status = effective_periods(MembershipStatusPeriod.objects.filter(
        member_id=member_id, status__in=("active", "suspended"),
    ), day)
    reports = reported_counts().filter(
        reporting_year_id__gte=today.year - HISTORY_YEARS + 1,
        reporting_year_id__lte=today.year,
        reporting_year__reference_date__lte=today,
    ).filter(
        Q(member__archived_at__isnull=True) | Q(member__archived_at__date__gt=F("reporting_year__reference_date")),
        Exists(membership), Exists(status),
    )
    if members is not None:
        reports = reports.filter(member_id__in=members.order_by().values("pk"))
    totals = {
        row["reporting_year_id"]: row for row in reports.order_by().values("reporting_year_id").annotate(
            count=Sum("current_revision__count"), reporters=Count("pk"),
        )
    }
    for campaign in campaigns:
        total = totals.get(campaign["year"], {})
        campaign.update(count=total.get("count"), reporters=total.get("reporters", 0))
    rows = annual_rows(campaigns, today)
    return {
        "current": rows[-1], **year_comparison(rows), "rows": rows,
        "chart": chart_geometry(rows), "report_chart": chart_geometry(rows, field="reporters"),
    }


def chart_geometry(rows, *, field="count"):
    """Connect reported points; dashed segments indicate missing intervening years."""
    counts = [row[field] for row in rows if row[field] is not None]
    if not counts:
        return None
    maximum = max(max(counts), 1)
    points = []
    for index, row in enumerate(rows):
        x = round(86 + 512 * index / (len(rows) - 1)) if len(rows) > 1 else 342
        value = row[field]
        y = 132 - round(98 * value / maximum) if value is not None else None
        points.append({"year": row["year"], "value": value, "x": x, "y": y,
                       "label_y": y - 10 if y is not None else None})
    reported = [point for point in points if point["y"] is not None]
    segments = [
        {"x1": left["x"], "y1": left["y"], "x2": right["x"], "y2": right["y"],
         "gap": right["year"] - left["year"] > 1}
        for left, right in zip(reported, reported[1:], strict=False)
    ]
    return {"points": points, "segments": segments, "maximum": maximum}


def dashboard_history(member, user, today):
    # The dashboard endpoint already validates session, MFA and active membership.
    # An unbound administrative account is not a member of the aggregate audience.
    if member is None or member.user_id != user.pk:
        return None
    return club_history(today)
