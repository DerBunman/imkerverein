"""Annual colony reporting. Missing reports are never converted to zero."""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Count, Exists, Min, OuterRef, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce

from accounts import mfa, role_admin
from accounts.request_cache import read_cached

from . import entry_rules, member_admin, profile, reporting_clock
from .models import (
    ColonyCount,
    ColonyCountRevision,
    ColonyReportingYear,
    ColonyYearChange,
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
    # Deadline is a due date, not a write lock.
    return reporting_years().filter(opens_on__lte=day)


def _members_at(members, day, *, include_suspended=False):
    types = effective_periods(Membership.objects.filter(member_id=OuterRef("pk")), day)
    statuses = effective_periods(MembershipStatusPeriod.objects.filter(
        member_id=OuterRef("pk"), status__in=("active", "suspended") if include_suspended else ("active",),
    ), day)
    return members.filter(
        Q(archived_at__isnull=True) | Q(archived_at__date__gt=day),
        Exists(types), Exists(statuses),
    )


def _reporting_rule(member_id, day):
    versions = MembershipTypeVersion.objects.filter(
        Q(valid_until__isnull=True) | Q(valid_until__gt=day),
        Q(membership_type__memberships__valid_until__isnull=True)
        | Q(membership_type__memberships__valid_until__gt=day),
        membership_type__memberships__member_id=member_id,
        membership_type__memberships__valid_from__lte=day,
        approved_at__isnull=False, valid_from__lte=day,
    ).order_by("pk")
    defaults = effective_periods(Membership.objects.filter(member_id=member_id), day).order_by("pk")
    return Coalesce(
        Subquery(versions.values("colony_reporting_required")[:1]),
        Subquery(defaults.values("membership_type__colony_reporting_default")[:1]),
    )


def required_at(members, day):
    return members.annotate(report_required=_reporting_rule(OuterRef("pk"), day))


def report_for(member, year):
    return ColonyCount.objects.filter(member=member, reporting_year=year).select_related("current_revision").first()


def overview(members, year):
    reports = ColonyCount.objects.filter(reporting_year=year, member_id=OuterRef("pk"),
                                         current_revision__isnull=False)
    members = _members_at(members, year.reference_date, include_suspended=True)
    return required_at(members, year.reference_date).annotate(
        reported_count=Subquery(reports.values("current_revision__count")[:1]),
    ).order_by("family_name", "given_names", "pk")


def overdue_years(members, today):
    """Count all overdue member/year pairs in one SQL projection."""
    reference = OuterRef(OuterRef("reference_date"))
    types = effective_periods(Membership.objects.filter(member_id=OuterRef("pk")), reference)
    statuses = effective_periods(MembershipStatusPeriod.objects.filter(
        member_id=OuterRef("pk"), status__in=("active", "suspended"),
    ), reference)
    reported = ColonyCount.objects.filter(
        member_id=OuterRef("pk"), reporting_year_id=OuterRef(OuterRef("pk")),
        current_revision__isnull=False,
    )
    eligible = members.filter(
        Q(archived_at__isnull=True) | Q(archived_at__date__gt=OuterRef("reference_date")),
        Exists(types), Exists(statuses), ~Exists(reported),
    ).annotate(
        required=_reporting_rule(OuterRef("pk"), reference),
    ).filter(required=True).order_by()
    counts = eligible.values(bucket=Value(1)).annotate(total=Count("pk")).values("total")
    return reporting_years().filter(closes_on__lt=today).annotate(
        missing_count=Coalesce(Subquery(counts[:1]), Value(0)),
    ).filter(missing_count__gt=0)


def totals(rows):
    return rows.aggregate(
        member_count=Count("pk"), reported=Count("pk", filter=Q(reported_count__isnull=False)),
        missing_required=Count("pk", filter=Q(report_required=True, reported_count__isnull=True)),
        required=Count("pk", filter=Q(report_required=True)),
        reported_required=Count("pk", filter=Q(report_required=True, reported_count__isnull=False)),
        optional=Count("pk", filter=Q(report_required=False)),
        unconfirmed=Count("pk", filter=Q(report_required__isnull=True)),
        total=Sum("reported_count"),
    )


def own_readable(request):
    return profile.render_authorized_member(request)


def can_read_own(request):
    return own_readable(request) is not None


def own_editable(request):
    return profile.render_editable_member(request)


def own_unreported_years(member, years):
    # Use the same three-state policy as the administrative overview.
    day = OuterRef("reference_date")
    types = effective_periods(Membership.objects.filter(member=member), day)
    statuses = effective_periods(MembershipStatusPeriod.objects.filter(member=member, status="active"), day)
    reported = ColonyCount.objects.filter(member=member, reporting_year_id=OuterRef("pk"),
                                          current_revision__isnull=False)
    return years.filter(Exists(types), Exists(statuses), ~Exists(reported)).annotate(
        report_required=_reporting_rule(member.pk, day),
    )


def missing_own_years(member, years):
    return own_unreported_years(member, years).filter(report_required=True)


def own_task_summary(request):
    def load():
        years = open_years(reporting_clock.today())
        if not years.exists():
            return {"required": 0, "unconfirmed_year": None}
        member = own_editable(request)
        if member is None:
            return {"required": 0, "unconfirmed_year": None}
        return own_unreported_years(member, years).aggregate(
            required=Count("pk", filter=Q(report_required=True)),
            unconfirmed_year=Min("year", filter=Q(report_required__isnull=True, closes_on__gte=reporting_clock.today())),
        )

    return read_cached(request, "colony-own-task-summary", load)


def pending_own_count(request):
    return own_task_summary(request)["required"]


def membership_at_reference(member, year, *, administrator=False):
    return _members_at(Member.objects.filter(pk=member.pk), year.reference_date,
                       include_suspended=administrator).exists()


def reporting_dates_allow(year, today, *, administrator=False):
    return today >= year.opens_on or (administrator and today >= year.reference_date)


def reporting_deadline_open(year, today):
    """Own member editing is allowed only through the configured inclusive deadline."""
    return bool(year and today and year.opens_on <= today <= year.closes_on)


def own_editing_closed(year, today):
    return bool(year and today and today > year.closes_on)


def may_report(member, year, *, administrator=False):
    return (reporting_dates_allow(year, reporting_clock.today(), administrator=administrator)
            and membership_at_reference(member, year, administrator=administrator))


YEAR_FIELDS = {
    "reference_date": "Stichtag",
    "opens_on": "Meldebeginn",
    "closes_on": "Meldefrist",
    "notify_on_creation": "E-Mail bei Anlage",
    "reminder_days": "Erinnerung (Tage vorher)",
}


def validate_year_dates(year, reference_date, opens_on, closes_on, reminder_days):
    if not 1900 <= year <= 9999 or reference_date.year != year or not opens_on <= closes_on:
        raise ValidationError("Stichtag muss im Meldejahr liegen; die Meldefrist darf nicht vor dem Meldebeginn liegen.")
    if not 0 <= reminder_days <= 30:
        raise ValidationError("Erinnerung muss zwischen 0 und 30 Tagen liegen.")


def year_snapshot(campaign):
    return {
        "reference_date": campaign.reference_date.isoformat(),
        "opens_on": campaign.opens_on.isoformat(),
        "closes_on": campaign.closes_on.isoformat(),
        "notify_on_creation": campaign.notify_on_creation,
        "reminder_days": campaign.reminder_days,
    }


def year_revision(campaign):
    return campaign.changes.order_by("-pk").values_list("pk", flat=True).first() or 0


@transaction.atomic
def update_year(request, *, year, expected, reference_date, opens_on, closes_on,
                notify_on_creation, reminder_days, reason):
    role_admin.lock_control()
    actor = member_admin.actor_for(request, lock=True)
    if actor is None or member_admin.scopes(request, member_admin.MANAGE) is not None:
        raise PermissionDenied
    campaign = ColonyReportingYear.objects.select_for_update().filter(pk=year).first()
    if campaign is None:
        raise ValidationError("Meldejahr nicht vorhanden.")
    if year_revision(campaign) != expected:
        raise ValidationError("Das Meldejahr wurde inzwischen geändert. Bitte neu laden.")
    validate_year_dates(year, reference_date, opens_on, closes_on, reminder_days)
    if reference_date != campaign.reference_date and (
        campaign.reports.exists() or campaign.annualselection_set.exists() or campaign.annualassessment_set.exists()
    ):
        raise ValidationError("Der Stichtag ist nach der ersten Meldung nicht mehr änderbar.")
    reason = reason.strip()
    if not reason or len(reason) > 300:
        raise ValidationError("Bitte einen Änderungsgrund mit maximal 300 Zeichen angeben.")
    before = year_snapshot(campaign)
    campaign.reference_date = reference_date
    campaign.opens_on = opens_on
    campaign.closes_on = closes_on
    campaign.notify_on_creation = notify_on_creation
    campaign.reminder_days = reminder_days
    after = year_snapshot(campaign)
    if before != after:
        campaign.save(update_fields=[field for field in YEAR_FIELDS if before[field] != after[field]])
        ColonyYearChange.objects.create(reporting_year=campaign, actor=actor, reason=reason,
                                        before=before, after=after)
    return campaign


@transaction.atomic
def create_year(request, *, year, reference_date, opens_on, closes_on, notify_on_creation=True, reminder_days=7):
    role_admin.lock_control()
    actor = member_admin.actor_for(request, lock=True)
    if actor is None or member_admin.scopes(request, member_admin.MANAGE) is not None:
        raise PermissionDenied
    validate_year_dates(year, reference_date, opens_on, closes_on, reminder_days)
    if ColonyReportingYear.objects.filter(pk=year).exists():
        raise ValidationError("Dieses Meldejahr ist bereits eingerichtet.")
    return ColonyReportingYear.objects.create(
        year=year, reference_date=reference_date, opens_on=opens_on, closes_on=closes_on, recorded_by=actor,
        notify_on_creation=notify_on_creation, reminder_days=reminder_days,
    )


@transaction.atomic
def record(request, *, year, expected, count, reason, member_id=None, late_report_exception=False):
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
    if not administrator and own_editing_closed(campaign, reporting_clock.today()):
        raise ValidationError(
            "Die Meldefrist ist abgelaufen. Eigene Bearbeitung ist nur in der offenen Frist möglich; "
            "bitte eine begründete Nachmeldung über die Mitgliederverwaltung beantragen."
        )
    from fees.models import AnnualAssessment

    if AnnualAssessment.objects.filter(member=member, campaign=campaign).exists():
        raise ValidationError("Nach Abrechnung bitte einen Änderungsantrag stellen.")
    return persist_revision(
        actor, member, campaign, expected, count, reason, administrator=administrator,
        late_report_exception=late_report_exception,
    )


def persist_revision(actor, member, campaign, expected, count, reason, *, administrator,
                     late_report_exception=False, late_report_reason=None):
    """Internal writer; caller authorizes and holds control/member/campaign locks."""
    year = campaign.pk
    reason = reason.strip()
    if not isinstance(count, int) or not 0 <= count <= MAX_COUNT or len(reason) > 300:
        raise ValidationError("Bitte eine gültige nichtnegative Völkerzahl und einen Grund mit maximal 300 Zeichen angeben.")
    report = report_for(member, campaign)
    previous = report.current_revision if report else None
    if (previous.pk if previous else 0) != expected:
        raise ValidationError("Die Meldung wurde inzwischen geändert. Bitte neu laden.")
    if previous and previous.count == count:
        return previous
    is_increase = entry_rules.colony_report_increase(
        previous.count if previous else None, count,
    )
    today = reporting_clock.today()
    if not administrator and is_increase and entry_rules.report_after_cutoff(year, today):
        raise ValidationError(entry_rules.COLONY_LATE_INCREASE_ADMIN_REQUIRED)
    exception_reason = reason if late_report_reason is None else late_report_reason
    late_details = entry_rules.validate_late_report_exception(
        year, campaign.closes_on, today, late_report_exception, exception_reason,
        is_increase=is_increase,
    )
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
                 "source": "administration" if administrator else "self_service",
                 "late_report_after_cutoff": late_details["after_cutoff"],
                 "late_report_after_deadline": late_details["after_deadline"],
                 "late_report_increase": late_details["late_report_increase"],
                 "late_report_exception": late_details["late_report_exception"],
                 "late_report_reason": late_details["late_report_reason"]},
    )
    return revision
