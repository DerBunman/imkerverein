"""Verified, member-owned login address changes; local synthetic mode only."""
import secrets
from datetime import timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.views.decorators.debug import sensitive_variables

from accounts import invitations, mfa, role_admin
from accounts.models import RoleAdministration, User
from notifications import mail, outbox

from . import member_invites
from .models import Member, MemberChange, MemberEmailChange, MembershipApplication
from .selectors import active_member

PENDING = "club_email_change_digest"
LIFETIME = timedelta(hours=24)
UNAVAILABLE = "E-Mail-Änderung nicht verfügbar. Bitte erneut anmelden und bei Bedarf neu anfordern."


def credential_digest(user):
    return salted_hmac("imkerverein.email_change.credentials.v1",
                       f"{user.pk}:{user.email}:{user.password}:{user.mfa_epoch}", algorithm="sha256").hexdigest()


def address_digest(email):
    return salted_hmac("imkerverein.email_change.old_address.v1", email, algorithm="sha256").hexdigest()


def eligible_member(user, *, lock=False):
    if (not role_admin.operations_enabled() or not mail.transport_ready() or not user.is_active
            or user.is_staff or user.is_superuser or not user.has_usable_password()
            or RoleAdministration.objects.filter(user=user, revoked_at__isnull=True).exists()
            or not mail.address_allowed(user.email) or not invitations.has_verified_email(user)):
        return None
    qs = Member.objects.select_for_update() if lock else Member.objects
    member = qs.filter(user_id=user.pk).first()
    if (not active_member(member, timezone.localdate()) or member.contact_email != user.email
            or not member_invites.unique_address(member)):
        return None
    return member


def address_available(member, email):
    return bool(mail.address_allowed(email) and email != member.contact_email
                and not User.objects.filter(email__iexact=email).exists()
                and not Member.objects.exclude(pk=member.pk).filter(contact_email__iexact=email).exists()
                and not invitations.open_invitations().filter(email__iexact=email, expires_at__gt=timezone.now()).exists()
                and not MembershipApplication.objects.filter(email__iexact=email, decision__isnull=True).filter(
                    verified_at__isnull=False).exists())


def ready(request, user):
    return not mfa.requires_mfa(user) or mfa.verified_for(request, user, recent=True)


@sensitive_variables()
@transaction.atomic
def begin(request, email, password):
    role_admin.lock_control()
    user = mfa.current_account(request, lock=True)
    if user is None or not ready(request, user):
        raise PermissionDenied
    member = eligible_member(user, lock=True)
    if member is None:
        raise PermissionDenied
    if not user.check_password(password):
        raise ValidationError("Das aktuelle Passwort ist ungültig.")
    email = User.objects.normalize_email(email)
    if not address_available(member, email):
        raise ValidationError("Diese E-Mail-Adresse kann nicht verwendet werden.")
    now = timezone.now()
    if MemberEmailChange.objects.filter(user=user, created_at__gte=now - timedelta(days=1)).count() >= 5:
        raise ValidationError("Versandlimit erreicht. Bitte später erneut versuchen.")
    MemberEmailChange.objects.filter(user=user, completed_at__isnull=True, revoked_at__isnull=True).update(revoked_at=now)
    token = secrets.token_urlsafe(32)
    change = MemberEmailChange.objects.create(
        user=user, member=member, new_email=email, old_email_digest=address_digest(user.email),
        credential_digest=credential_digest(user), token_digest=invitations.token_digest(token),
        created_at=now, expires_at=now + LIFETIME,
    )
    outbox.enqueue_email_change(change, token=token)
    return change


def valid(change, member, user):
    return bool(change and member and change.member_id == member.pk and change.user_id == user.pk
                and change.completed_at is None and change.revoked_at is None and change.expires_at > timezone.now()
                and constant_time_compare(change.credential_digest, credential_digest(user))
                and address_available(member, change.new_email))


def pending(user, digest):
    if not digest:
        return None
    member = eligible_member(user)
    change = MemberEmailChange.objects.filter(user=user, token_digest=digest).first()
    return change if valid(change, member, user) else None


@sensitive_variables()
@transaction.atomic
def finish(request, digest, password):
    role_admin.lock_control()
    user = mfa.current_account(request, lock=True)
    if user is None or not ready(request, user):
        raise PermissionDenied
    member = eligible_member(user, lock=True)
    change = MemberEmailChange.objects.select_for_update().filter(user=user, token_digest=digest).first()
    if not valid(change, member, user):
        raise ValidationError(UNAVAILABLE)
    if not user.check_password(password):
        raise ValidationError("Das aktuelle Passwort ist ungültig.")
    now = timezone.now()
    if change.expires_at <= now:
        raise ValidationError(UNAVAILABLE)
    old_email = user.email
    try:
        with transaction.atomic():
            user.email = change.new_email
            user.save(update_fields=["email"])
            member.contact_email = change.new_email
            member.save(update_fields=["contact_email"])
            mfa.advance_epoch(user)
            member_invites.revoke_pending(member)
            change.completed_at = now
            change.save(update_fields=["completed_at"])
            outbox.enqueue_email_change(change, old_email=old_email)
            MemberChange.objects.create(member=member, actor=user, action="email_changed", details={
                "fields": ["contact_email", "email"], "change": change.pk,
            })
    except IntegrityError:
        raise ValidationError(UNAVAILABLE) from None


@sensitive_variables()
def delivery_allowed(payload):
    if not role_admin.operations_enabled() or not mail.transport_ready():
        return False
    change = MemberEmailChange.objects.filter(pk=payload["change_id"]).select_related("user", "member").first()
    if change is None:
        return False
    if payload["kind"] == "email_change_notice":
        recipients = payload["recipients"]
        return bool(change.completed_at and len(recipients) == 1
                    and mail.address_allowed(recipients[0])
                    and constant_time_compare(change.old_email_digest, address_digest(recipients[0]))
                    and not User.objects.filter(email__iexact=recipients[0]).exists()
                    and not Member.objects.exclude(pk=change.member_id).filter(contact_email__iexact=recipients[0]).exists())
    if payload["kind"] != "email_change" or payload["recipients"] != [change.new_email]:
        return False
    token = payload["context"]["path"].rstrip("/").rsplit("/", 1)[-1]
    return (constant_time_compare(change.token_digest, invitations.token_digest(token) or "")
            and valid(change, eligible_member(change.user), change.user))
