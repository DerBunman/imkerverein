"""Bounded read projections for equipment inventory, reservations and loans (#78/#87).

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
    Loan,
    LoanEvent,
    LoanExtension,
    Reservation,
    ReservationExtension,
)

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


def _active_loan_intervals_batch(asset_ids):
    """Active loan periods without borrower data, bounded per asset in SQL."""
    intervals = Loan.objects.filter(status="active", asset_id=OuterRef("pk")).annotate(
        span=Func("issued_at", "due_at", template="ARRAY[%(expressions)s]",
                  output_field=ArrayField(DateTimeField())),
    ).values("span")[:INTERVAL_LIMIT + 1]
    return dict(EquipmentAsset.objects.filter(pk__in=asset_ids).annotate(
        blocked=ArraySubquery(intervals),
    ).values_list("pk", "blocked"))


def _merged_blocked(reservations, loans):
    entries = [(row[0], row[1], "reservation") for row in reservations or ()]
    entries.extend((row[0], row[1], "loan") for row in loans or ())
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
    asset_ids = [asset.pk for asset in assets]
    blocked = _blocked_intervals_batch(asset_ids)
    active_loans = _active_loan_intervals_batch(asset_ids)
    rows = []
    for asset in assets:
        entries, more = _merged_blocked(blocked.get(asset.pk, []), active_loans.get(asset.pk, []))
        rows.append({
            "asset": asset,
            "max_loan_days": effective_max_loan_days(asset),
            "blocked": entries,
            "more": more,
            "active_loan": bool(active_loans.get(asset.pk)),
        })
    return {**projection, "page": page, "assets": rows}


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


def own_loans(request):
    member = access.current_member(request)
    if member is None:
        raise PermissionDenied
    return (
        Loan.objects.filter(member=member)
        .select_related("asset", "asset__equipment_type")
        .annotate(
            has_open_extension=Exists(
                LoanExtension.objects.filter(loan_id=OuterRef("pk"), status="requested")
            ),
        )
        .order_by("-issued_at", "-created_at", "pk")
    )


def own_loan(request, loan_id):
    member = access.current_member(request)
    if member is None:
        raise PermissionDenied
    loan = (
        Loan.objects.select_related("asset", "asset__equipment_type", "member", "reservation")
        .annotate(
            has_open_extension=Exists(
                LoanExtension.objects.filter(loan_id=OuterRef("pk"), status="requested")
            ),
        )
        .filter(pk=loan_id, member=member).first()
    )
    if loan is None:
        raise PermissionDenied
    return loan


def member_can_extend_loan(loan, *, eligible=None):
    open_extension = getattr(loan, "has_open_extension", None)
    if open_extension is None:
        open_extension = loan.extensions.filter(status="requested").exists()
    if eligible is None:
        eligible = member_loans_eligible(loan.member, timezone.localdate())
    return (
        loan.status == "active"
        and not open_extension
        and loan.asset.status == "available"
        and eligible
    )


def loan_extension_approvable(loan, *, eligible=None):
    if eligible is None:
        eligible = member_loans_eligible(loan.member, timezone.localdate())
    return loan.status == "active" and loan.asset.status == "available" and eligible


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


def _loan_asset_scope_filter(issue_scope, return_scope):
    """Q filter for assets covered by issue OR return scope (None => global)."""
    if issue_scope is None or return_scope is None:
        return Q()
    keys = []
    for scope in (issue_scope, return_scope):
        keys.extend(_scope_uuids(scope))
    keys = list(dict.fromkeys(keys))
    if not keys:
        return Q(pk__in=[])
    return Q(pk__in=keys) | Q(equipment_type_id__in=keys)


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


def _loan_manage_scope(request):
    scopes = access.loan_scopes(request)
    issue_scope, return_scope = scopes[access.LOAN_ISSUE], scopes[access.LOAN_RETURN]
    if not ((issue_scope is None or bool(issue_scope))
            or (return_scope is None or bool(return_scope))):
        raise PermissionDenied
    return issue_scope, return_scope, _member_scope(request)


def _admin_loan_queryset(issue_scope, return_scope, member_scope):
    return (
        Loan.objects.select_related(
            "asset", "asset__equipment_type", "member", "reservation", "issued_by", "returned_by",
        )
        .filter(_loan_asset_filter(issue_scope, return_scope), member_scope)
        .annotate(
            has_open_extension=Exists(LoanExtension.objects.filter(
                loan_id=OuterRef("pk"), status="requested",
            )),
        )
    )


def admin_loans(request):
    """Steward loan worklist: managed assets for visible members, no foreign borrowers."""
    issue_scope, return_scope, member_scope = _loan_manage_scope(request)
    return _admin_loan_queryset(issue_scope, return_scope, member_scope)


def admin_loans_for_list(request):
    """Loan worklist plus fresh issue capability for the list rendering."""
    issue_scope, return_scope, member_scope = _loan_manage_scope(request)
    return (
        _admin_loan_queryset(issue_scope, return_scope, member_scope),
        issue_scope is None or bool(issue_scope),
    )


def admin_loan(request, loan_id):
    issue_scope, return_scope, member_scope = _loan_manage_scope(request)
    loan = _admin_loan_queryset(issue_scope, return_scope, member_scope).filter(pk=loan_id).first()
    if loan is None:
        raise PermissionDenied
    return loan


def admin_loan_context(request, loan_id):
    """One fresh loan plus its resolved issue/return scopes for display flags."""
    issue_scope, return_scope, member_scope = _loan_manage_scope(request)
    loan = _admin_loan_queryset(issue_scope, return_scope, member_scope).filter(pk=loan_id).first()
    if loan is None:
        raise PermissionDenied
    return loan, issue_scope, return_scope


def active_loan_summary(asset_id):
    """Non-identifying current loan state for scoped warnings (no borrower data)."""
    return (
        Loan.objects.filter(asset_id=asset_id, status="active")
        .order_by("due_at", "pk")
        .values("pk", "issued_at", "due_at")
        .first()
    )


def issue_reservations(request, *, issue_scope=None, member_scope=None):
    """Confirmed, still valid reservations for issuance within issue/member scope."""
    if issue_scope is None:
        issue_scope = access.scopes(request, access.LOAN_ISSUE)
    if issue_scope is not None and not issue_scope:
        return Reservation.objects.none()
    if member_scope is None:
        member_scope = _member_scope(request)
    already_issued = Loan.objects.filter(reservation_id=OuterRef("pk"))
    return (
        Reservation.objects.select_related("asset", "asset__equipment_type", "member")
        .filter(member_scope)
        .filter(status="confirmed", ends_at__gt=timezone.now())
        .filter(asset__in=scoped_assets_qs(issue_scope))
        .filter(~Exists(already_issued))
        .order_by("starts_at", "pk")
    )


def scoped_issue_assets(request, *, issue_scope=None):
    if issue_scope is None:
        issue_scope = access.scopes(request, access.LOAN_ISSUE)
    return (
        EquipmentAsset.objects.select_related("equipment_type")
        .filter(asset_scope_filter(issue_scope))
        .exclude(status="retired")
        .order_by("equipment_type__name", "inventory_number", "pk")
    )


def inventory_types_for_scope(scope):
    return EquipmentType.objects.filter(type_scope_filter(scope))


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
        loan__isnull=True,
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


def audit_queryset(request, *, type_=None, asset=None, reservation=None, loan=None):
    """Audit rows authorized by the same fresh object scope as their target."""
    base = EquipmentAudit.objects.select_related(
        "actor", "equipment_type", "asset", "reservation", "reservation__asset",
        "loan", "loan__asset", "loan__member",
    )
    if loan is not None:
        issue_scope, return_scope, member_scope = _loan_manage_scope(request)
        allowed = Loan.objects.filter(
            _loan_asset_filter(issue_scope, return_scope), member_scope,
        )
        return base.filter(loan_id=loan.pk, loan__in=allowed)
    if reservation is not None:
        scope, member_scope = _reservation_manage_scope(request)
        allowed = Reservation.objects.filter(_reservation_scope_filter(scope), member_scope)
        return base.filter(reservation_id=reservation.pk, reservation__in=allowed)
    # Inventory/type audit never discloses loan snapshots with borrower data.
    base = base.filter(reservation__isnull=True, loan__isnull=True)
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


def loan_events(loan):
    return LoanEvent.objects.filter(loan=loan).select_related("actor").order_by("created_at", "pk")


def _notice_scope_parts(request):
    scopes = access.render_scopes(request)
    res_scope = scopes[access.RESERVATION_MANAGE]
    reservation_allowed = Reservation.objects.none()
    if res_scope is None or bool(res_scope):
        member_scope = _member_scope(request)
        reservation_allowed = Reservation.objects.filter(_reservation_scope_filter(res_scope), member_scope)
    issue_scope, return_scope = scopes[access.LOAN_ISSUE], scopes[access.LOAN_RETURN]
    loan_allowed = Loan.objects.none()
    if ((issue_scope is None or bool(issue_scope))
            or (return_scope is None or bool(return_scope))):
        member_scope = _member_scope(request)
        loan_allowed = Loan.objects.filter(_loan_asset_filter(issue_scope, return_scope), member_scope)
    return reservation_allowed, loan_allowed


def visible_notices(request, *, art=""):
    """Pending manual tasks: scoped reservation and loan notices."""
    reservation_allowed, loan_allowed = _notice_scope_parts(request)
    base = notifications.manual_notices().select_related(
        "reservation__asset__equipment_type", "reservation__member", "decision", "extension",
        "loan__asset__equipment_type", "loan__member", "loan_extension",
    )
    if art == "leihe":
        return base.filter(loan__in=loan_allowed).order_by("created_at", "pk")
    if art == "reservierung":
        return base.filter(reservation__in=reservation_allowed).order_by("created_at", "pk")
    return base.filter(
        Q(reservation__in=reservation_allowed) | Q(loan__in=loan_allowed),
    ).order_by("created_at", "pk")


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


OLD_COUNT_KEYS = ("requests", "extensions", "notices", "inventory")
LOAN_COUNT_KEYS = ("loan_overdue", "loan_extensions", "loan_notices")


def _pending_equipment_counts(request, *, include_loans, known_grant=False, member_scopes=None):
    counts = {key: 0 for key in OLD_COUNT_KEYS}
    if include_loans:
        counts.update({key: 0 for key in LOAN_COUNT_KEYS})
    if not known_grant and not access.has_any_grant(request, *access.EQUIPMENT_CODES):
        return counts
    scopes = access.render_scopes(request)
    inventory_scope = scopes[access.INVENTORY_MANAGE]
    if inventory_scope is None or bool(inventory_scope):
        counts["inventory"] = _pending_inventory_queryset(inventory_scope).count()
    reservation_scope = scopes[access.RESERVATION_MANAGE]
    reservation_allowed = reservation_scope is None or bool(reservation_scope)
    issue_scope, return_scope = scopes[access.LOAN_ISSUE], scopes[access.LOAN_RETURN]
    loan_allowed = include_loans and (
        (issue_scope is None or bool(issue_scope))
        or (return_scope is None or bool(return_scope))
    )
    if not reservation_allowed and not loan_allowed:
        return counts
    member_scope = _member_scope(request, member_scopes)
    if reservation_allowed:
        assets = scoped_assets_qs(reservation_scope)
        members = Reservation.objects.filter(member_scope)
        counts["requests"] = (
            Reservation.objects.filter(asset__in=assets).filter(member_scope)
            .filter(status="requested").count()
        )
        counts["extensions"] = (
            ReservationExtension.objects.select_related("reservation")
            .filter(reservation__asset__in=assets).filter(reservation__in=members)
            .filter(status="requested").count()
        )
        counts["notices"] = (
            notifications.manual_notices()
            .filter(reservation__asset__in=assets).filter(reservation__in=members).count()
        )
    if loan_allowed:
        visible_loans = Loan.objects.filter(
            _loan_asset_filter(issue_scope, return_scope), member_scope,
        )
        counts["loan_overdue"] = visible_loans.filter(
            status="active", due_at__lt=timezone.now(),
        ).count()
        if issue_scope is None or bool(issue_scope):
            issue_assets = (
                EquipmentAsset.objects.all() if issue_scope is None else scoped_assets_qs(issue_scope)
            )
            counts["loan_extensions"] = (
                LoanExtension.objects.filter(
                    loan__asset__in=issue_assets,
                    loan__in=Loan.objects.filter(member_scope),
                    loan__status="active", status="requested",
                ).count()
            )
        counts["loan_notices"] = (
            notifications.manual_notices().filter(loan__in=visible_loans).count()
        )
    return counts


def pending_counts(request):
    """Resolve fresh scopes once and return the #78 actionable counts."""
    return _pending_equipment_counts(request, include_loans=False)


