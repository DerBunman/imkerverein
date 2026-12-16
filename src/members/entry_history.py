"""Documented first entry and explicit historical membership corrections."""
from datetime import date

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from accounts import role_admin
from accounts.permissions import PermissionCode

from . import audit_history, import_service, member_admin
from .models import Member, MemberChange, Membership, MembershipStatusPeriod, MembershipType

FIELDS = ("first_entry_date", "first_entry_year")


def initial_periods(member):
    membership = member.memberships.filter(superseded=False).select_related("membership_type").order_by("valid_from", "pk").first()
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
        "type": periods[0].membership_type_id if periods[0] else None,
        "status": periods[1].status if periods[1] else None,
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


def simple_initial_history(member, periods):
    membership, status = periods
    return (not member.archived_at and membership is not None and status is not None
            and status.status == "active" and membership.valid_from == status.valid_from
            and membership.valid_until is None and status.valid_until is None
            and member.memberships.count() == 1 and member.status_periods.count() == 1
            and not member.lifecycle_events.exists() and not member.honorary_awards.exists())


def extend_initial_history(member, periods, day, historical_type, actor):
    """Fill only the gap before existing periods; never move event-linked boundaries."""
    membership, status = periods
    if not membership or not status or status.status != "active":
        raise ValidationError("Ein erster aktiver Status und eine erste Typzuordnung müssen vorhanden sein.")
    if day > min(membership.valid_from, status.valid_from):
        raise ValidationError("Bei mehreren Zeiträumen kann hier nur ein früherer Beginn ergänzt werden. Spätere Zeiträume bleiben erhalten.")
    if member.status_periods.filter(superseded=False, valid_from__lt=status.valid_from).exists():
        raise ValidationError("Vor dem ersten aktiven Status liegt bereits ein anderer Status. Diesen Zeitraum zuerst gesondert klären.")
    if member.lifecycle_events.filter(effective_date__lt=min(membership.valid_from, status.valid_from)).exists():
        raise ValidationError("Ein früherer Mitgliedschaftsvorgang ist dokumentiert. Diesen zuerst gesondert klären.")
    changes = {}
    if day < membership.valid_from:
        kind = MembershipType.objects.select_for_update().filter(
            pk=getattr(historical_type, "pk", None), is_active=True,
            statutory_class__in=("ordinary", "passive"),
        ).first()
        if kind is None:
            raise ValidationError("Bitte den nachweislich damals geltenden Mitgliedschaftstyp auswählen.")
        Membership.objects.create(member=member, membership_type=kind, valid_from=day,
                                  valid_until=membership.valid_from, recorded_by=actor)
        changes["historical_membership"] = {
            "type": kind.name, "from": day.isoformat(), "until": membership.valid_from.isoformat(),
        }
    if day < status.valid_from:
        MembershipStatusPeriod.objects.create(member=member, status="active", valid_from=day,
                                              valid_until=status.valid_from, recorded_by=actor)
        changes["historical_status"] = {"from": day.isoformat(), "until": status.valid_from.isoformat()}
    return changes


def adjust_initial_periods(member, periods, day, *, historical_type, actor):
    membership, status = periods
    if membership and status and day == membership.valid_from == status.valid_from:
        return {}
    if historical_type is not None or not simple_initial_history(member, periods):
        return extend_initial_history(member, periods, day, historical_type, actor)
    before = membership.valid_from
    if day < before and membership.membership_type.statutory_class not in {"ordinary", "passive"}:
        raise ValidationError("Die ursprüngliche Typzuordnung ist ungeklärt oder besonders geschützt. Bitte den damaligen Mitgliedschaftstyp auswählen.")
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
        period_changes = adjust_initial_periods(
            member, periods, values["first_entry_date"], historical_type=data.get("historical_type"), actor=actor,
        )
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
