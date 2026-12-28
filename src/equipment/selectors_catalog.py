"""Member catalog and B06 transparency projections for equipment."""
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from members.models import Member, Membership, MembershipStatusPeriod

from . import access
from .eligibility import eligibility_reason
from .models import EquipmentAsset, Loan, Reservation
from .selectors_common import (
    INTERVAL_LIMIT,
    PAGE_SIZE,
    _active_loans_batch,
    _confirmed_reservation_ids_batch,
    _last_returned_loans_batch,
    _mail_href,
    _member_key,
    _merged_blocked,
    _tel_href,
    effective_max_loan_days,
)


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


def _selector_module():
    from . import selectors

    return selectors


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
    grouped = _selector_module()._reservations_by_asset(asset_ids, selected_ids, now)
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
