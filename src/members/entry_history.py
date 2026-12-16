"""Documented first-entry metadata; optional correction of a simple initial period."""
from datetime import date

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from accounts import role_admin
from accounts.permissions import PermissionCode

from . import audit_history, import_service, member_admin
from .models import Member, MemberChange

FIELDS = ("first_entry_date", "first_entry_year")


def initial_periods(member):
    membership = member.memberships.filter(superseded=False).order_by("valid_from", "pk").first()
    status = member.status_periods.filter(superseded=False, status__in=("active", "suspended")).order_by(
        "valid_from", "pk",
    ).first()
    return membership, status


def revision(member, periods):
    return import_service.fingerprint({
        "member": member.pk, "archive": member.archived_at,
        **{field: getattr(member, field) for field in FIELDS},
        "birth_date": member.birth_date,
        "periods": [(period.pk, period.valid_from, period.valid_until) if period else None for period in periods],
        "event": member.lifecycle_events.order_by("-pk").values_list("pk", flat=True).first(),
    })


def can_adjust(request, member):
    return member_admin.allowed(request, member, PermissionCode.MEMBER_LIFECYCLE_MANAGE)


def validate_entry(member, data, periods):
    day, year = data.get("first_entry_date"), data.get("first_entry_year")
    today = timezone.localdate()
    if day is not None:
        if not isinstance(day, date) or day > today or (year is not None and year != day.year):
            raise ValidationError("Eintrittsdatum und Eintrittsjahr müssen übereinstimmen und dürfen nicht in der Zukunft liegen.")
        year = day.year
    if year is None or not isinstance(year, int) or not 1 <= year <= today.year:
        raise ValidationError("Bitte ein Eintrittsdatum oder ein gültiges Eintrittsjahr angeben.")
    if member.birth_date and (year < member.birth_date.year or (day and day < member.birth_date)):
        raise ValidationError("Der Ersteintritt darf nicht vor der Geburt liegen.")
    if data.get("adjust_periods"):
        if day is None:
            raise ValidationError("Für die historische Zeitraumkorrektur ist ein genaues Datum erforderlich.")
    else:
        for period in periods:
            if period and (year > period.valid_from.year or (day and day > period.valid_from)):
                raise ValidationError("Der Ersteintritt liegt nach einem bereits dokumentierten Mitgliedschaftsbeginn. Bitte die Historie prüfen.")
    return {"first_entry_date": day, "first_entry_year": year}


def adjust_initial_periods(member, periods, day):
    """Only a single, matching active initial interval can be corrected here."""
    membership, status = periods
    if (member.archived_at or not membership or not status or status.status != "active"
            or membership.valid_from != status.valid_from
            or membership.valid_until is not None or status.valid_until is not None
            or member.memberships.count() != 1 or member.status_periods.count() != 1
            or member.lifecycle_events.exists() or member.honorary_awards.exists()):
        raise ValidationError("Die Mitgliedschaft hat eine komplexe Historie. Eine automatische Zeitraumkorrektur ist hier nicht zulässig.")
    before = membership.valid_from
    if before == day:
        return {}
    if member.colony_counts.filter(current_revision__reference_date__lt=day).exists():
        raise ValidationError("Die Korrektur würde eine vorhandene Jahresmeldung vor den Mitgliedschaftsbeginn verschieben.")
    membership.valid_from = status.valid_from = day
    membership.save(update_fields=["valid_from"])
    status.save(update_fields=["valid_from"])
    return {
        "membership_start": {"before": before.isoformat(), "after": day.isoformat()},
        "status_start": {"before": before.isoformat(), "after": day.isoformat()},
    }


@transaction.atomic
def update(request, key, data):
    role_admin.lock_control()
    actor = member_admin.actor_for(request, lock=True)
    member = Member.objects.select_for_update().filter(pk=key).first()
    if actor is None or member is None or not member_admin.allowed(request, member, member_admin.MANAGE):
        raise PermissionDenied
    if member.archived_at:
        raise ValidationError("Archivierte Mitgliederdatensätze können hier nicht geändert werden.")
    periods = initial_periods(member)
    if revision(member, periods) != data.get("expected"):
        raise ValidationError("Die Daten wurden inzwischen geändert. Bitte neu laden.")
    reason = (data.get("reason") or "").strip()
    if not reason or len(reason) > 300 or not data.get("confirm"):
        raise ValidationError("Bitte die Korrektur begründen und bestätigen.")
    values = validate_entry(member, data, periods)
    changes = audit_history.field_changes(member, values, FIELDS)
    period_changes = {}
    if data.get("adjust_periods"):
        if not can_adjust(request, member):
            raise PermissionDenied
        period_changes = adjust_initial_periods(member, periods, values["first_entry_date"])
    if changes:
        for field in changes:
            setattr(member, field, values[field])
        member.full_clean()
        member.save(update_fields=list(changes))
    if changes or period_changes:
        MemberChange.objects.create(member=member, actor=actor, action="first_entry_corrected", details={
            "fields": sorted(changes), "changes": changes, "period_changes": period_changes, "reason": reason,
        })
    return member
