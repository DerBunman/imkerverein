"""Member transfer and loan history selectors for equipment (#87/B06)."""
from django.core.exceptions import PermissionDenied
from django.db.models import Exists, F, OuterRef, Q
from django.utils import timezone

from . import access
from .models import LoanEvent, LoanTransfer
from .selectors_common import _eligible_member_filter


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


def loan_transfers(loan):
    return (
        LoanTransfer.objects.filter(loan=loan)
        .select_related("from_member", "to_member", "reported_by", "confirmed_by", "decided_by")
        .order_by("-created_at", "pk")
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


def pending_member_transfer_count_for_user(user):
    if user is None or not getattr(user, "is_authenticated", False) or user.pk is None:
        return 0
    return _actionable_member_transfer_queryset("to_member_id").filter(
        to_member__user_id=user.pk,
    ).count()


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
