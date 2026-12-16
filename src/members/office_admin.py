"""Office records and effective membership-derived end dates; no IAM writes."""
from uuid import uuid4

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef, Q, Subquery
from django.db.models.functions import Least
from django.utils import timezone

from accounts import role_admin
from accounts.permissions import PermissionCode

from . import member_admin
from .models import (
    ClubOffice,
    Member,
    MemberChange,
    Membership,
    MembershipStatusPeriod,
    OfficeAssignment,
)
from .selectors import effective_periods, membership_snapshot

END_STATES = ("ended", "excluded", "deceased", "dissolved")
MAX_OFFICES = 100


def scopes(request):
    return member_admin.scopes_many(
        request, member_admin.READ, member_admin.MANAGE, PermissionCode.MEMBER_LIFECYCLE_MANAGE,
    )


def can_manage(projection):
    # Office occupancy is club-wide; a restricted editor must not infer hidden incumbents.
    return (projection[member_admin.MANAGE] is None
            and projection[PermissionCode.MEMBER_LIFECYCLE_MANAGE] is None)


def visible_members(projection):
    read, manage = projection[member_admin.READ], projection[member_admin.MANAGE]
    if read is not None and manage is not None and not (read or manage):
        raise PermissionDenied
    return member_admin.visible_from_scopes(read, manage)


def assignments(members, *, day=None, history=False, kind=""):
    """First effective terminal status ends the office even after a later readmission."""
    terminal = MembershipStatusPeriod.objects.filter(
        member_id=OuterRef("member_id"), superseded=False, status__in=END_STATES,
        valid_from__gte=OuterRef("valid_from"),
    ).order_by("valid_from", "pk").values("valid_from")[:1]
    start_memberships = effective_periods(Membership.objects.filter(
        member_id=OuterRef("member_id"), superseded=False,
    ), OuterRef("valid_from"))
    start_statuses = effective_periods(MembershipStatusPeriod.objects.filter(
        member_id=OuterRef("member_id"), superseded=False, status__in=("active", "suspended"),
    ), OuterRef("valid_from"))
    result = OfficeAssignment.objects.filter(member__in=members).select_related(
        "member", "office",
    ).annotate(
        membership_end=Subquery(terminal),
        effective_until=Least("valid_until", "membership_end"),
        start_membership_valid=Exists(start_memberships),
        start_status_valid=Exists(start_statuses),
    )
    if kind:
        result = result.filter(office__kind=kind)
    if not history:
        result = result.filter(
            voided_at__isnull=True, valid_from__lte=day,
            start_membership_valid=True, start_status_valid=True,
        ).filter(
            Q(effective_until__isnull=True) | Q(effective_until__gt=day),
        )
    return result.order_by("office__kind", "office__name", "-valid_from", "pk")


def _writer(request):
    role_admin.lock_control()
    actor = member_admin.actor_for(request, lock=True)
    if actor is None or not can_manage(scopes(request)):
        raise PermissionDenied
    return actor


def _reference(value):
    value = value.strip()
    if not value or len(value) > 200:
        raise ValidationError("Beschlussreferenz oder nachvollziehbaren Grund angeben.")
    return value


@transaction.atomic
def create_function(request, name, multiple_holders):
    _writer(request)
    name = name.strip()
    if ClubOffice.objects.count() >= MAX_OFFICES:
        raise ValidationError("Maximal 100 Amts- und Funktionsbezeichnungen möglich.")
    if not name or len(name) > 120 or ClubOffice.objects.filter(name__iexact=name).exists():
        raise ValidationError("Bitte eine neue, eindeutige Funktionsbezeichnung angeben.")
    try:
        with transaction.atomic():
            return ClubOffice.objects.create(
                key=uuid4().hex, name=name, kind="function", multiple_holders=multiple_holders,
            )
    except IntegrityError as error:
        raise ValidationError("Die Vereinsfunktion existiert bereits.") from error


def _audit(member, actor, action, assignment, reference, **details):
    MemberChange.objects.create(
        member=member, actor=actor, action=action,
        details={"office": assignment.office.name, "assignment": assignment.pk,
                 "reference": reference, **details},
    )


@transaction.atomic
def assign(request, *, member_number, office_id, day, reference):
    actor = _writer(request)
    reference = _reference(reference)
    if day > timezone.localdate():
        raise ValidationError("Amtsbeginn darf nicht in der Zukunft liegen.")
    member = Member.objects.select_for_update().filter(member_number=member_number).first()
    office = ClubOffice.objects.filter(pk=office_id).first()
    if member is None or office is None:
        raise ValidationError("Mitgliedsnummer oder Vereinsamt nicht gefunden.")
    snapshot = membership_snapshot(member, day)
    status = snapshot["status"]
    if not snapshot["membership"] or not status or status.status not in {"active", "suspended"}:
        raise ValidationError("Am Amtsbeginn muss eine bestehende Mitgliedschaft nachgewiesen sein.")
    # No implicit election, no automatic term end or transfer. Explicitly close
    # the previous recorded interval first, even if its derived end is earlier.
    overlaps = OfficeAssignment.objects.filter(office=office, voided_at__isnull=True).filter(
        Q(valid_until__isnull=True) | Q(valid_until__gt=day),
    )
    if office.multiple_holders:
        overlaps = overlaps.filter(member=member)
    if overlaps.exists():
        raise ValidationError("Überschneidung: zuerst die bisherige Zuordnung beenden oder korrigieren.")
    assignment = OfficeAssignment.objects.create(
        member=member, office=office, valid_from=day, resolution_reference=reference, recorded_by=actor,
    )
    _audit(member, actor, "office_assigned", assignment, reference, valid_from=day.isoformat())
    return assignment


@transaction.atomic
def end(request, key, *, day, reference):
    actor = _writer(request)
    reference = _reference(reference)
    assignment = OfficeAssignment.objects.select_for_update().select_related("member", "office").filter(pk=key).first()
    if assignment is None or assignment.voided_at or assignment.valid_until:
        raise ValidationError("Keine offene Amtszuordnung gefunden.")
    if not assignment.valid_from < day <= timezone.localdate():
        raise ValidationError("Ersten Tag ohne Amt nach dem Amtsbeginn und bis heute angeben.")
    assignment.valid_until = day
    assignment.end_reference = reference
    assignment.save(update_fields=["valid_until", "end_reference"])
    _audit(assignment.member, actor, "office_ended", assignment, reference, valid_until=day.isoformat())


@transaction.atomic
def void(request, key, *, reference):
    actor = _writer(request)
    reference = _reference(reference)
    assignment = OfficeAssignment.objects.select_for_update().select_related("member", "office").filter(pk=key).first()
    if assignment is None or assignment.voided_at:
        raise ValidationError("Keine korrigierbare Amtszuordnung gefunden.")
    assignment.voided_at = timezone.now()
    assignment.void_reference = reference
    assignment.save(update_fields=["voided_at", "void_reference"])
    _audit(assignment.member, actor, "office_voided", assignment, reference,
           valid_from=assignment.valid_from.isoformat(),
           valid_until=assignment.valid_until.isoformat() if assignment.valid_until else None)
