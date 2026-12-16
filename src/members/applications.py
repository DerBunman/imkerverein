"""Local-only email verification for applications; no admission or account creation."""
import re
import secrets
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from accounts import invitations, policy
from accounts.permissions import PermissionCode
from notifications import mail, outbox

from . import type_admin
from .models import BEEKEEPING_KINDS, MembershipApplication

PENDING = "membership_application_digest"
NOTICE_VERSION = "local-v3"
LIFETIME = timedelta(hours=24)
UNVERIFIED_RETENTION = timedelta(days=7)
MAX_PENDING = 500
SUBMIT_LOCK = 18470002


def available():
    return settings.MEMBER_APPLICATIONS_ENABLED and mail.transport_ready()


def can_review(request):
    actor = type_admin.actor_for(request)
    return actor is not None and policy.allows_request(
        request, PermissionCode.MEMBERS_APPLICATIONS,
        context=policy.AccessContext(user_id=actor.pk, active_membership=True),
    )


def pending_decisions():
    """Only verified applications that still require a decision."""
    return MembershipApplication.objects.filter(verified_at__isnull=False, decision__isnull=True)


def require_review(request):
    if not can_review(request):
        raise PermissionDenied


@sensitive_variables()
@transaction.atomic
def submit(data):
    if not available() or not mail.synthetic_address(data["email"]) or not data["privacy"]:
        raise ValidationError("Antrag derzeit nicht möglich.")
    kind = data.get("person_kind")
    organization = (data.get("organization_name") or "").strip()
    if kind not in {"adult", "minor", "legal"} or (kind == "legal") != bool(organization) or len(organization) > 200:
        raise ValidationError("Personenart und gegebenenfalls Organisationsname angeben.")
    if not data.get("statute_acknowledged") or not all(data.get(field) for field in ("street", "postal_code", "locality")):
        raise ValidationError("Anschrift und Anerkennung der Satzung erforderlich.")
    beekeeping = data.get("beekeeping")
    count = data.get("colony_count")
    birth = data.get("birth_date")
    if beekeeping not in dict(BEEKEEPING_KINDS) or (beekeeping == "keeping") != (count is not None):
        raise ValidationError("Angaben zur Bienenhaltung prüfen.")
    if count is not None and not 1 <= count <= 1000000:
        raise ValidationError("Völkerzahl ungültig.")
    if birth and (kind == "legal" or birth > timezone.localdate()):
        raise ValidationError("Geburtsdatum ungültig.")
    email = data["email"].strip().lower()
    now = timezone.now()
    # Serialize duplicate-email checks and the bounded local queue.
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [SUBMIT_LOCK])
    if MembershipApplication.objects.filter(email=email).filter(
        Q(verified_at__isnull=False) | Q(expires_at__gt=now),
    ).exists():
        # Same public response, irrespective of prior application existence.
        return
    if MembershipApplication.objects.filter(verified_at__isnull=True, expires_at__gt=now).count() >= MAX_PENDING:
        raise ValidationError("Anträge derzeit ausgelastet.")
    token = secrets.token_urlsafe(32)
    proof = invitations.token_digest(token)
    application = MembershipApplication.objects.create(
        given_names=data["given_names"], family_name=data["family_name"], email=email,
        person_kind=kind, organization_name=organization,
        street=data["street"], postal_code=data["postal_code"], locality=data["locality"], phone=data["phone"],
        salutation=data.get("salutation", ""), mobile=data.get("mobile", ""), birth_date=birth,
        beekeeping=beekeeping, colony_count=count, applicant_message=data.get("applicant_message", ""),
        statute_acknowledged=True, token_digest=proof, notice_version=NOTICE_VERSION,
        created_at=now, expires_at=now + LIFETIME,
    )
    outbox.enqueue_application(application, token)


def can_resend(request):
    # The application overview permission alone is read-only.
    from . import member_admin

    return member_admin.can_decide(request)


@sensitive_variables()
@transaction.atomic
def resend(request, key):
    type_admin.locked_actor(request)
    if not can_resend(request):
        raise PermissionDenied
    if not available():
        raise ValidationError("Mailversand derzeit nicht verfügbar.")
    # Same lock order as submit: no second active application for this address.
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [SUBMIT_LOCK])
    application = MembershipApplication.objects.select_for_update().filter(pk=key).first()
    if application is None or application.verified_at is not None:
        raise ValidationError("Nur unbestätigte Anträge können erneut angeschrieben werden.")
    now = timezone.now()
    if MembershipApplication.objects.exclude(pk=key).filter(email=application.email).filter(
        Q(verified_at__isnull=False) | Q(expires_at__gt=now),
    ).exists():
        raise ValidationError("Für diese E-Mail existiert bereits ein anderer gültiger Antrag.")
    if application.expires_at <= now and MembershipApplication.objects.filter(
        verified_at__isnull=True, expires_at__gt=now,
    ).count() >= MAX_PENDING:
        raise ValidationError("Anträge derzeit ausgelastet.")
    token = secrets.token_urlsafe(32)
    application.token_digest = invitations.token_digest(token)
    application.expires_at = now + LIFETIME
    application.save(update_fields=["token_digest", "expires_at"])
    outbox.enqueue_application(application, token, replace_previous=True)


def usable(proof, *, lock=False):
    if not available() or not isinstance(proof, str) or not re.fullmatch(r"[0-9a-f]{64}", proof):
        return None
    query = MembershipApplication.objects.filter(
        token_digest=proof, verified_at__isnull=True, expires_at__gt=timezone.now(),
    )
    if lock:
        query = query.select_for_update()
    return query.first()


@transaction.atomic
def confirm(proof):
    application = usable(proof, lock=True)
    if application is None:
        return False
    now = timezone.now()
    if now >= application.expires_at:
        return False
    application.verified_at = now
    application.token_digest = None
    application.save(update_fields=["verified_at", "token_digest"])
    return True


@sensitive_variables()
def delivery_allowed(payload):
    """Check exact application, email and current one-time token before SMTP."""
    if not available():
        return False
    if not mail.valid_recipients(payload["recipients"]) or len(payload["recipients"]) != 1:
        return False
    path = payload["context"]["path"]
    token = path.rstrip("/").rsplit("/", 1)[-1]
    proof = invitations.token_digest(token)
    if proof is None or path != reverse("member_applications:link", kwargs={"token": token}):
        return False
    return MembershipApplication.objects.filter(
        pk=payload["application_id"], token_digest=proof, verified_at__isnull=True,
        expires_at__gt=timezone.now(), email=payload["recipients"][0],
    ).exists()


@transaction.atomic
def purge_unverified():
    # Only synthetic local/test data; production retention requires approval.
    if not available():
        return
    cutoff = timezone.now() - UNVERIFIED_RETENTION
    ids = list(MembershipApplication.objects.select_for_update(skip_locked=True).filter(
        verified_at__isnull=True, expires_at__lt=cutoff,
    ).order_by("expires_at", "pk").values_list("pk", flat=True)[:50])
    MembershipApplication.objects.filter(pk__in=ids).delete()
