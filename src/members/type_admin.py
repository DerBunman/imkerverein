"""Guarded synthetic membership-type administration; no real policy activation."""
from uuid import uuid4

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from accounts import mfa, policy, role_admin
from accounts.permissions import PermissionCode

from .models import MembershipType, MembershipTypeAudit, MembershipTypeVersion
from .selectors import approved_type_version

MANAGE = PermissionCode.MEMBERSHIP_TYPES_MANAGE
APPROVE = PermissionCode.MEMBERSHIP_TYPES_APPROVE
RESOURCE = "membership_types"
FLAGS = (
    ("local_fee_exempt", "Vom Ortsvereinsbeitrag befreit"),
    ("colony_reporting_required", "Völkermeldung erforderlich"),
    ("voting_eligible", "Stimmrecht"),
    ("collective_orders_eligible", "Sammelbestellungen zulässig"),
    ("equipment_loans_eligible", "Geräteausleihe zulässig"),
)


def actor_for(request, *, lock=False):
    if not role_admin.local_enabled():
        return None
    actor = mfa.current_account(request, lock=lock)
    if actor is None or not role_admin.eligible_account(actor) or not mfa.verified_for(request, actor):
        return None
    return actor


def context(actor, key=""):
    return policy.AccessContext(user_id=actor.pk, active_membership=True,
                                resource=RESOURCE, object_id=key, object_allowed=True)


def scopes(request, code):
    actor = actor_for(request)
    if actor is None:
        return frozenset()
    return policy.object_scopes_request(request, code, context=context(actor))


def scopes_many(request, *codes):
    if request.method not in {"GET", "HEAD"}:
        return {code: scopes(request, code) for code in codes}
    return policy.local_object_scopes_batch_request(request, codes, resource=RESOURCE, require_mfa=True)


def visible_types(request):
    projection = scopes_many(request, MANAGE, APPROVE)
    manage, approve = projection[MANAGE], projection[APPROVE]
    kinds = MembershipType.objects.all()
    if manage is not None and approve is not None:
        kinds = kinds.filter(key__in=manage | approve)
    return kinds.order_by("-is_active", "name", "pk")


def can_list(request):
    projection = scopes_many(request, MANAGE, APPROVE)
    manage, approve = projection[MANAGE], projection[APPROVE]
    if manage is None or approve is None:
        return True
    return bool(manage or approve) and MembershipType.objects.filter(key__in=manage | approve).exists()


def can_create(request):
    return scopes(request, MANAGE) is None


def allowed(request, key, code):
    actor = actor_for(request)
    return actor is not None and policy.allows_request(request, code, context=context(actor, key))


def latest(kind):
    return kind.versions.order_by("-pk").first()


def revision_token(kind):
    return kind.audit_events.order_by("-pk").values_list("pk", flat=True).first() or 0


def audit(kind, actor, action, details):
    MembershipTypeAudit.objects.create(membership_type=kind, actor=actor, action=action, details={**details, "type_name": kind.name})


def snapshot(kind):
    return {"name": kind.name, "description": kind.description, "is_active": kind.is_active,
            "statutory_class": kind.statutory_class}


def version_snapshot(version):
    if version is None:
        return {}
    return {
        **{field: getattr(version, field) for field, _ in FLAGS},
        "valid_from": version.valid_from.isoformat() if version.valid_from else None,
        "valid_until": version.valid_until.isoformat() if version.valid_until else None,
        "default_association_fee_group": version.default_association_fee_group,
    }


def locked_actor(request):
    role_admin.lock_control()
    actor = actor_for(request, lock=True)
    if actor is None:
        raise PermissionDenied
    return actor


def lock_type(request, key, code, expected):
    actor = locked_actor(request)
    if not allowed(request, key, code):
        raise PermissionDenied
    kind = MembershipType.objects.select_for_update().filter(key=key).first()
    if kind is None:
        raise PermissionDenied
    if revision_token(kind) != expected:
        raise ValidationError("Der Stand wurde inzwischen geändert. Bitte neu laden.")
    if kind.archived_at is not None:
        raise ValidationError("Archivierte Mitgliedschaftstypen können nicht mehr geändert werden.")
    return actor, kind


@transaction.atomic
def create_type(request, data):
    actor = locked_actor(request)
    if not can_create(request):
        raise PermissionDenied
    category = data.get("statutory_class") or "unclassified"
    if category not in MembershipType.StatutoryClass.values:
        raise ValidationError("Ungültige Satzungszuordnung.")
    if MembershipType.objects.count() >= 250:
        raise ValidationError("Maximalzahl der Mitgliedschaftstypen erreicht.")
    try:
        with transaction.atomic():
            kind = MembershipType.objects.create(
                key="CUSTOM-" + uuid4().hex, name=data["name"], description=data["description"],
                statutory_class=category,
            )
    except IntegrityError as error:
        raise ValidationError("Dieser Name ist bereits vergeben.") from error
    audit(kind, actor, "create", {"after": snapshot(kind)})
    return kind


