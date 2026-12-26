"""Bounded read projections for equipment inventory, reservations and loans (#78/#87).

B06 transparency: active bound members see confirmed reservations and the
current/last borrower including address, locality and contact data in the
member catalog and asset detail. Otherwise scoped administrative views keep
their member object scopes; no birth dates, member numbers, bank data or login
metadata are projected.
"""
from urllib.parse import quote
from uuid import UUID

from django.contrib.postgres.expressions import ArraySubquery
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import (
    BooleanField,
    Case,
    CharField,
    Count,
    Exists,
    F,
    OuterRef,
    Q,
    Value,
    When,
)
from django.db.models.functions import Cast
from django.utils import timezone

from members import member_admin
from members.models import Member, Membership, MembershipStatusPeriod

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
    LoanTransfer,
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
              "description", "accessories", "public_location", "status", "max_loan_days")
        .order_by("equipment_type__name", "inventory_number", "pk")
    )


def _reservations_by_asset(asset_ids, reservation_ids, now):
    """Load selected confirmed reservations with member in one stable query."""
    wanted = {
        parsed for keys in reservation_ids.values() for parsed in
        (_member_key(key) for key in keys or ()) if parsed is not None
    }
    grouped = {asset_id: [] for asset_id in asset_ids}
    if not wanted:
        return grouped
    reservations = (
        Reservation.objects.filter(
            pk__in=wanted, asset_id__in=asset_ids, status="confirmed", ends_at__gt=now,
        )
        .select_related("member").order_by("asset_id", "starts_at", "pk")
    )
    for reservation in reservations:
        grouped[reservation.asset_id].append(reservation)
    return grouped


def _catalog_reservations(reservation_ids, loaded):
    """Keep the SQL-selected ids and order; no positional list pairing."""
    results = []
    for key in reservation_ids or ():
        parsed = _member_key(key)
        if parsed is None:
            continue
        reservation = loaded.get(parsed)
        if reservation is not None:
            results.append(reservation)
    return results


