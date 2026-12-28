"""Steward equipment overview, occupancy annotations and export projections (#88)."""
from uuid import UUID

from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import (
    BooleanField,
    Case,
    CharField,
    Count,
    Exists,
    OuterRef,
    Q,
    Value,
    When,
)
from django.utils import timezone

from members import member_admin

from . import access
from .models import EquipmentAsset, Loan, Reservation
from .selectors_common import (
    PAGE_SIZE,
    _contact_for,
    _loan_asset_filter,
    _scope_uuids,
    asset_scope_filter,
    inventory_types_for_scope,
    member_scope_filter_from_scopes,
    scope_available,
    scoped_assets_qs,
)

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