def equipment_pending_counts(request, *, known_grant=False, member_scopes=None):
    """All fresh equipment action counts including #87 loans."""
    return _pending_equipment_counts(
        request, include_loans=True, known_grant=known_grant, member_scopes=member_scopes,
    )


def pending_loan_counts(request):
    counts = _pending_equipment_counts(request, include_loans=True)
    return {key: counts[key] for key in LOAN_COUNT_KEYS}


def reservation_linked_loan(reservation_id):
    """Latest loan linked to a reservation, if any (used = consumed reservation)."""
    return (
        Loan.objects.filter(reservation_id=reservation_id)
        .select_related("asset", "asset__equipment_type", "member")
        .order_by("-created_at", "pk")
        .first()
    )


def member_can_cancel(reservation, *, used=None):
    if used is None:
        used = Loan.objects.filter(reservation_id=reservation.pk).exists()
    return (
        not used
        and reservation.status in ("requested", "confirmed")
        and reservation.starts_at > timezone.now()
    )


def member_can_extend(reservation, *, used=None):
    if used is None:
        used = Loan.objects.filter(reservation_id=reservation.pk).exists()
    return (
        not used
        and reservation.status == "confirmed"
        and not reservation.has_open_extension
        and reservation.ends_at > timezone.now()
        and reservation.asset.status == "available"
        and member_loans_eligible(reservation.member, timezone.localdate())
    )
