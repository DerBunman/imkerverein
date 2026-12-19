"""Bounded read projections for equipment inventory and reservations (#78).

Privacy invariant: member-facing projections never expose another borrower's
identity. Availability is expressed only as blocked intervals and asset status.
"""
from uuid import UUID

from django.contrib.postgres.expressions import ArraySubquery
from django.contrib.postgres.fields import ArrayField
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import DateTimeField, Exists, Func, OuterRef, Q
from django.utils import timezone

from members import member_admin

from . import access, notifications
from .eligibility import eligibility_reason, member_loans_eligible
from .models import (
    EquipmentAsset,
    EquipmentAudit,
    EquipmentNotice,
    EquipmentType,
    Reservation,
    ReservationExtension,
)

PAGE_SIZE = 20
INTERVAL_LIMIT = 3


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


def blocked_intervals():
    return Reservation.objects.filter(
        status="confirmed", ends_at__gt=timezone.now(),
    ).order_by("starts_at", "pk")


def _blocked_intervals_batch(asset_ids):
    """Limit each indexed lookup in SQL, including one sentinel for more."""
    intervals = blocked_intervals().filter(asset_id=OuterRef("pk")).annotate(
        span=Func("starts_at", "ends_at", template="ARRAY[%(expressions)s]",
                  output_field=ArrayField(DateTimeField())),
    ).values("span")[:INTERVAL_LIMIT + 1]
    return dict(EquipmentAsset.objects.filter(pk__in=asset_ids).annotate(
        blocked=ArraySubquery(intervals),
    ).values_list("pk", "blocked"))


def has_confirmed_overlap(asset, starts_at, ends_at, *, exclude=None):
    queryset = asset.reservations.filter(status="confirmed").filter(
        starts_at__lt=ends_at, ends_at__gt=starts_at,
    )
    if exclude is not None:
        queryset = queryset.exclude(pk=exclude)
    return queryset.exists()


def catalog_access(request):
    member = access.current_member(request)
    if member is None:
        raise PermissionDenied
    reason = eligibility_reason(member, timezone.localdate())
    return {"eligible": not reason, "eligibility_reason": reason}


def catalog_assets():
    return (
        EquipmentAsset.objects.select_related("equipment_type").exclude(status="retired")
        .only("equipment_type__name", "equipment_type__max_loan_days", "inventory_number",
              "description", "accessories", "status", "max_loan_days")
        .order_by("equipment_type__name", "inventory_number", "pk")
    )


def catalog_projection(request):
    """Member catalog: non-retired assets with status and blocked intervals."""
    projection = catalog_access(request)
    page = Paginator(catalog_assets(), PAGE_SIZE).get_page(request.GET.get("page"))
    assets = list(page)
    blocked = _blocked_intervals_batch([asset.pk for asset in assets])
    return {
        **projection, "page": page,
        "assets": [
            {
                "asset": asset,
                "max_loan_days": effective_max_loan_days(asset),
                "blocked": blocked.get(asset.pk, [])[:INTERVAL_LIMIT],
                "more": len(blocked.get(asset.pk, [])) > INTERVAL_LIMIT,
            }
            for asset in assets
        ],
    }


def own_reservations(request):
    member = access.current_member(request)
    if member is None:
        raise PermissionDenied
    return (
        Reservation.objects.filter(member=member)
        .select_related("asset", "asset__equipment_type")
        .annotate(
            has_open_extension=Exists(
                ReservationExtension.objects.filter(
                    reservation_id=OuterRef("pk"), status="requested",
                )
            ),
        )
        .order_by("-starts_at", "-created_at", "pk")
    )


def own_reservation(request, reservation_id):
    member = access.current_member(request)
    if member is None:
        raise PermissionDenied
    reservation = (
        Reservation.objects.select_related("asset", "asset__equipment_type", "member")
        .annotate(
            has_open_extension=Exists(
                ReservationExtension.objects.filter(
                    reservation_id=OuterRef("pk"), status="requested",
                )
            ),
        )
        .filter(pk=reservation_id, member=member).first()
    )
    if reservation is None:
        raise PermissionDenied
    return reservation


def _member_scope(request):
    """Member object scope for steward reservation visibility."""
    scopes = member_admin.scopes_many(request, member_admin.READ, member_admin.MANAGE)
    read = scopes[member_admin.READ]
    manage = scopes[member_admin.MANAGE]
    if read is None or manage is None:
        return Q()
    return Q(member_id__in=member_admin.visible_from_scopes(read, manage))


