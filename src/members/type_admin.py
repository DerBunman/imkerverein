"""Guarded synthetic membership-type administration; no real policy activation."""
from datetime import date
from uuid import uuid4

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef, Q, Subquery, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from accounts import mfa, policy, role_admin
from accounts.permissions import PermissionCode
from accounts.request_cache import read_cached

from .models import MembershipType, MembershipTypeAudit, MembershipTypeVersion
from .selectors import approved_type_version, effective_periods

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


def render_scopes(request):
    return read_cached(request, "membership-type-render-scopes", lambda: scopes_many(request, MANAGE, APPROVE))


def visible_types(request):
    projection = render_scopes(request)
    manage, approve = projection[MANAGE], projection[APPROVE]
    kinds = MembershipType.objects.all()
    if manage is not None and approve is not None:
        kinds = kinds.filter(key__in=manage | approve)
    return kinds.order_by("-is_active", "name", "pk")


def can_list(request):
    projection = render_scopes(request)
    manage, approve = projection[MANAGE], projection[APPROVE]
    if manage is None or approve is None:
        return True
    return bool(manage or approve) and MembershipType.objects.filter(key__in=manage | approve).exists()


def can_create(request):
    return scopes(request, MANAGE) is None


def allowed(request, key, code):
    actor = actor_for(request)
    return actor is not None and policy.allows_request(request, code, context=context(actor, key))


def list_projection(kinds, day):
    versions = MembershipTypeVersion.objects.filter(membership_type_id=OuterRef("pk"))
    return kinds.annotate(
        latest_id=Subquery(versions.order_by("-pk").values("pk")[:1]),
        current_id=Subquery(effective_periods(versions.filter(approved_at__isnull=False), day)
                            .order_by("pk").values("pk")[:1]),
    )


def approval_candidates(request):
    scope = render_scopes(request)[APPROVE]
    drafts = MembershipTypeVersion.objects.filter(
        approved_at__isnull=True, membership_type__is_active=True,
        valid_from__gte=timezone.localdate(),
        **{f"{field}__isnull": False for field, _ in FLAGS},
    )
    if scope is not None:
        if not scope:
            return drafts.none()
        drafts = drafts.filter(membership_type__key__in=scope)
    latest_id = MembershipTypeVersion.objects.filter(
        membership_type_id=OuterRef("membership_type_id"),
    ).order_by("-pk").values("pk")[:1]
    # The only allowed overlap is an earlier open-ended approved interval,
    # which the existing approval service closes at the new start.
    blocked = MembershipTypeVersion.objects.filter(
        membership_type_id=OuterRef("membership_type_id"), approved_at__isnull=False,
        valid_from__lt=Coalesce(OuterRef("valid_until"), Value(date.max)),
    ).filter(
        Q(valid_until__isnull=True) | Q(valid_until__gt=OuterRef("valid_from")),
    ).exclude(valid_until__isnull=True, valid_from__lt=OuterRef("valid_from"))
    return drafts.filter(pk=Subquery(latest_id)).filter(~Exists(blocked))


def pending_approval_count(request):
    return read_cached(request, "membership-type-pending-approval", lambda: approval_candidates(request).count())


def latest(kind):
    return kind.versions.order_by("-pk").first()


def revision_token(kind):
    return kind.audit_events.order_by("-pk").values_list("pk", flat=True).first() or 0


def audit(kind, actor, action, details):
    MembershipTypeAudit.objects.create(membership_type=kind, actor=actor, action=action, details={**details, "type_name": kind.name})


def snapshot(kind):
    return {"name": kind.name, "description": kind.description, "is_active": kind.is_active,
            "statutory_class": kind.statutory_class, "colony_reporting_default": kind.colony_reporting_default}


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
    if "colony_reporting_default" in data:
        kind.colony_reporting_default = data["colony_reporting_default"]
    try:
        with transaction.atomic():
            kind.save(update_fields=["name", "description", "is_active", "statutory_class", "colony_reporting_default"])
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
    return version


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


@transaction.atomic
def save_and_approve(request, key, data):
    if not allowed(request, key, APPROVE):
        raise PermissionDenied
    version = save_draft(request, key, data)
    approve_demo(request, key, {
        "expected": revision_token(version.membership_type), "version": version.pk, "confirm": True,
    })


def current_version(kind):
    return approved_type_version(kind, timezone.localdate())


def complete(version):
    return version is not None and all(type(getattr(version, field)) is bool for field, _ in FLAGS)


def flag_rows(version):
    if version is None:
        return []
    return [(label, getattr(version, name)) for name, label in FLAGS]


def effective_flags(kind, version):
    values = {field: getattr(version, field, None) for field, _ in FLAGS}
    if values["colony_reporting_required"] is None:
        values["colony_reporting_required"] = kind.colony_reporting_default
    return values
