"""Shared scope, availability and contact helpers for equipment selectors."""
from urllib.parse import quote
from uuid import UUID

from django.contrib.postgres.expressions import ArraySubquery
from django.core.exceptions import PermissionDenied
from django.db.models import CharField, Exists, OuterRef, Q
from django.db.models.functions import Cast
from django.utils import timezone

from members import member_admin
from members.models import Membership, MembershipStatusPeriod

from . import access
from .models import EquipmentAsset, EquipmentType, Loan, LoanTransfer, Reservation

PAGE_SIZE = 20
INTERVAL_LIMIT = 3
CONFLICT_LIMIT = 5


def effective_max_loan_days(asset):
    """Asset override, otherwise type maximum, otherwise unlimited (None)."""
    if asset.max_loan_days is not None:
        return asset.max_loan_days
    return asset.equipment_type.max_loan_days


def _scope_uuids(values):
    keys = []
    for value in values or ():
        try:
            keys.append(UUID(value))
        except (ValueError, TypeError, AttributeError):
            continue
    return keys


def asset_scope_filter(scope):
    """Q filter matching assets covered by a scope set (None => global/all)."""
    if scope is None:
        return Q()
    keys = _scope_uuids(scope)
    if not keys:
        return Q(pk__in=[])
    return Q(pk__in=keys) | Q(equipment_type_id__in=keys)


def type_scope_filter(scope):
    if scope is None:
        return Q()
    return Q(pk__in=_scope_uuids(scope))


def scoped_assets(request, code):
    scope = access.scopes(request, code)
    return EquipmentAsset.objects.filter(asset_scope_filter(scope))


def blocked_intervals(now=None):
    now = now or timezone.now()
    return Reservation.objects.filter(
        status="confirmed", ends_at__gt=now,
    ).order_by("starts_at", "pk")


def _confirmed_reservation_ids_batch(asset_ids, now=None):
    """SQL-bounded reservation ids in stable period order, including one sentinel."""
    now = now or timezone.now()
    rows = Reservation.objects.filter(
        asset_id=OuterRef("pk"), status="confirmed", ends_at__gt=now,
    ).order_by("starts_at", "pk").annotate(
        reservation_key=Cast("pk", output_field=CharField()),
    ).values("reservation_key")[:INTERVAL_LIMIT + 1]
    return dict(EquipmentAsset.objects.filter(pk__in=asset_ids).annotate(
        reservation_ids=ArraySubquery(rows),
    ).values_list("pk", "reservation_ids"))


def _active_loans_batch(asset_ids):
    rows = (
        Loan.objects.filter(asset_id__in=asset_ids, status="active")
        .select_related("member").order_by("asset_id", "due_at", "pk")
    )
    result = {}
    for loan in rows:
        result.setdefault(loan.asset_id, loan)
    return result


def _last_returned_loans_batch(asset_ids):
    if not asset_ids:
        return {}
    rows = (
        Loan.objects.filter(asset_id__in=asset_ids, status="returned")
        .select_related("member")
        .order_by("asset_id", "-returned_at", "-created_at", "-pk")
        .distinct("asset_id")
    )
    return {loan.asset_id: loan for loan in rows}


def _merged_blocked(reservations, loans):
    entries = list(reservations)
    entries.extend(loans)
    entries.sort(key=lambda item: (item[0], item[1], item[2]))
    return entries[:INTERVAL_LIMIT], len(entries) > INTERVAL_LIMIT


def asset_blocked_intervals(asset):
    """All confirmed reservation and active loan intervals for one asset (no names)."""
    reservations = blocked_intervals().filter(asset=asset).values_list("starts_at", "ends_at")
    loans = Loan.objects.filter(asset=asset, status="active").values_list("issued_at", "due_at")
    entries = [(start, end, "reservation") for start, end in reservations]
    entries.extend((start, end, "loan") for start, end in loans)
    entries.sort(key=lambda item: (item[0], item[1], item[2]))
    return entries


def has_confirmed_overlap(asset, starts_at, ends_at, *, exclude=None):
    return confirmed_overlaps(asset, starts_at, ends_at, exclude_reservation_id=exclude).exists()


def confirmed_overlaps(asset, starts_at, ends_at, *, exclude_reservation_id=None):
    queryset = asset.reservations.filter(status="confirmed").filter(
        starts_at__lt=ends_at, ends_at__gt=starts_at,
    )
    if exclude_reservation_id is not None:
        queryset = queryset.exclude(pk=exclude_reservation_id)
    return queryset.order_by("starts_at", "pk")


def confirmation_conflicts(asset, starts_at, ends_at, *, exclude_reservation_id=None):
    """Bounded conflict projection with total count/truncated flag for UI/audit."""
    queryset = confirmed_overlaps(
        asset, starts_at, ends_at, exclude_reservation_id=exclude_reservation_id,
    )
    rows = list(queryset[:CONFLICT_LIMIT + 1])
    truncated = len(rows) > CONFLICT_LIMIT
    if truncated:
        total = queryset.count()
        rows = rows[:CONFLICT_LIMIT]
    else:
        total = len(rows)
    return {"reservations": rows, "count": total, "truncated": truncated}


