"""Member self-service reservation, loan and eligibility selectors for equipment."""
from django.core.exceptions import PermissionDenied
from django.db.models import BooleanField, Case, Exists, OuterRef, Q, Value, When
from django.utils import timezone

from . import access
from .eligibility import member_loans_eligible
from .models import Loan, LoanExtension, Reservation, ReservationExtension
from .selectors_common import _eligible_member_filter
from .selectors_transfers import _member_loan_filter, _open_transfer_exists, member_loan_role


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
