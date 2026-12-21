"""Bounded read projections for equipment inventory, reservations and loans (#78/#87).

Privacy invariant: member-facing projections never expose another borrower's
identity. Availability is expressed only as blocked intervals and asset status.
"""
from urllib.parse import quote
from uuid import UUID

from django.contrib.postgres.expressions import ArraySubquery
from django.contrib.postgres.fields import ArrayField
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import (
    BooleanField,
    Case,
    CharField,
    Count,
    DateTimeField,
    Exists,
    Func,
    OuterRef,
    Q,
    Value,
    When,
)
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
        .values("pk", "issued_at", "due_at", "member_id")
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


def _pending_equipment_counts(
        request, *, include_loans, known_grant=False, member_scopes=None, scopes=None):
    counts = {key: 0 for key in OLD_COUNT_KEYS}
    if include_loans:
        counts.update({key: 0 for key in LOAN_COUNT_KEYS})
    if not known_grant and not access.has_any_grant(request, *access.EQUIPMENT_CODES):
        return counts
    if scopes is None:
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


def equipment_pending_counts(request, *, known_grant=False, member_scopes=None, scopes=None):
    """All fresh equipment action counts including #87 loans."""
    return _pending_equipment_counts(
        request, include_loans=True, known_grant=known_grant, member_scopes=member_scopes,
        scopes=scopes,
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


# --- Steward overview (#88) ---------------------------------------------------

OVERVIEW_STATUSES = ("available", "reserved", "loaned", "overdue", "maintenance", "retired")
OVERVIEW_UNKNOWN_STATUS = "unclear"
OVERVIEW_FILTER_STATUSES = (*OVERVIEW_STATUSES, OVERVIEW_UNKNOWN_STATUS)
OVERVIEW_STATUS_LABELS = {
    "available": "Verfügbar",
    "reserved": "Reserviert",
    "loaned": "Verliehen",
    "overdue": "Überfällig",
    "maintenance": "Wartung/defekt",
    "retired": "Ausgemustert",
    OVERVIEW_UNKNOWN_STATUS: "Belegung nicht sichtbar",
}
OCCUPANCY_STATUS_LABELS = {
    "available": "Frei",
    "reserved": "Reserviert",
    "loaned": "Verliehen",
    "overdue": "Überfällig",
    OVERVIEW_UNKNOWN_STATUS: "Belegung nicht sichtbar",
}
RETURNS_PAGE_SIZE = 10


def scope_available(scope):
    return scope is None or bool(scope)


def _union_asset_scope(scopes):
    values = [
        scopes[access.INVENTORY_MANAGE], scopes[access.RESERVATION_MANAGE],
        scopes[access.LOAN_ISSUE], scopes[access.LOAN_RETURN],
    ]
    if any(value is None for value in values):
        return None
    keys = set()
    for value in values:
        for key in value:
            try:
                keys.add(str(UUID(key)))
            except (ValueError, TypeError, AttributeError):
                continue
    return frozenset(keys)


def _reservation_scope_filter_for_assets(scope):
    if scope is None:
        return Q()
    if not scope:
        return Q(pk__in=[])
    return Q(asset__in=scoped_assets_qs(scope))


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


def _overview_returns(request, context):
    if not context["allow"]:
        return Paginator(Loan.objects.none(), RETURNS_PAGE_SIZE).get_page(1), []
    loan_scope_q = context["loan_scope_q"]
    member_filter = context["member_filter"]
    member_global = context["member_global"]
    member_keys = context["member_keys"]
    search = context["search"]
    now = context["now"]
    returns = Loan.objects.select_related(
        "asset", "asset__equipment_type", "member",
    ).filter(loan_scope_q, member_filter, status="active")
    if search:
        returns = returns.filter(
            Q(asset__equipment_type__name__icontains=search)
            | Q(asset__inventory_number__icontains=search)
            | Q(member__given_names__icontains=search)
            | Q(member__family_name__icontains=search)
            | Q(member__organization_name__icontains=search),
        )
    page = Paginator(returns.order_by("due_at", "pk"), RETURNS_PAGE_SIZE).get_page(
        request.GET.get("returns_page"),
    )
    rows = []
    for loan in page:
        visible = member_global or str(loan.member_id) in member_keys
        rows.append({
            "loan": loan,
            "member_visible": visible,
            "member_name": loan.member.display_name if visible else "",
            "contact": _contact_for(loan.member) if visible else {},
            "overdue": loan.due_at < now,
        })
    return page, rows


def overview_search_filter(search, scopes, *, can_inventory):
    query = Q(equipment_type__name__icontains=search) | Q(inventory_number__icontains=search)
    if can_inventory:
        query |= Q(description__icontains=search) & asset_scope_filter(
            scopes[access.INVENTORY_MANAGE],
        )
    return query


def _loan_asset_coverage_filter(scopes):
    issue_scope = scopes[access.LOAN_ISSUE]
    return_scope = scopes[access.LOAN_RETURN]
    if issue_scope is None or return_scope is None:
        return Q()
    combined = frozenset(issue_scope) | frozenset(return_scope)
    return asset_scope_filter(combined)


def _reservation_asset_coverage_filter(scopes):
    return asset_scope_filter(scopes[access.RESERVATION_MANAGE])


def _overview_annotated_assets(scopes, base_assets, now):
    can_loans = (
        scope_available(scopes[access.LOAN_ISSUE])
        or scope_available(scopes[access.LOAN_RETURN])
    )
    can_reservations = scope_available(scopes[access.RESERVATION_MANAGE])
    loan_scope_q = (
        _loan_asset_filter(scopes[access.LOAN_ISSUE], scopes[access.LOAN_RETURN])
        if can_loans else Q(pk__in=[])
    )
    active_loan = Loan.objects.filter(
        loan_scope_q, asset_id=OuterRef("pk"), status="active",
    )
    overdue_loan = Loan.objects.filter(
        loan_scope_q, asset_id=OuterRef("pk"), status="active", due_at__lt=now,
    )
    reservation_scope_q = _reservation_scope_filter_for_assets(
        scopes[access.RESERVATION_MANAGE],
    ) if can_reservations else Q(pk__in=[])
    future_reservation = Reservation.objects.filter(
        reservation_scope_q, asset_id=OuterRef("pk"),
        status="confirmed", ends_at__gt=now,
    )
    loan_cover = (
        _loan_asset_coverage_filter(scopes) if can_loans else Q(pk__in=[])
    )
    reservation_cover = (
        _reservation_asset_coverage_filter(scopes)
        if can_reservations else Q(pk__in=[])
    )

    def coverage_expression(filter_q):
        if not filter_q.children:
            return Value(True, output_field=BooleanField())
        return Case(
            When(filter_q, then=Value(True)),
            default=Value(False), output_field=BooleanField(),
        )

    return base_assets.annotate(
        has_active_loan=Exists(active_loan),
        has_overdue_loan=Exists(overdue_loan),
        has_future_reservation=Exists(future_reservation),
        loan_assessable=coverage_expression(loan_cover),
        reservation_assessable=coverage_expression(reservation_cover),
    ).annotate(overview_status=Case(
        When(status="retired", then=Value("retired")),
        When(status="maintenance", then=Value("maintenance")),
        When(has_overdue_loan=True, loan_assessable=True, then=Value("overdue")),
        When(has_active_loan=True, loan_assessable=True, then=Value("loaned")),
        When(has_future_reservation=True, reservation_assessable=True,
             then=Value("reserved")),
        When(loan_assessable=True, reservation_assessable=True, then=Value("available")),
        default=Value(OVERVIEW_UNKNOWN_STATUS),
        output_field=CharField(),
    ))


def overview_occupancy_status(asset):
    if asset.loan_assessable and asset.has_overdue_loan:
        return "overdue"
    if asset.loan_assessable and asset.has_active_loan:
        return "loaned"
    if asset.reservation_assessable and asset.has_future_reservation:
        return "reserved"
    if asset.loan_assessable and asset.reservation_assessable:
        return "available"
    return OVERVIEW_UNKNOWN_STATUS


def annotate_search_assets(scopes, base_assets, *, member_view=False, now=None):
    """Annotate search rows with scoped, anonymized occupancy flags.

    Members with an active binding use the existing member catalog visibility
    (all active loans and future confirmed reservations, no borrower identity).
    Administrative rows reuse the steward overview's crossed-scope assessment:
    missing loan or reservation scope never becomes "available".
    """
    now = now or timezone.now()
    if not member_view:
        return _overview_annotated_assets(scopes, base_assets, now)
    active_loan = Loan.objects.filter(asset_id=OuterRef("pk"), status="active")
    overdue_loan = Loan.objects.filter(
        asset_id=OuterRef("pk"), status="active", due_at__lt=now,
    )
    future_reservation = Reservation.objects.filter(
        asset_id=OuterRef("pk"), status="confirmed", ends_at__gt=now,
    )
    return base_assets.annotate(
        has_active_loan=Exists(active_loan),
        has_overdue_loan=Exists(overdue_loan),
        has_future_reservation=Exists(future_reservation),
        loan_assessable=Value(True, output_field=BooleanField()),
        reservation_assessable=Value(True, output_field=BooleanField()),
    )


def admin_inventory_export_assets(request):
    """Inventory export rows using the same anonymized overview classification."""
    scopes = access.render_scopes(request)
    if not scope_available(scopes[access.INVENTORY_MANAGE]):
        raise PermissionDenied
    base_assets = EquipmentAsset.objects.select_related("equipment_type").filter(
        asset_scope_filter(scopes[access.INVENTORY_MANAGE]),
    )
    return _overview_annotated_assets(scopes, base_assets, timezone.now()), scopes


def _overview_base_assets(scope):
    base_assets = EquipmentAsset.objects.select_related("equipment_type")
    if scope is not None:
        base_assets = base_assets.filter(asset_scope_filter(scope))
    return base_assets


def _overview_metric_counts(annotated):
    metric_counts = {key: 0 for key in OVERVIEW_FILTER_STATUSES}
    for row in annotated.values("overview_status").annotate(total=Count("pk")):
        if row["overview_status"] in metric_counts:
            metric_counts[row["overview_status"]] = row["total"]
    return metric_counts


def overview_status_counts(scopes, *, now=None):
    """Scope-filtered status metrics using the Gerätewart overview classification."""
    can_inventory = scope_available(scopes[access.INVENTORY_MANAGE])
    can_reservations = scope_available(scopes[access.RESERVATION_MANAGE])
    can_issue = scope_available(scopes[access.LOAN_ISSUE])
    can_return = scope_available(scopes[access.LOAN_RETURN])
    if not (can_inventory or can_reservations or can_issue or can_return):
        raise PermissionDenied
    now = now or timezone.now()
    asset_scope = _union_asset_scope(scopes)
    annotated = _overview_annotated_assets(
        scopes, _overview_base_assets(asset_scope), now,
    )
    return _overview_metric_counts(annotated), {
        "can_inventory": can_inventory,
        "can_reservations": can_reservations,
        "can_issue": can_issue,
        "can_return": can_return,
        "can_loans": can_issue or can_return,
    }


def admin_overview(request, *, search="", status=""):
    """Bounded, scope-filtered Gerätewart overview for /verwaltung/geraete/.

    Metrics and rows only use assets inside the actor's current equipment
    object scopes. Occupancy is derived from resource scopes without borrower
    identity (anonymized); missing occupancy scopes yield an explicit
    non-assessable status instead of "available". Borrower contact data is
    only projected for fresh member object scope and only as mailto/tel
    drafts; never auto-sent.
    """
    scopes = access.render_scopes(request)
    can_inventory = scope_available(scopes[access.INVENTORY_MANAGE])
    can_reservations = scope_available(scopes[access.RESERVATION_MANAGE])
    can_issue = scope_available(scopes[access.LOAN_ISSUE])
    can_return = scope_available(scopes[access.LOAN_RETURN])
    can_loans = can_issue or can_return
    if not (can_inventory or can_reservations or can_loans):
        raise PermissionDenied
    member_scopes = member_admin.scopes_many(request, member_admin.READ, member_admin.MANAGE)
    read_scope = member_scopes[member_admin.READ]
    manage_scope = member_scopes[member_admin.MANAGE]
    member_filter = member_scope_filter_from_scopes(member_scopes)
    member_global = read_scope is None or manage_scope is None
    member_keys = set() if member_global else {
        str(key) for key in _scope_uuids(read_scope) + _scope_uuids(manage_scope)
    }
    member_scope_available = member_global or bool(member_keys)
    now = timezone.now()
    asset_scope = _union_asset_scope(scopes)
    annotated = _overview_annotated_assets(
        scopes, _overview_base_assets(asset_scope), now,
    )
    metric_counts = _overview_metric_counts(annotated)
    filtered = annotated
    if status in OVERVIEW_FILTER_STATUSES:
        filtered = filtered.filter(overview_status=status)
    else:
        status = ""
    if search:
        filtered = filtered.filter(
            overview_search_filter(search, scopes, can_inventory=can_inventory),
        )
    asset_page = Paginator(
        filtered.order_by("equipment_type__name", "inventory_number", "pk"), PAGE_SIZE,
    ).get_page(request.GET.get("page"))
    inventory_scope = scopes[access.INVENTORY_MANAGE]
    asset_rows = [
        {
            "asset": asset,
            "status": asset.overview_status,
            "status_label": OVERVIEW_STATUS_LABELS[asset.overview_status],
            "can_inventory": can_inventory and access.covers_asset(inventory_scope, asset),
        }
        for asset in asset_page
    ]
    loan_scope_q = (
        _loan_asset_filter(scopes[access.LOAN_ISSUE], scopes[access.LOAN_RETURN])
        if can_loans else Q(pk__in=[])
    )
    returns_page, return_rows = _overview_returns(request, {
        "loan_scope_q": loan_scope_q, "member_filter": member_filter,
        "member_global": member_global, "member_keys": member_keys,
        "allow": can_loans and member_scope_available, "search": search, "now": now,
    })
    can_export_inventory = can_inventory
    can_export_loans = can_loans and member_scope_available
    can_configure_reminders = any(value is None for value in scopes.values())
    return {
        "metrics": metric_counts,
        "asset_rows": asset_rows,
        "asset_page": asset_page,
        "status": status,
        "search": search,
        "returns_page": returns_page,
        "return_rows": return_rows,
        "returns_restricted": can_loans and not member_scope_available,
        "can_inventory": can_inventory,
        "can_reservations": can_reservations,
        "can_issue": can_issue,
        "can_return": can_return,
        "can_loans": can_loans,
        "can_create_type": scopes[access.INVENTORY_MANAGE] is None,
        "can_create_asset": can_inventory and inventory_types_for_scope(
            scopes[access.INVENTORY_MANAGE],
        ).exists(),
        "can_export_inventory": can_export_inventory,
        "can_export_loans": can_export_loans,
        "can_configure_reminders": can_configure_reminders,
    }

def admin_loans_export(request):
    """Fresh loan + member scope projection for scoped CSV exports."""
    scopes = access.loan_scopes(request)
    issue_scope, return_scope = scopes[access.LOAN_ISSUE], scopes[access.LOAN_RETURN]
    if not (scope_available(issue_scope) or scope_available(return_scope)):
        raise PermissionDenied
    member_scopes = member_admin.scopes_many(request, member_admin.READ, member_admin.MANAGE)
    if not any(value is None or bool(value) for value in member_scopes.values()):
        raise PermissionDenied
    member_filter = member_scope_filter_from_scopes(member_scopes)
    return (
        Loan.objects.select_related("asset", "asset__equipment_type", "member", "reservation")
        .filter(_loan_asset_filter(issue_scope, return_scope), member_filter)
    )