def _reservation_scope_filter(scope):
    return Q() if scope is None else Q(asset__in=scoped_assets_qs(scope))


def _reservation_manage_scope(request):
    scope = access.scopes(request, access.RESERVATION_MANAGE)
    if scope is not None and not scope:
        raise PermissionDenied
    return scope, _member_scope(request)


def _admin_reservation_queryset(scope, member_scope):
    return (
        Reservation.objects.select_related("asset", "asset__equipment_type", "member")
        .filter(_reservation_scope_filter(scope), member_scope)
    )


def admin_reservations(request):
    """Steward worklist: reservations on managed assets for visible members."""
    scope, member_scope = _reservation_manage_scope(request)
    return _admin_reservation_queryset(scope, member_scope).order_by("status", "starts_at", "pk")


def admin_reservation(request, reservation_id):
    """One reservation within the steward's asset and member scope."""
    scope, member_scope = _reservation_manage_scope(request)
    reservation = _admin_reservation_queryset(scope, member_scope).annotate(
        has_open_extension=Exists(ReservationExtension.objects.filter(
            reservation_id=OuterRef("pk"), status="requested",
        )),
    ).filter(pk=reservation_id).first()
    if reservation is None:
        raise PermissionDenied
    return reservation


def inventory_assets(request):
    scope = access.scopes(request, access.INVENTORY_MANAGE)
    return EquipmentAsset.objects.select_related("equipment_type").filter(asset_scope_filter(scope))


def inventory_types(request):
    scope = access.scopes(request, access.INVENTORY_MANAGE)
    return EquipmentType.objects.filter(type_scope_filter(scope))


def inventory_changes():
    return EquipmentAudit.objects.filter(
        Q(action__in=("asset_created", "type_created"))
        | Q(action="asset_status_changed", details__changes__has_key="status")
        | Q(action="type_updated", details__changes__has_any_keys=["name", "max_loan_days", "description"])
        | Q(action="asset_updated", details__changes__has_any_keys=[
            "inventory_number", "description", "accessories", "max_loan_days",
        ]),
        reservation__isnull=True,
    ).order_by("-created_at", "-pk")


def published_changes(request):
    if not access.current_member(request):
        raise PermissionDenied
    # Never pass administrative audit objects, notes or arbitrary free text to the member view.
    return inventory_changes().values(
        "action", "created_at", "details__type_name", "details__inventory_number",
        "details__changes__status__after",
    )


def _inventory_audit_filter(scope):
    if scope is None:
        return Q(equipment_type__isnull=False) | Q(asset__isnull=False)
    covered_types = _scope_uuids(scope)
    return (
        Q(equipment_type_id__in=covered_types) | Q(asset_id__in=covered_types)
        | Q(asset__equipment_type_id__in=covered_types)
    )


def _pending_inventory_queryset(scope):
    return inventory_changes().filter(
        _inventory_audit_filter(scope), communication__isnull=True,
    ).order_by("created_at", "pk")


def pending_inventory_changes(request):
    scope = access.scopes(request, access.INVENTORY_MANAGE)
    if scope is not None and not scope:
        raise PermissionDenied
    return _pending_inventory_queryset(scope)


def audit_queryset(request, *, type_=None, asset=None, reservation=None):
    """Audit rows authorized by the same fresh object scope as their target."""
    base = EquipmentAudit.objects.select_related(
        "actor", "equipment_type", "asset", "reservation", "reservation__asset",
    )
    if reservation is not None:
        scope, member_scope = _reservation_manage_scope(request)
        allowed = Reservation.objects.filter(_reservation_scope_filter(scope), member_scope)
        return base.filter(reservation_id=reservation.pk, reservation__in=allowed)
    base = base.filter(reservation__isnull=True)
    if asset is not None:
        scope = access.scopes(request, access.INVENTORY_MANAGE)
        if not EquipmentAsset.objects.filter(asset_scope_filter(scope), pk=asset.pk).exists():
            raise PermissionDenied
        return base.filter(asset_id=asset.pk)
    if type_ is not None:
        scope = access.scopes(request, access.INVENTORY_MANAGE)
        if not EquipmentType.objects.filter(type_scope_filter(scope), pk=type_.pk).exists():
            raise PermissionDenied
        return base.filter(Q(equipment_type_id=type_.pk) | Q(asset__equipment_type_id=type_.pk))
    scope = access.scopes(request, access.INVENTORY_MANAGE)
    return base.filter(_inventory_audit_filter(scope))


