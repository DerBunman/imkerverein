"""Persistent, bounded authentication rate limits; no cache or extra service."""
from dataclasses import dataclass
from ipaddress import ip_address

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import salted_hmac

from .models import AuthRateBucket, User


@dataclass(frozen=True)
class Limit:
    seconds: int
    total: int
    source: int
    identity: int | None = None


LIMITS = {
    "login": Limit(300, 120, 25, 8),
    "reset": Limit(900, 60, 10, 3),
    "confirm": Limit(900, 120, 20),
    "mfa": Limit(300, 120, 25, 10),
    "invite": Limit(900, 60, 10),
    "email_change": Limit(900, 60, 15, 5),
    "email_confirm": Limit(900, 60, 15, 5),
    "contact": Limit(900, 20, 5),
    "application": Limit(900, 20, 5, 2),
    "app_confirm": Limit(900, 60, 10),
    "app_resend": Limit(86400, 100, 30, 5),
}


def source_key(request) -> str:
    # Only enable forwarded-client trust behind the reviewed Caddy proxy, with
    # no direct public app port. Caddy replaces untrusted X-Forwarded-For.
    raw = request.META.get(
        "HTTP_X_FORWARDED_FOR" if settings.AUTH_TRUST_PROXY else "REMOTE_ADDR", ""
    )
    try:
        address = ip_address(raw.strip())
        if address.version == 6 and address.ipv4_mapped:
            address = address.ipv4_mapped
        return str(address)
    except ValueError:
        # Missing/multi-hop/invalid values share a single conservative bucket.
        return "unknown"


def digest(kind: str, value: str) -> str:
    return salted_hmac(f"imkerverein.auth.rate.{kind}", value, algorithm="sha256").hexdigest()


def consume(action: str, key: str, window: int, maximum: int) -> bool:
    bucket, _ = AuthRateBucket.objects.select_for_update().get_or_create(
        action=action, key=key, defaults={"window_start": window}
    )
    if bucket.window_start > window:
        return False
    if bucket.window_start < window:
        bucket.window_start = window
        bucket.attempts = 0
    if bucket.attempts >= maximum:
        return False
    bucket.attempts += 1
    bucket.save(update_fields=["window_start", "attempts"])
    return True


@transaction.atomic
def retry_after(request, action: str, identity: str = "") -> int:
    """Reserve an attempt before authentication/mail; zero permits the request.

    Lock the global action bucket first, serializing reservation and bounded
    cleanup across workers. No password hashing or SMTP inside the transaction.
    Count all admitted POST attempts, including invalid forms and successes.
    """
    limit = LIMITS[action]
    now = int(timezone.now().timestamp())
    window = now - now % limit.seconds
    wait = window + limit.seconds - now
    if not consume(action, digest("global", action), window, limit.total):
        return wait
    # Bounded cleanup, including stale key versions after a secret rotation.
    expired = list(
        AuthRateBucket.objects.filter(action=action, window_start__lt=now - 86400)
        .order_by("window_start", "pk").values_list("pk", flat=True)[:100]
    )
    if expired:
        AuthRateBucket.objects.filter(pk__in=expired).delete()
    if not consume(action, digest("source", source_key(request)), window, limit.source):
        return wait
    if limit.identity is not None:
        normalized = User.objects.normalize_email(identity[:254])
        if not consume(action, digest("identity", normalized), window, limit.identity):
            return wait
    return 0
