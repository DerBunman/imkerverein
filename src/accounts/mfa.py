"""TOTP, encrypted credential storage and session-bound verification."""
import base64
import hashlib
import re
import secrets

import pyotp
from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings
from django.contrib.auth import HASH_SESSION_KEY, update_session_auth_hash
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from . import read_snapshot
from .models import DirectPermissionGrant, MFADevice, MFARecoveryCode, RoleAssignment, User
from .permissions import CATALOG

MARKER = "club_mfa_verified"
PENDING = "club_mfa_pending"
LOGIN_PENDING = "club_login_pending"
ENROLLMENT_SECONDS = 600
RECENT_SECONDS = 1800
PRIVILEGED = tuple(code for code, rule in CATALOG.items() if rule.privileged)


def cipher():
    keys = [settings.SECRET_KEY, *settings.SECRET_KEY_FALLBACKS]
    return MultiFernet([
        Fernet(base64.urlsafe_b64encode(
            salted_hmac("imkerverein.mfa.fernet.v1", "totp", secret=key, algorithm="sha256").digest()
        ))
        for key in keys
    ])


def encrypt_seed(user, seed):
    return cipher().encrypt(f"{user.pk}:{seed}".encode()).decode()


def decrypt_seed(user, token, *, ttl=None):
    raw = cipher().decrypt(token.encode(), ttl=ttl).decode()
    owner, seed = raw.split(":", 1)
    if owner != str(user.pk) or not re.fullmatch(r"[A-Z2-7]{32}", seed):
        raise InvalidToken
    return seed


def current_account(request, *, lock=False):
    if not lock:
        cached_user = read_snapshot.current_user(request)
        if cached_user is not None:
            return cached_user
    if not request.user.is_authenticated:
        return None
    # Lock the account row without blocking foreign-key KEY SHARE inserts from
    # concurrent finance transactions that lock members before referencing the
    # acting account. FOR NO KEY UPDATE still serializes password/MFA/grant changes.
    qs = User.objects.select_for_update(no_key=True) if lock else User.objects
    user = qs.filter(pk=request.user.pk, is_active=True).first()
    if user is None or not constant_time_compare(
        request.session.get(HASH_SESSION_KEY, ""), user.get_session_auth_hash()
    ):
        return None
    from members.selectors import account_login_allowed

    return user if account_login_allowed(user) else None


def has_device(user):
    return read_snapshot.cached(
        user, "has_device", lambda: MFADevice.objects.filter(user_id=user.pk).exists(),
    )


def requires_mfa(user):
    if not user.is_authenticated:
        return False
    if user.is_staff or user.is_superuser or has_device(user):
        return True
    def load():
        now = timezone.now()
        active = (
            Q(valid_from__lte=now, revoked_at__isnull=True)
            & (Q(valid_until__isnull=True) | Q(valid_until__gt=now))
        )
        return (
            RoleAssignment.objects.filter(
                active, user_id=user.pk, role__is_active=True,
                role__permissions__permission__in=PRIVILEGED,
            ).exists()
            or DirectPermissionGrant.objects.filter(
                active, user_id=user.pk, permission__in=PRIVILEGED,
            ).exists()
        )
    return read_snapshot.cached(user, "requires_mfa", load)


def verification_marker(request):
    """A marker is only a prerequisite, never proof of current MFA."""
    marker = request.session.get(MARKER)
    return marker if isinstance(marker, dict) else None


def verified_for(request, user, *, recent=False):
    def load():
        marker = verification_marker(request)
        if (
            marker is None
            or marker.get("user") != user.pk
            or marker.get("epoch") != user.mfa_epoch
            or type(marker.get("at")) is not int
            or not has_device(user)
        ):
            return False
        age = int(timezone.now().timestamp()) - marker["at"]
        return 0 <= age < (RECENT_SECONDS if recent else settings.SESSION_COOKIE_AGE)
    return read_snapshot.cached(user, ("verified_for", recent), load)


def is_verified(request, *, recent=False):
    user = current_account(request)
    return user is not None and verified_for(request, user, recent=recent)


class RecentMFARequired(PermissionDenied):
    """Financial or privileged action requires the central fresh MFA window."""


def require_recent(request, user, *, message=(
    "Für diese Finanzaktion ist eine in den letzten 30 Minuten bestätigte MFA erforderlich."
)):
    """Single central freshness gate (FIN-01), called under the action lock."""
    if user is None or not verified_for(request, user, recent=True):
        raise RecentMFARequired(message)


def mark_verified(request, user, *, rotate_auth=False):
    if rotate_auth:
        update_session_auth_hash(request, user)
    else:
        request.session.cycle_key()
    request.session[MARKER] = {
        "user": user.pk,
        "epoch": user.mfa_epoch,
        "at": int(timezone.now().timestamp()),
    }