def catalog_projection(request):
    """Member catalog with status, occupancy and B06 borrower transparency."""
    projection = catalog_access(request)
    page = Paginator(catalog_assets(), PAGE_SIZE).get_page(request.GET.get("page"))
    assets = list(page)
    asset_ids = [asset.pk for asset in assets]
    now = timezone.now()
    day = timezone.localdate()
    selected_ids = _confirmed_reservation_ids_batch(asset_ids, now)
    grouped = _reservations_by_asset(asset_ids, selected_ids, now)
    active_loans = _active_loans_batch(asset_ids)
    last_loans = _last_returned_loans_batch(asset_ids)
    member_ids = set()
    for asset_id in asset_ids:
        member_ids.update(row.member_id for row in grouped[asset_id])
    member_ids.update(loan.member_id for loan in active_loans.values())
    member_ids.update(loan.member_id for loan in last_loans.values())
    members = _transparency_members(member_ids, day)
    active_ids = {member_id for member_id, member in members.items() if _member_active(member)}
    rows = []
    for asset in assets:
        loaded = {reservation.pk: reservation for reservation in grouped[asset.pk]}
        selected = _catalog_reservations(selected_ids.get(asset.pk), loaded)
        display_reservations = selected[:INTERVAL_LIMIT]
        more_reservations = len(selected) > INTERVAL_LIMIT or len(
            selected_ids.get(asset.pk) or (),
        ) > INTERVAL_LIMIT
        reservations = []
        for reservation in display_reservations:
            member = members.get(reservation.member_id)
            reservations.append({
                "starts_at": reservation.starts_at,
                "ends_at": reservation.ends_at,
                "member": _public_contact(
                    member, allow_contact=reservation.member_id in active_ids,
                ),
            })
        active_loan = active_loans.get(asset.pk)
        reservation_spans = [
            (reservation.starts_at, reservation.ends_at, "reservation")
            for reservation in display_reservations
        ]
        loan_spans = []
        if active_loan is not None:
            loan_spans.append((active_loan.issued_at, active_loan.due_at, "loan"))
        entries, merged_more = _merged_blocked(reservation_spans, loan_spans)
        last_loan = last_loans.get(asset.pk)
        last_visible = (
            None if active_loan is not None or last_loan is None
            or last_loan.member_id not in active_ids
            else _loan_transparency(last_loan, active_ids)
        )
        rows.append({
            "asset": asset,
            "max_loan_days": effective_max_loan_days(asset),
            "public_location": (asset.public_location or "").strip(),
            "blocked": entries,
            "more": more_reservations or merged_more,
            "active_loan": bool(active_loan),
            "reservations": reservations,
            "current_loan": _loan_transparency(active_loan, active_ids),
            "last_borrower": last_visible,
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


def _open_transfer_exists(member=None):
    queryset = LoanTransfer.objects.filter(
        loan_id=OuterRef("pk"), status__in=("pending", "accepted"),
    )
    if member is not None:
        queryset = queryset.filter(Q(from_member=member) | Q(to_member=member))
    return Exists(queryset)


def _member_loan_filter(member):
    former_ids = LoanTransfer.objects.filter(
        from_member=member, status="approved",
    ).values("loan_id")
    return Q(member=member) | Q(pk__in=former_ids)


def member_loan_role(loan, member):
    if loan.member_id == member.pk:
        return "current"
    if LoanTransfer.objects.filter(
        loan_id=loan.pk, from_member=member, status="approved",
    ).exists():
        return "former"
    return None


def own_loans(request):
    member = access.current_member(request)
    if member is None:
        raise PermissionDenied
    return (
        Loan.objects.filter(_member_loan_filter(member))
        .select_related("asset", "asset__equipment_type")
        .annotate(
            has_open_extension=Exists(
                LoanExtension.objects.filter(loan_id=OuterRef("pk"), status="requested")
            ),
            has_open_transfer=_open_transfer_exists(member),
            former_borrower=Case(
                When(member_id=member.pk, then=Value(False)),
                default=Value(True), output_field=BooleanField(),
            ),
        )
        .distinct()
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
            has_open_transfer=_open_transfer_exists(member),
        )
        .filter(pk=loan_id).first()
    )
    if loan is None or member_loan_role(loan, member) is None:
        raise PermissionDenied
    return loan


def loan_transfers(loan):
    return (
        LoanTransfer.objects.filter(loan=loan)
        .select_related("from_member", "to_member", "reported_by", "confirmed_by", "decided_by")
        .order_by("-created_at", "pk")
    )


def loan_transfers_for_member(loan, member):
    return loan_transfers(loan).filter(
        Q(from_member=member) | Q(to_member=member),
    )


def open_loan_transfer(loan):
    return (
        LoanTransfer.objects.filter(loan=loan, status__in=("pending", "accepted"))
        .select_related("from_member", "to_member", "reported_by")
        .order_by("-created_at", "pk").first()
    )


def _actionable_member_transfer_queryset(member_ref):
    day = timezone.localdate()
    active_membership, active_status = _eligible_member_filter(
        day, member_ref=member_ref,
    )
    return (
        LoanTransfer.objects.filter(
            status="pending", loan__status="active",
            loan__member_id=F("from_member_id"),
            due_at=F("loan__due_at"),
            to_member__archived_at__isnull=True,
            to_member__rights_suspended=False,
        )
        .filter(active_membership).filter(active_status)
    )


def pending_member_transfer_count(member):
    if member is None:
        return 0
    return _actionable_member_transfer_queryset("to_member_id").filter(
        to_member=member,
    ).count()


def pending_member_transfer_count_for_user(user):
    if user is None or not getattr(user, "is_authenticated", False) or user.pk is None:
        return 0
    return _actionable_member_transfer_queryset("to_member_id").filter(
        to_member__user_id=user.pk,
    ).count()


def open_loan_transfer_for_member(loan, member):
    return (
        LoanTransfer.objects.filter(loan=loan, status__in=("pending", "accepted"))
        .filter(Q(from_member=member) | Q(to_member=member))
        .select_related("from_member", "to_member", "reported_by")
        .order_by("-created_at", "pk").first()
    )


def loan_events_for_member(loan, member, original_member_id=None):
    """Events visible to a participating member within their responsibility."""
    return loan_events(loan, member=member, original_member_id=original_member_id)


def loan_original_borrower_id(loan):
    first = (
        LoanTransfer.objects.filter(loan=loan).order_by("created_at", "pk")
        .values_list("from_member_id", flat=True).first()
    )
    return first or loan.member_id


def loan_approved_transfers(loan):
    return list(
        LoanTransfer.objects.filter(loan=loan, status="approved")
        .order_by("decided_at", "created_at", "pk"),
    )


def member_responsibility_intervals(loan, member, approved_transfers=None):
    """Chronological non-overlapping responsibility intervals for one member."""
    if approved_transfers is None:
        approved_transfers = loan_approved_transfers(loan)
    current_member_id = (
        approved_transfers[0].from_member_id if approved_transfers else loan.member_id
    )
    start = loan.issued_at
    intervals = []
    for transfer in approved_transfers:
        boundary = transfer.decided_at
        if boundary is None:
            continue
        if current_member_id == member.pk:
            intervals.append((start, boundary))
        current_member_id = transfer.to_member_id
        start = boundary
    if current_member_id == member.pk:
        intervals.append((start, None))
    return intervals


def member_responsibility_window(loan, member, transfers=None):
    """Latest (preferably still open) responsibility interval for compatibility."""
    approved = (
        [transfer for transfer in transfers if transfer.status == "approved"]
        if transfers is not None else None
    )
    intervals = member_responsibility_intervals(loan, member, approved)
    if not intervals:
        return (None, None)
    for start, end in intervals:
        if end is None:
            return (start, end)
    return intervals[-1]


def member_loan_extensions(loan, member, approved_transfers=None):
    intervals = member_responsibility_intervals(loan, member, approved_transfers)
    queryset = loan.extensions.order_by("-created_at", "pk")
    if not intervals:
        return queryset.none()
    condition = Q(pk__in=[])
    for start, end in intervals:
        window = Q(created_at__gte=start)
        if end is not None:
            window &= Q(created_at__lt=end)
        condition |= window
    return queryset.filter(condition)


def incoming_transfers(request):
    member = access.current_member(request)
    if member is None:
        raise PermissionDenied
    return (
        LoanTransfer.objects.filter(to_member=member, status__in=("pending", "accepted"))
        .select_related(
            "loan", "loan__asset", "loan__asset__equipment_type", "from_member", "to_member",
        )
        .order_by("status", "created_at", "pk")
    )


def member_transfer(request, transfer_id):
    member = access.current_member(request)
    if member is None:
        raise PermissionDenied
    transfer = (
        LoanTransfer.objects.select_related(
            "loan", "loan__asset", "loan__asset__equipment_type", "from_member", "to_member",
        )
        .filter(pk=transfer_id, to_member=member, status__in=("pending", "accepted"))
        .first()
    )
    if transfer is None:
        raise PermissionDenied
    return transfer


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


def eligible_transfer_targets(queryset, *, exclude_member, search="", limit=20):
    """Bounded active, loan-eligible target members for transfer forms."""
    if not search:
        return []
    day = timezone.localdate()
    active_membership, active_status = _eligible_member_filter(day)
    search_filter = (
        Q(given_names__icontains=search)
        | Q(family_name__icontains=search)
        | Q(organization_name__icontains=search)
    )
    queryset = (
        queryset.exclude(pk=exclude_member.pk)
        .filter(archived_at__isnull=True, rights_suspended=False)
        .filter(search_filter).filter(active_membership).filter(active_status)
    )
    return list(queryset.order_by("family_name", "given_names", "pk")[:limit])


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


def admin_loans(request):
    """Steward loan worklist: managed assets for visible members, no foreign borrowers."""
    issue_scope, return_scope, member_scope, member_scopes = _loan_manage_scope(request)
    return _admin_loan_queryset(issue_scope, return_scope, member_scope, member_scopes)


def admin_loans_for_list(request):
    """Loan worklist plus fresh issue capability for the list rendering."""
    issue_scope, return_scope, member_scope, member_scopes = _loan_manage_scope(request)
    return (
        _admin_loan_queryset(issue_scope, return_scope, member_scope, member_scopes),
        issue_scope is None or bool(issue_scope),
    )


def admin_loan(request, loan_id):
    issue_scope, return_scope, member_scope, member_scopes = _loan_manage_scope(request)
    loan = _admin_loan_queryset(
        issue_scope, return_scope, member_scope, member_scopes,
    ).filter(pk=loan_id).first()
    if loan is None:
        raise PermissionDenied
    return loan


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


def loan_events(loan, member=None, original_member_id=None):
    queryset = (
        LoanEvent.objects.filter(loan=loan).select_related("actor").order_by("created_at", "pk")
    )
    if member is None:
        return queryset
    viewer = str(member.pk)
    if original_member_id is None:
        first_transfer = (
            loan.transfers.order_by("created_at", "pk")
            .values_list("from_member_id", flat=True).first()
        )
        original_member_id = first_transfer or loan.member_id
    transfers = Q(action__startswith="transfer_")
    other_actions = ~Q(action__startswith="transfer_")
    transfer_filter = transfers & (
        Q(details__from_member_id=viewer) | Q(details__to_member_id=viewer)
    )
    member_filter = other_actions & Q(details__member_id=viewer)
    if original_member_id == member.pk:
        member_filter |= other_actions & Q(details__member_id__isnull=True)
    return queryset.filter(transfer_filter | member_filter)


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
LOAN_TRANSFER_COUNT_KEY = "loan_transfers"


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


def _member_key(value):
    try:
        return UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


def _transparency_members(member_ids, day=None):
    """Batch contact projection with a single bounded active-member check."""
    if not member_ids:
        return {}
    day = day or timezone.localdate()
    effective = Q(valid_until__isnull=True) | Q(valid_until__gt=day)
    has_membership = Exists(
        Membership.objects.filter(
            member_id=OuterRef("pk"), valid_from__lte=day,
        ).filter(effective)
    )
    has_active_status = Exists(
        MembershipStatusPeriod.objects.filter(
            member_id=OuterRef("pk"), status="active", valid_from__lte=day,
        ).filter(effective)
    )
    return {
        member.pk: member
        for member in Member.objects.filter(pk__in=member_ids).only(
            "id", "given_names", "family_name", "organization_name", "person_kind",
            "street", "postal_code", "locality", "phone", "mobile", "contact_email",
            "archived_at",
        ).annotate(
            transparency_has_membership=has_membership,
            transparency_has_active_status=has_active_status,
        )
    }


def _member_active(member):
    return bool(
        member is not None and member.archived_at is None
        and getattr(member, "transparency_has_membership", False)
        and getattr(member, "transparency_has_active_status", False)
    )


def _public_contact(member, *, allow_contact=True):
    """B06 allowed contact projection; never birth data, number or login metadata."""
    if member is None:
        return None
    if not allow_contact:
        return {
            "name": member.display_name,
            "street": "", "postal_code": "", "locality": "",
            "phone": "", "phone_href": "", "mobile": "", "mobile_href": "",
            "email": "", "email_href": "", "contact_restricted": True,
        }
    return {
        "name": member.display_name,
        "street": member.street.strip(),
        "postal_code": member.postal_code.strip(),
        "locality": member.locality.strip(),
        "phone": member.phone.strip(),
        "phone_href": _tel_href(member.phone),
        "mobile": member.mobile.strip(),
        "mobile_href": _tel_href(member.mobile),
        "email": member.contact_email.strip(),
        "email_href": _mail_href(member.contact_email),
        "contact_restricted": False,
    }


def _loan_transparency(loan, active_ids):
    if loan is None:
        return None
    return {
        "member": _public_contact(
            loan.member, allow_contact=loan.member_id in active_ids,
        ),
        "issued_at": loan.issued_at,
        "due_at": loan.due_at,
        "returned_at": loan.returned_at,
    }


def asset_confirmed_reservations(asset):
    return (
        Reservation.objects.filter(asset=asset, status="confirmed")
        .select_related("member").order_by("starts_at", "pk")
    )


def asset_transparency(asset, *, reservations=None):
    """B06 detail projection: confirmed reservations and current/last borrower.

    ``reservations`` may be a paginated slice of
    :func:`asset_confirmed_reservations`; the member contact is loaded with the
    reservation row in one stable query, never paired positionally with spans.
    """
    day = timezone.localdate()
    now = timezone.now()
    loaded_reservations = (
        list(reservations) if reservations is not None
        else list(asset_confirmed_reservations(asset))
    )
    active = (
        Loan.objects.filter(asset=asset, status="active")
        .select_related("member").order_by("due_at", "pk").first()
    )
    last = None
    if active is None:
        last = (
            Loan.objects.filter(asset=asset, status="returned")
            .select_related("member")
            .order_by("-returned_at", "-created_at", "-pk").first()
        )
    member_ids = {reservation.member_id for reservation in loaded_reservations}
    for loan in (active, last):
        if loan is not None:
            member_ids.add(loan.member_id)
    members = _transparency_members(member_ids, day)
    active_ids = {member_id for member_id, member in members.items() if _member_active(member)}
    reservation_details = [
        {
            "starts_at": reservation.starts_at,
            "ends_at": reservation.ends_at,
            "member": _public_contact(
                reservation.member,
                allow_contact=(
                    reservation.member_id in active_ids and reservation.ends_at > now
                ),
            ),
        }
        for reservation in loaded_reservations
    ]
    last_visible = (
        _loan_transparency(last, active_ids)
        if last is not None and last.member_id in active_ids
        else None
    )
    return {
        "reservation_details": reservation_details,
        "current_loan": _loan_transparency(active, active_ids),
        "last_borrower": last_visible,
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
