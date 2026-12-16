"""Annual colony reporting. Missing reports are never converted to zero."""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Count, Exists, OuterRef, Q, Subquery, Sum
from django.utils import timezone

from accounts import mfa, role_admin
from accounts.request_cache import read_cached

from . import member_admin, profile
from .models import (
    ColonyCount,
    ColonyCountRevision,
    ColonyReportingYear,
    Member,
    MemberChange,
    Membership,
    MembershipStatusPeriod,
    MembershipTypeVersion,
)
from .selectors import effective_periods

MAX_COUNT = 2147483647


def reporting_years():
    return ColonyReportingYear.objects.order_by("-year")


def open_years(day):
    return reporting_years().filter(opens_on__lte=day, closes_on__gte=day)


def _members_at(members, day, *, include_suspended=False):
    types = effective_periods(Membership.objects.filter(member_id=OuterRef("pk")), day)
    statuses = effective_periods(MembershipStatusPeriod.objects.filter(
        member_id=OuterRef("pk"), status__in=("active", "suspended") if include_suspended else ("active",),
    ), day)
    return members.filter(
        Q(archived_at__isnull=True) | Q(archived_at__date__gt=day),
        Exists(types), Exists(statuses),
    )


def required_at(members, day):
    versions = MembershipTypeVersion.objects.filter(
        Q(valid_until__isnull=True) | Q(valid_until__gt=day),
        Q(membership_type__memberships__valid_until__isnull=True)
        | Q(membership_type__memberships__valid_until__gt=day),
        membership_type__memberships__member_id=OuterRef("pk"),
        membership_type__memberships__valid_from__lte=day,
        approved_at__isnull=False, valid_from__lte=day, colony_reporting_required=True,
    )
    return members.annotate(report_required=Exists(versions))


def report_for(member, year):
    return ColonyCount.objects.filter(member=member, reporting_year=year).select_related("current_revision").first()


def overview(members, year):
    reports = ColonyCount.objects.filter(reporting_year=year, member_id=OuterRef("pk"),
                                         current_revision__isnull=False)
    members = _members_at(members, year.reference_date, include_suspended=True)
    return required_at(members, year.reference_date).annotate(
        reported_count=Subquery(reports.values("current_revision__count")[:1]),
    ).order_by("family_name", "given_names", "pk")


def totals(rows):
    return rows.aggregate(
        member_count=Count("pk"), reported=Count("pk", filter=Q(reported_count__isnull=False)),
        missing_required=Count("pk", filter=Q(report_required=True, reported_count__isnull=True)),
        total=Sum("reported_count"),
    )


def own_editable(request):
    def load():
        try:
            return profile.editable_member(request, request.user)
        except PermissionDenied:
            return None
    return read_cached(request, "colony-own-editable", load)


def missing_own_years(member, years):
    # Correlate each campaign's reference date to the effective approved policy.
    date = OuterRef("reference_date")
    versions = MembershipTypeVersion.objects.filter(
        Q(valid_until__isnull=True) | Q(valid_until__gt=date),
        Q(membership_type__memberships__valid_until__isnull=True)
        | Q(membership_type__memberships__valid_until__gt=date),
        membership_type__memberships__member=member,
        membership_type__memberships__valid_from__lte=date,
        approved_at__isnull=False, valid_from__lte=date, colony_reporting_required=True,
    )
    statuses = effective_periods(MembershipStatusPeriod.objects.filter(member=member, status="active"), date)
    reported = ColonyCount.objects.filter(member=member, reporting_year_id=OuterRef("pk"),
                                          current_revision__isnull=False)
    return years.filter(Exists(versions), Exists(statuses), ~Exists(reported))


def pending_own_count(request):
    # No extra owner-policy work for installations without an open campaign.
    years = open_years(timezone.localdate())
    if not years.exists():
        return 0
    member = own_editable(request)
    return missing_own_years(member, years).count() if member is not None else 0


def may_report(member, year, *, administrator=False):
    today = timezone.localdate()
    if today < year.reference_date:
        return False
    if not administrator and not year.opens_on <= today <= year.closes_on:
        return False
    return _members_at(Member.objects.filter(pk=member.pk), year.reference_date,
                       include_suspended=administrator).exists()


@transaction.atomic
def create_year(request, *, year, reference_date, opens_on, closes_on):
    role_admin.lock_control()
    actor = member_admin.actor_for(request, lock=True)
    if actor is None or member_admin.scopes(request, member_admin.MANAGE) is not None:
        raise PermissionDenied
    if not 1900 <= year <= 9999 or reference_date.year != year or not reference_date <= opens_on <= closes_on:
        raise ValidationError("Stichtag muss im Meldejahr liegen; Meldebeginn und Frist dürfen nicht davor liegen.")
    if ColonyReportingYear.objects.filter(pk=year).exists():
        raise ValidationError("Dieses Meldejahr ist bereits eingerichtet.")
    return ColonyReportingYear.objects.create(
        year=year, reference_date=reference_date, opens_on=opens_on, closes_on=closes_on, recorded_by=actor,
    )


@transaction.atomic
def record(request, *, year, expected, count, reason, member_id=None):
    """Own writes and administrative corrections share the exact same revision path."""
    role_admin.lock_control()
    administrator = member_id is not None
    if administrator:
        actor = member_admin.actor_for(request, lock=True)
        member = Member.objects.select_for_update().filter(pk=member_id).first()
        if actor is None or member is None or not member_admin.allowed(request, member, member_admin.MANAGE):
            raise PermissionDenied
    else:
        actor = mfa.current_account(request, lock=True)
        member = profile.editable_member(request, actor, lock=True)
    campaign = ColonyReportingYear.objects.select_for_update().filter(pk=year).first()
    if campaign is None or not may_report(member, campaign, administrator=administrator):
        raise ValidationError("Für dieses Mitglied oder diesen Zeitraum ist keine Meldung zulässig.")
    reason = reason.strip()
    if not isinstance(count, int) or not 0 <= count <= MAX_COUNT or len(reason) > 300:
        raise ValidationError("Bitte eine gültige nichtnegative Völkerzahl und einen Grund mit maximal 300 Zeichen angeben.")
    report = report_for(member, campaign)
    previous = report.current_revision if report else None
    if (previous.pk if previous else 0) != expected:
        raise ValidationError("Die Meldung wurde inzwischen geändert. Bitte neu laden.")
    if previous and previous.count == count:
        return previous
    if (administrator or previous) and not reason:
        raise ValidationError("Bitte einen Grund für die Erfassung oder Korrektur angeben.")
    if report is None:
        report = ColonyCount.objects.create(member=member, reporting_year=campaign)
    revision = ColonyCountRevision.objects.create(
        report=report, number=previous.number + 1 if previous else 1, count=count,
        reference_date=campaign.reference_date, author=actor, reason=reason,
    )
    report.current_revision = revision
    report.save(update_fields=["current_revision"])
    MemberChange.objects.create(
        member=member, actor=actor, action="colony_report",
        details={"year": year, "reference_date": campaign.reference_date.isoformat(), "revision": revision.number,
                 "before": previous.count if previous else None, "after": count, "reason": reason,
                 "source": "administration" if administrator else "self_service"},
    )
    return revision