def _eligible_member_filter(day, member_ref="pk"):
    """SQL eligibility matching active, approved, non-suspended loan eligibility."""
    effective = Q(valid_until__isnull=True) | Q(valid_until__gt=day)
    effective_version = (
        Q(membership_type__versions__approved_at__isnull=False)
        & Q(membership_type__versions__valid_from__lte=day)
        & Q(membership_type__versions__superseded=False)
        & Q(membership_type__versions__equipment_loans_eligible=True)
        & (
            Q(membership_type__versions__valid_until__isnull=True)
            | Q(membership_type__versions__valid_until__gt=day)
        )
    )
    active_membership = Exists(
        Membership.objects.filter(
            member_id=OuterRef(member_ref), valid_from__lte=day, superseded=False,
        ).filter(effective).filter(effective_version),
    )
    active_status = Exists(
        MembershipStatusPeriod.objects.filter(
            member_id=OuterRef(member_ref), status="active", valid_from__lte=day,
            superseded=False,
        ).filter(effective),
    )
    return active_membership, active_status


def member_scope_filter_from_scopes(scopes):
    read = scopes[member_admin.READ]
    manage = scopes[member_admin.MANAGE]
    if read is None or manage is None:
        return Q()
    return Q(member_id__in=member_admin.visible_from_scopes(read, manage))


def _member_scope(request, scopes=None):
    """Member object scope for steward reservation/loan visibility."""
    if scopes is None:
        scopes = member_admin.scopes_many(request, member_admin.READ, member_admin.MANAGE)
    return member_scope_filter_from_scopes(scopes)


def scoped_assets_qs(scope):
    return EquipmentAsset.objects.filter(asset_scope_filter(scope))


def _reservation_scope_filter(scope):
    return Q() if scope is None else Q(asset__in=scoped_assets_qs(scope))


def _reservation_manage_scope(request):
    scope = access.scopes(request, access.RESERVATION_MANAGE)
    if scope is not None and not scope:
        raise PermissionDenied
    return scope, _member_scope(request)


def _loan_asset_filter(issue_scope, return_scope):
    if issue_scope is None or return_scope is None:
        return Q()
    keys = []
    for scope in (issue_scope, return_scope):
        keys.extend(_scope_uuids(scope))
    keys = list(dict.fromkeys(keys))
    if not keys:
        return Q(asset_id__in=[])
    return Q(asset_id__in=keys) | Q(asset__equipment_type_id__in=keys)


def _transfer_member_scope_filter(member_scopes):
    if member_scopes is None:
        return Q()
    read = member_scopes[member_admin.READ]
    manage = member_scopes[member_admin.MANAGE]
    if read is None or manage is None:
        return Q()
    visible_members = member_admin.visible_from_scopes(read, manage)
    return Q(from_member__in=visible_members) & Q(to_member__in=visible_members)


def _actionable_transfer_exists(member_scopes):
    return Exists(
        LoanTransfer.objects.filter(loan_id=OuterRef("pk"), status="accepted")
        .filter(_transfer_member_scope_filter(member_scopes)),
    )


def _loan_manage_scope(request):
    scopes = access.loan_scopes(request)
    issue_scope, return_scope = scopes[access.LOAN_ISSUE], scopes[access.LOAN_RETURN]
    if not ((issue_scope is None or bool(issue_scope))
            or (return_scope is None or bool(return_scope))):
        raise PermissionDenied
    member_scopes = member_admin.scopes_many(request, member_admin.READ, member_admin.MANAGE)
    return (
        issue_scope, return_scope, _member_scope(request, member_scopes), member_scopes,
    )


def inventory_types_for_scope(scope):
    return EquipmentType.objects.filter(type_scope_filter(scope))


def scope_available(scope):
    return scope is None or bool(scope)


def _mail_href(value):
    value = (value or "").strip()
    if not value or "@" not in value or any(
        char.isspace() or not char.isprintable() for char in value
    ):
        return ""
    return "mailto:" + quote(value, safe="@.+_-")


def _tel_href(value):
    value = (value or "").strip()
    cleaned = "".join(char for char in value if char.isdigit() or char == "+")
    return "tel:" + cleaned if any(char.isdigit() for char in cleaned) else ""


def _contact_for(member):
    return {
        "email": member.contact_email.strip(),
        "email_href": _mail_href(member.contact_email),
        "phone": member.phone.strip(),
        "phone_href": _tel_href(member.phone),
        "mobile": member.mobile.strip(),
        "mobile_href": _tel_href(member.mobile),
    }


def _member_key(value):
    try:
        return UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None
