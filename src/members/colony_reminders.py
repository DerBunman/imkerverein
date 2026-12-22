"""Bounded local worker adapter; one message per member, campaign and phase."""
from datetime import timedelta
from time import monotonic

from django.contrib.auth.hashers import UNUSABLE_PASSWORD_PREFIX
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Exists, F, OuterRef, Q, Subquery
from django.db.models.functions import Lower, Trim
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from accounts import invitations, role_admin
from accounts.models import Invitation
from notifications import mail, outbox

from . import colonies, member_invites
from .models import ColonyReminderEvent, ColonyReportingYear, Member, MemberEmailChange
from .selectors import active_member

MAX_EVENTS = 20
MAX_CAMPAIGNS = 10
MAX_CANDIDATES = 100


def due_phases(year, today):
    if today > year.closes_on:
        return ()
    result = []
    if year.notify_on_creation:
        result.append("initial")
    if year.reminder_days and today >= year.closes_on - timedelta(days=year.reminder_days):
        result.append("deadline")
    return tuple(result)


def recipient_allowed(member):
    return bool(
        member.user_id and member.user.is_active and member.user.has_usable_password()
        and active_member(member, timezone.localdate())
        and member_invites.unique_address(member)
        and member.user.email == member.contact_email.strip().lower()
        and invitations.has_verified_email(member.user)
    )


def missing(year, members):
    return colonies.overview(members, year).filter(report_required=True, reported_count__isnull=True)


def context_for(year, phase):
    return {
        "path": reverse("accounts:colonies") + f"?jahr={year.pk}",
        "year": year.pk, "reference_date": year.reference_date.strftime("%d.%m.%Y"),
        "opens_on": year.opens_on.strftime("%d.%m.%Y"),
        "closes_on": year.closes_on.strftime("%d.%m.%Y"),
        "initial": phase == "initial",
    }


@sensitive_variables()
def delivery_allowed(payload):
    year = ColonyReportingYear.objects.filter(pk=payload["year"]).first()
    member = Member.objects.filter(pk=payload["member_id"]).select_related("user").first()
    phase = payload["phase"]
    return bool(
        role_admin.operations_enabled() and year and member and phase in due_phases(year, timezone.localdate())
        and recipient_allowed(member) and missing(year, Member.objects.filter(pk=member.pk)).exists()
        and payload["recipients"] == [member.contact_email.strip().lower()]
        and payload["context"] == context_for(year, phase)
    )


@transaction.atomic
def schedule_one(year_id, member_id, phase):
    role_admin.lock_control()
    if outbox.restore_quarantine_active(lock=True):
        return False
    year = ColonyReportingYear.objects.select_for_update().filter(pk=year_id).first()
    member = Member.objects.select_for_update(of=("self",)).filter(pk=member_id).select_related("user").first()
    today = timezone.localdate()
    if not year or not member or phase not in due_phases(year, today):
        return False
    if ColonyReminderEvent.objects.filter(member=member, reporting_year=year, phase=phase).exists():
        return False
    if phase == "deadline" and year.notify_on_creation:
        initial = ColonyReminderEvent.objects.filter(
            member=member, reporting_year=year, phase="initial", created_at__date=today,
        ).exists()
        if initial:
            # Never enqueue two reminders for the same person on one day.
            return False
    if not recipient_allowed(member) or not missing(year, Member.objects.filter(pk=member.pk)).exists():
        return False
    job = outbox.enqueue_colony_reminder(member, year, phase, context_for(year, phase))
    ColonyReminderEvent.objects.create(member=member, reporting_year=year, phase=phase, mail_event=job)
    return True


def eligible_candidates(today):
    # Filter the common non-deliverable cases in SQL before taking a bounded
    # batch, then recheck the complete recipient policy under the domain lock.
    duplicates = Member.objects.filter(contact_email__iexact=OuterRef("contact_email")).exclude(pk=OuterRef("pk"))
    latest_change = MemberEmailChange.objects.filter(
        member_id=OuterRef("pk"), user_id=OuterRef("user_id"), completed_at__isnull=False,
    ).order_by("-completed_at", "-pk")
    accepted = Invitation.objects.filter(
        accepted_user_id=OuterRef("user_id"), email=OuterRef("user__email"), accepted_at__isnull=False,
    )
    members = Member.objects.filter(
        user__isnull=False, user__is_active=True, archived_at__isnull=True,
    ).exclude(person_kind__in=("minor", "legal")).exclude(user__password__startswith=UNUSABLE_PASSWORD_PREFIX)
    if role_admin.local_enabled():
        members = members.filter(contact_email__iendswith="@example.invalid")
    else:
        members = members.exclude(contact_email="")
    return colonies._members_at(members, today).annotate(
        normalized_contact=Lower(Trim("contact_email")),
        latest_verified=Subquery(latest_change.values("new_email")[:1]),
    ).filter(
        normalized_contact=F("user__email"),
    ).filter(~Exists(duplicates)).filter(
        Q(latest_verified=F("user__email")) | (Q(latest_verified__isnull=True) & Exists(accepted)),
    )


def schedule_due():
    if not role_admin.operations_enabled() or not mail.transport_ready():
        return 0
    today = timezone.localdate()
    queued = 0
    deadline = monotonic() + 10
    years = ColonyReportingYear.objects.filter(closes_on__gte=today).order_by("closes_on", "year")[:MAX_CAMPAIGNS]
    for year in years:
        for phase in due_phases(year, today):
            recorded = ColonyReminderEvent.objects.filter(
                reporting_year=year, member_id=OuterRef("pk"), phase=phase,
            )
            candidates = missing(year, eligible_candidates(today)).filter(~Exists(recorded)).order_by("pk")
            if phase == "deadline" and year.notify_on_creation:
                initial_today = ColonyReminderEvent.objects.filter(
                    reporting_year=year, member_id=OuterRef("pk"), phase="initial", created_at__date=today,
                )
                candidates = candidates.filter(~Exists(initial_today))
            for key in candidates.values_list("pk", flat=True)[:MAX_CANDIDATES]:
                if monotonic() >= deadline:
                    return queued
                try:
                    queued += int(schedule_one(year.pk, key, phase))
                except ValidationError:
                    # Queue capacity or transport changed. Retry in a later worker pass.
                    return queued
                if queued >= MAX_EVENTS:
                    return queued
    return queued
