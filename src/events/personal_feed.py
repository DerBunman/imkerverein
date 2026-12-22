"""MFA-issued bearer capability limited to one read-only calendar feed."""
import hashlib
import re
import secrets
from uuid import UUID

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from accounts import mfa, policy, role_admin
from accounts.models import MFADevice
from accounts.permissions import PermissionCode
from members import colony_reminders
from members.models import Member

from . import ical, services
from .manual_delivery import _matches
from .models import CalendarFeedAudit, CalendarFeedToken, Event

TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]{43}$")


def _eligible(member, user):
    return bool(
        member and member.user_id == user.pk and role_admin.eligible_account(user)
        and mfa.has_device(user) and colony_reminders.recipient_allowed(member)
    )


def _owner(request):
    role_admin.lock_control()
    user = services._actor(request)
    if not mfa.verified_for(request, user):
        raise PermissionDenied
    member = Member.objects.select_for_update(of=("self",)).filter(user_id=user.pk).select_related("user").first()
    if not _eligible(member, user):
        raise PermissionDenied
    return user, member


@sensitive_variables()
@transaction.atomic
def issue(request, *, operation_id):
    user, member = _owner(request)
    if not isinstance(operation_id, UUID):
        raise ValidationError("Ungültige Ausstellung. Bitte die Seite neu laden.")
    if CalendarFeedAudit.objects.filter(operation_id=operation_id).exists():
        raise ValidationError("Diese Ausstellung wurde bereits verarbeitet. Bitte die Seite neu laden.")
    token = secrets.token_urlsafe(32)
    digest = hashlib.sha256(token.encode("ascii")).hexdigest()
    row = CalendarFeedToken.objects.select_for_update().filter(member=member).first()
    device_id = MFADevice.objects.filter(user=user).values_list("pk", flat=True).first()
    if device_id is None:
        raise PermissionDenied
    action = "issued" if row is None or row.digest is None else "rotated"
    if row is None:
        row = CalendarFeedToken(member=member, user=user, issued_at=timezone.now(), digest=digest)
    else:
        row.user = user
        row.digest = digest
        row.issued_at = timezone.now()
        row.revoked_at = None
    row.mfa_epoch = user.mfa_epoch
    row.mfa_device_id_at_issue = device_id
    row.revision += 1
    row.save()
    CalendarFeedAudit.objects.create(member=member, actor=user, action=action, revision=row.revision,
                                     operation_id=operation_id)
    return token


@transaction.atomic
def revoke(request):
    user, member = _owner(request)
    row = CalendarFeedToken.objects.select_for_update().filter(member=member, digest__isnull=False).first()
    if row is None:
        return
    row.digest = None
    row.revoked_at = timezone.now()
    row.revision += 1
    row.save(update_fields=["digest", "revoked_at", "revision"])
    CalendarFeedAudit.objects.create(member=member, actor=user, action="revoked", revision=row.revision)


@sensitive_variables()
def projection(token):
    """Recheck every account, membership, device and object grant on every fetch."""
    if not role_admin.operations_enabled() or not isinstance(token, str) or not TOKEN_PATTERN.fullmatch(token):
        return None
    digest = hashlib.sha256(token.encode("ascii")).hexdigest()
    row = CalendarFeedToken.objects.select_related("member__user", "user").filter(
        digest=digest, revoked_at__isnull=True,
    ).first()
    if (not row or row.member.user_id != row.user_id or row.mfa_epoch is None
            or row.mfa_epoch != row.user.mfa_epoch or row.mfa_device_id_at_issue is None):
        return None
    if not MFADevice.objects.filter(user_id=row.user_id, pk=row.mfa_device_id_at_issue).exists():
        return None
    if not _eligible(row.member, row.user):
        return None
    scopes = policy.calendar_feed_scopes(row.user)
    member_scope = scopes[PermissionCode.EVENTS_READ_MEMBER]
    board_scope = scopes[PermissionCode.EVENTS_READ_BOARD]
    member_filter = _matches(member_scope, "pk")
    board_filter = _matches(board_scope, "pk")
    allowed = Q(audience="public") | (Q(audience="member") & (member_filter | board_filter)) | (
        Q(audience="board") & board_filter
    )
    return list(Event.objects.filter(allowed, published=True).only(
        "id", "title", "starts_at", "ends_at", "cancelled",
    ).order_by("starts_at", "pk")[:ical.MAX_EVENTS + 1])
