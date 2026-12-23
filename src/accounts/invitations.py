"""Internal issuance and atomic redemption, not a public registration API."""
import hashlib
import re
import secrets
from datetime import timedelta

from django.contrib.auth.password_validation import validate_password
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from . import role_admin
from .models import Invitation, User

PENDING = "club_invitation_digest"
LIFETIME = timedelta(days=2)  # Legacy standalone demo only.
MEMBER_LIFETIME = timedelta(days=30)


class InvitationUnavailable(Exception):
    """No usable invitation; do not reveal account existence to anonymous clients."""


def token_digest(token):
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        return None
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def open_invitations():
    return Invitation.objects.filter(accepted_at__isnull=True, revoked_at__isnull=True)


@sensitive_variables("token")
@transaction.atomic
def issue(email, *, member_bound=False):
    """Trusted internal caller only; authorization belongs to the issuing service.

    The local demo command uses standalone invitations. The guarded members
    service issues bound invitations within the same transaction as the binding.
    Production issuance remains disabled.
    """
    email = User.objects.normalize_email(email)
    validate_email(email)
    from members.models import Member

    if member_bound and not role_admin.operations_enabled():
        raise InvitationUnavailable
    if not member_bound and Member.objects.filter(contact_email__iexact=email).exists():
        raise InvitationUnavailable
    # Lock prior open records before reissuing. The partial unique constraint
    # also rejects concurrent first issuance; caller must retry deliberately.
    previous = list(open_invitations().select_for_update().filter(email=email))
    if User.objects.filter(email__iexact=email).exists():
        raise InvitationUnavailable
    now = timezone.now()
    Invitation.objects.filter(pk__in=[item.pk for item in previous]).update(revoked_at=now)
    token = secrets.token_urlsafe(32)
    invitation = Invitation.objects.create(
        email=email, token_digest=token_digest(token), created_at=now, expires_at=now + (MEMBER_LIFETIME if member_bound else LIFETIME),
    )
    return invitation, token


@transaction.atomic
def revoke(invitation_id):
    return open_invitations().filter(pk=invitation_id).update(revoked_at=timezone.now()) == 1


def usable(digest, *, lock=False):
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        return None
    query = open_invitations()
    if lock:
        query = query.select_for_update()
    invitation = query.filter(token_digest=digest, expires_at__gt=timezone.now()).first()
    if invitation is None or User.objects.filter(email__iexact=invitation.email).exists():
        return None
    from members import member_invites

    if not member_invites.link_usable(invitation):
        return None
    return invitation


@sensitive_variables("password")
@transaction.atomic
def accept(digest, password):
    """Create exactly one new unprivileged user; never change an existing user."""
    from members import member_invites
    from members.models import MemberInvitation

    # Acquire the same control lock as contact/import/lifecycle writers BEFORE
    # locking a member-bound invitation. Standalone #28 tests need no role control.
    if MemberInvitation.objects.filter(invitation__token_digest=digest).exists():
        if not role_admin.operations_enabled():
            raise InvitationUnavailable
        role_admin.lock_control()
    invitation = usable(digest, lock=True)
    if invitation is None:
        raise InvitationUnavailable
    # Use Django validators even for direct callers of the redemption service.
    validate_password(password, user=User(email=invitation.email))
    try:
        # A concurrent account creation for the same email must never be
        # converted into an existing-account activation/password change.
        with transaction.atomic():
            user = User.objects.create_user(invitation.email, password=password)
            now = timezone.now()
            if now >= invitation.expires_at:
                raise InvitationUnavailable
            invitation.accepted_user = user
            invitation.accepted_at = now
            invitation.save(update_fields=["accepted_user", "accepted_at"])
            member_invites.bind_accepted(invitation, user)
    except IntegrityError:
        raise InvitationUnavailable from None
    return user


def has_verified_email(user):
    """Evidence is tied to the exact email to which the accepted link was sent."""
    if not user.pk:
        return False
    from members.models import MemberEmailChange

    latest = MemberEmailChange.objects.filter(user_id=user.pk, completed_at__isnull=False,
                                              member__user_id=user.pk).order_by("-completed_at", "-pk").first()
    if latest is not None:
        return latest.new_email == user.email
    return Invitation.objects.filter(
        accepted_user_id=user.pk, email=user.email, accepted_at__isnull=False,
    ).exists()