def archive_block_reason(*, has_memberships, has_applications):
    if has_memberships:
        return "Der Typ ist in aktuellen oder historischen Mitgliedschaften hinterlegt."
    if has_applications:
        return "Der Typ ist in Mitgliedsanträgen hinterlegt."
    return ""


def archive_blocked(kind):
    return archive_block_reason(
        has_memberships=kind.memberships.exists(), has_applications=kind.applications.exists(),
    )


@transaction.atomic
def archive_type(request, key, data):
    actor, kind = lock_type(request, key, MANAGE, data["expected"])
    if not data["confirm"]:
        raise ValidationError("Die Archivierung muss ausdrücklich bestätigt werden.")
    blocked = archive_blocked(kind)
    if blocked:
        raise ValidationError(blocked + " Eine Deaktivierung bleibt möglich.")
    before = {**snapshot(kind), "archived_at": None}
    kind.archived_at = timezone.now()
    kind.is_active = False
    kind.save(update_fields=["archived_at", "is_active"])
    audit(kind, actor, "archive", {"before": before,
                                  "after": {**snapshot(kind), "archived_at": kind.archived_at.isoformat()}})


@transaction.atomic
def save_metadata(request, key, data):
    actor, kind = lock_type(request, key, MANAGE, data["expected"])
    before = snapshot(kind)
    category = data.get("statutory_class") or kind.statutory_class
    if category not in MembershipType.StatutoryClass.values or (
        kind.statutory_class not in ("unclassified", category)
    ):
        raise ValidationError("Satzungszuordnung ist nach Festlegung unveränderlich. Neuen Typ anlegen.")
    kind.statutory_class = category
    kind.name = data["name"]
    kind.description = data["description"]
    kind.is_active = data["is_active"]
    try:
        with transaction.atomic():
            kind.save(update_fields=["name", "description", "is_active", "statutory_class"])
    except IntegrityError as error:
        raise ValidationError("Dieser Name ist bereits vergeben.") from error
    audit(kind, actor, "metadata", {"before": before, "after": snapshot(kind)})


@transaction.atomic
def save_draft(request, key, data):
    actor, kind = lock_type(request, key, MANAGE, data["expected"])
    if not kind.is_active:
        raise ValidationError("Inaktiven Typ zuerst wieder aktivieren.")
    if any(type(data.get(field)) is not bool for field, _ in FLAGS):
        raise ValidationError("Für jede Regel Ja oder Nein auswählen.")
    before = version_snapshot(latest(kind))
    version = MembershipTypeVersion.objects.create(
        membership_type=kind, created_by=actor, valid_from=data["valid_from"],
        valid_until=data["valid_until"], default_association_fee_group=data["default_association_fee_group"],
        **{field: data[field] for field, _ in FLAGS},
    )
    audit(kind, actor, "draft", {"version": version.pk, "before": before, "after": version_snapshot(version)})


@transaction.atomic
def approve_demo(request, key, data):
    actor, kind = lock_type(request, key, APPROVE, data["expected"])
    version = latest(kind)
    if not data["confirm"]:
        raise ValidationError("Die Freigabe muss ausdrücklich bestätigt werden.")
    if not kind.is_active or version is None or version.pk != data["version"] or version.approved_at:
        raise ValidationError("Nur der aktuelle, noch nicht freigegebene Entwurf ist zulässig.")
    if not complete(version):
        raise ValidationError("Bitte zuerst eine vollständige Regelversion mit Ja/Nein speichern.")
    if not version.valid_from or version.valid_from < timezone.localdate():
        raise ValidationError("Für die Freigabe ist ein heutiges oder zukünftiges Gültigkeitsdatum erforderlich.")
    # Do not silently change or shorten a previously approved interval.
    overlapping = kind.versions.filter(approved_at__isnull=False).filter(
        Q(valid_until__isnull=True) | Q(valid_until__gt=version.valid_from),
    )
    if version.valid_until:
        overlapping = overlapping.filter(valid_from__lt=version.valid_until)
    # A successor may close exactly one earlier open-ended interval at its
    # start. Earlier flags remain immutable and this boundary change is audited.
    previous = list(overlapping.select_for_update()[:2])
    if previous:
        old = previous[0]
        if len(previous) != 1 or old.valid_until is not None or old.valid_from >= version.valid_from:
            raise ValidationError("Der Zeitraum überschneidet eine bereits freigegebene Version.")
        old.valid_until = version.valid_from
        old.save(update_fields=["valid_until"])
        audit(kind, actor, "close_interval", {"version": old.pk, "until": old.valid_until.isoformat(),
                                            "before": {"valid_until": None}, "after": {"valid_until": old.valid_until.isoformat()}})
    version.approved_at = timezone.now()
    version.approved_by = actor
    version.save(update_fields=["approved_at", "approved_by"])
    audit(kind, actor, "approve_demo", {"version": version.pk, "before": {"approved": False}, "after": {"approved": True}})


def current_version(kind):
    return approved_type_version(kind, timezone.localdate())


def complete(version):
    return version is not None and all(type(getattr(version, field)) is bool for field, _ in FLAGS)


def flag_rows(version):
    if version is None:
        return []
    return [(label, getattr(version, name)) for name, label in FLAGS]