def visible_notices(request):
    """Pending manual tasks: steward tasks plus member notices without active mail."""
    scope, member_scope = _reservation_manage_scope(request)
    return (
        notifications.manual_notices().select_related(
            "reservation__asset__equipment_type", "reservation__member", "decision", "extension",
        )
        .filter(reservation__in=Reservation.objects.filter(
            _reservation_scope_filter(scope), member_scope,
        ))
        .order_by("created_at", "pk")
    )


def scoped_assets_qs(scope):
    return EquipmentAsset.objects.filter(asset_scope_filter(scope))


def documented_notices(request):
    scope, member_scope = _reservation_manage_scope(request)
    return (
        EquipmentNotice.objects.select_related(
            "reservation", "reservation__asset", "reservation__member", "completed_by",
        )
        .filter(reservation__asset__in=scoped_assets_qs(scope))
        .filter(reservation__in=Reservation.objects.filter(member_scope))
        .filter(state="done")
        .order_by("-completed_at", "-pk")
    )


def _reservation_count(request, *, statuses, extension=False):
    scope = access.scopes(request, access.RESERVATION_MANAGE)
    if scope is not None and not scope:
        return 0
    member_scope = _member_scope(request)
    if extension:
        from .models import ReservationExtension

        return (
            ReservationExtension.objects.select_related("reservation")
            .filter(reservation__asset__in=scoped_assets_qs(scope))
            .filter(reservation__in=Reservation.objects.filter(member_scope))
            .filter(status="requested")
            .count()
        )
    return (
        Reservation.objects.filter(asset__in=scoped_assets_qs(scope))
        .filter(member_scope)
        .filter(status__in=statuses)
        .count()
    )


def pending_request_count(request):
    return _reservation_count(request, statuses=("requested",))


def pending_extension_count(request):
    return _reservation_count(request, statuses=(), extension=True)


def pending_notice_count(request):
    scope = access.scopes(request, access.RESERVATION_MANAGE)
    if scope is not None and not scope:
        return 0
    member_scope = _member_scope(request)
    return (
        notifications.manual_notices()
        .filter(reservation__asset__in=scoped_assets_qs(scope))
        .filter(reservation__in=Reservation.objects.filter(member_scope))
        .count()
    )


def pending_cancellation_count(request):
    scope = access.scopes(request, access.RESERVATION_MANAGE)
    if scope is not None and not scope:
        return 0
    member_scope = _member_scope(request)
    return (
        EquipmentNotice.objects.filter(state="pending", recipient_kind="steward", kind="cancellation")
        .filter(reservation__asset__in=scoped_assets_qs(scope))
        .filter(reservation__in=Reservation.objects.filter(member_scope))
        .count()
    )


def pending_counts(request):
    """Resolve fresh scopes once and return all actionable counts."""
    counts = {"requests": 0, "extensions": 0, "notices": 0, "inventory": 0}
    if not access.has_any_grant(request, access.INVENTORY_MANAGE, access.RESERVATION_MANAGE):
        return counts
    scopes = access.render_scopes(request)
    inventory_scope = scopes[access.INVENTORY_MANAGE]
    if inventory_scope is None or bool(inventory_scope):
        counts["inventory"] = _pending_inventory_queryset(inventory_scope).count()
    reservation_scope = scopes[access.RESERVATION_MANAGE]
    if reservation_scope is not None and not reservation_scope:
        return counts
    member_scope = _member_scope(request)
    assets = scoped_assets_qs(reservation_scope)
    members = Reservation.objects.filter(member_scope)
    requests = Reservation.objects.filter(asset__in=assets).filter(member_scope).filter(status="requested").count()
    extensions = (
        ReservationExtension.objects.select_related("reservation")
        .filter(reservation__asset__in=assets).filter(reservation__in=members)
        .filter(status="requested").count()
    )
    notices = (
        notifications.manual_notices()
        .filter(reservation__asset__in=assets).filter(reservation__in=members).count()
    )
    counts.update(requests=requests, extensions=extensions, notices=notices)
    return counts


def member_can_cancel(reservation):
    return reservation.status in ("requested", "confirmed") and reservation.starts_at > timezone.now()


def member_can_extend(reservation):
    return (
        reservation.status == "confirmed"
        and not reservation.has_open_extension
        and reservation.ends_at > timezone.now()
        and reservation.asset.status == "available"
        and member_loans_eligible(reservation.member, timezone.localdate())
    )