def complete_login(request):
    """Only a password login followed by any required MFA counts as a login."""
    user = current_account(request)
    if user is None or request.session.get(LOGIN_PENDING) != user.pk:
        return
    if requires_mfa(user) and not verified_for(request, user):
        return
    now = timezone.now()
    User.objects.filter(pk=user.pk, is_active=True).filter(
        Q(completed_login_at__isnull=True) | Q(completed_login_at__lt=now),
    ).update(completed_login_at=now)
    request.session.pop(LOGIN_PENDING, None)


def advance_epoch(user):
    user.mfa_epoch += 1
    user.save(update_fields=["mfa_epoch"])


def match_timecode(seed, code):
    if not re.fullmatch(r"[0-9]{6}", code):
        return None
    try:
        return pyotp.TOTP(seed).verify_and_get_timecode(
            code, for_time=timezone.now(), valid_window=1
        )
    except pyotp.OTPVerificationError:
        return None


def recovery_digest(code):
    normalized = code.replace("-", "").replace(" ", "").lower()
    if not re.fullmatch(r"[0-9a-f]{32}", normalized):
        return None
    # 128-bit random codes; digest is not a reusable credential.
    return hashlib.sha256(f"imkerverein.recovery.v1:{normalized}".encode()).hexdigest()


def new_recovery_codes(device):
    codes = [secrets.token_hex(16) for _ in range(8)]
    MFARecoveryCode.objects.bulk_create([
        MFARecoveryCode(device=device, digest=recovery_digest(code)) for code in codes
    ])
    return ["-".join(code[i:i + 8] for i in range(0, 32, 8)) for code in codes]


def start_enrollment(request, password):
    user = current_account(request)
    if (
        user is None
        or (has_device(user) and not verified_for(request, user, recent=True))
        or not user.check_password(password)
    ):
        return False
    # Bind enrollment to the current account and credential epoch. Password
    # resets and session revocation invalidate it; no plaintext in the session.
    request.session[PENDING] = {
        "user": user.pk,
        "epoch": user.mfa_epoch,
        "hash": user.get_session_auth_hash(),
        "seed": encrypt_seed(user, pyotp.random_base32()),
    }
    return True


def pending_seed(request, user):
    pending = request.session.get(PENDING)
    if (
        not isinstance(pending, dict)
        or pending.get("user") != user.pk
        or pending.get("epoch") != user.mfa_epoch
        or not constant_time_compare(pending.get("hash", ""), user.get_session_auth_hash())
        or not isinstance(pending.get("seed"), str)
        or (has_device(user) and not verified_for(request, user, recent=True))
    ):
        return None
    try:
        return decrypt_seed(user, pending["seed"], ttl=ENROLLMENT_SECONDS)
    except (InvalidToken, ValueError, UnicodeError):
        return None


def finish_enrollment(request, code):
    with transaction.atomic():
        user = current_account(request, lock=True)
        if user is None:
            return None
        seed = pending_seed(request, user)
        step = match_timecode(seed, code) if seed is not None else None
        if step is None:
            return None
        device, _ = MFADevice.objects.update_or_create(
            user=user, defaults={"encrypted_seed": encrypt_seed(user, seed), "last_timecode": step}
        )
        # Old codes cannot survive replacement of the credential.
        device.recovery_codes.all().delete()
        codes = new_recovery_codes(device)
        advance_epoch(user)
    request.session.pop(PENDING, None)
    mark_verified(request, user, rotate_auth=True)
    return codes


def verify_factor(request, code):
    used_recovery = False
    with transaction.atomic():
        user = current_account(request, lock=True)
        if user is None:
            return False
        device = MFADevice.objects.filter(user=user).first()
        if device is None:
            return False
        digest = recovery_digest(code)
        if digest is not None:
            if device.recovery_codes.filter(digest=digest, used_at__isnull=True).update(
                used_at=timezone.now()
            ) != 1:
                return False
            # A recovery event invalidates all other password/MFA sessions.
            advance_epoch(user)
            used_recovery = True
        else:
            try:
                seed = decrypt_seed(user, device.encrypted_seed)
            except (InvalidToken, ValueError, UnicodeError):
                return False
            step = match_timecode(seed, code)
            if step is None or step <= device.last_timecode:
                return False
            device.last_timecode = step
            # Re-encrypt using the primary key when a fallback was needed.
            device.encrypted_seed = encrypt_seed(user, seed)
            device.save(update_fields=["last_timecode", "encrypted_seed"])
    request.session.pop(PENDING, None)
    mark_verified(request, user, rotate_auth=used_recovery)
    return True


def revoke_other_sessions(request, password):
    with transaction.atomic():
        user = current_account(request, lock=True)
        if (
            user is None or not verified_for(request, user, recent=True)
            or not user.check_password(password)
        ):
            return False
        advance_epoch(user)
    request.session.pop(PENDING, None)
    mark_verified(request, user, rotate_auth=True)
    return True
