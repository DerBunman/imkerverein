"""Steward equipment reservations, loans, inventory, audit, notices and task counts."""
from django.core.exceptions import PermissionDenied
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from members import member_admin

from . import access, notifications
from .models import (
    EquipmentAsset,
    EquipmentAudit,
    EquipmentNotice,
    EquipmentType,
    Loan,
    LoanExtension,
    Reservation,
    ReservationExtension,
)
from .selectors_common import (
    _actionable_transfer_exists,
    _loan_asset_filter,
    _loan_manage_scope,
    _member_scope,
    _reservation_manage_scope,
    _reservation_scope_filter,
    _scope_uuids,
    asset_scope_filter,
    member_scope_filter_from_scopes,
    scope_available,
    scoped_assets_qs,
    type_scope_filter,
)
from .selectors_transfers import _open_transfer_exists

OLD_COUNT_KEYS = ("requests", "extensions", "notices", "inventory")
LOAN_COUNT_KEYS = ("loan_overdue", "loan_extensions", "loan_notices")
LOAN_TRANSFER_COUNT_KEY = "loan_transfers"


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


def _admin_loan_queryset(issue_scope, return_scope, member_scope, member_scopes):
    return (
        Loan.objects.select_related(
            "asset", "asset__equipment_type", "member", "reservation",
            "reservation__member", "issued_by", "returned_by",
        )
        .filter(_loan_asset_filter(issue_scope, return_scope), member_scope)
        .annotate(
            has_open_extension=Exists(LoanExtension.objects.filter(
                loan_id=OuterRef("pk"), status="requested",
            )),
            has_open_transfer=_open_transfer_exists(),
            has_actionable_transfer=_actionable_transfer_exists(member_scopes),
        )
    )


def admin_loans_for_list(request):
    """Loan worklist plus fresh issue capability for the list rendering."""
    issue_scope, return_scope, member_scope, member_scopes = _loan_manage_scope(request)
    return (
        _admin_loan_queryset(issue_scope, return_scope, member_scope, member_scopes),
        issue_scope is None or bool(issue_scope),
    )


def admin_loan_context(request, loan_id):
    """One fresh loan plus its resolved issue/return scopes for display flags."""
    issue_scope, return_scope, member_scope, member_scopes = _loan_manage_scope(request)
    loan = _admin_loan_queryset(
        issue_scope, return_scope, member_scope, member_scopes,
    ).filter(pk=loan_id).first()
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
        issue_scope, return_scope, member_scope, _member_scopes = _loan_manage_scope(request)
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


def _pending_equipment_counts(
        request, *, include_loans, known_grant=False, member_scopes=None, scopes=None):
    counts = {key: 0 for key in OLD_COUNT_KEYS}
    if include_loans:
        counts.update({key: 0 for key in LOAN_COUNT_KEYS})
        counts[LOAN_TRANSFER_COUNT_KEY] = 0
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
    if member_scopes is None:
        member_scopes = member_admin.scopes_many(request, member_admin.READ, member_admin.MANAGE)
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
        counts[LOAN_TRANSFER_COUNT_KEY] = visible_loans.filter(
            status="active",
        ).filter(_actionable_transfer_exists(member_scopes)).count()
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
