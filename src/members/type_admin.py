"""Guarded synthetic membership-type administration; no real policy activation."""
from uuid import uuid4

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef, Q, Subquery
from django.utils import timezone

from accounts import mfa, policy, role_admin
from accounts.permissions import PermissionCode
from accounts.request_cache import read_cached

from .models import (
    Membership,
    MembershipApplication,
    MembershipType,
    MembershipTypeAudit,
    MembershipTypeVersion,
)
from .selectors import approved_type_version, effective_periods

MANAGE = PermissionCode.MEMBERSHIP_TYPES_MANAGE
RESOURCE = "membership_types"
FLAGS = (
    ("local_fee_exempt", "Vom Ortsvereinsbeitrag befreit"),
    ("colony_reporting_required", "Völkermeldung erforderlich"),
    ("voting_eligible", "Stimmrecht"),
    ("collective_orders_eligible", "Sammelbestellungen zulässig"),
    ("equipment_loans_eligible", "Geräteausleihe zulässig"),
)


def actor_for(request, *, lock=False):
    if not role_admin.operations_enabled():
        return None
    actor = mfa.current_account(request, lock=lock)
    if actor is None or not role_admin.eligible_account(actor):
        return None
    if not mfa.verified_for(request, actor) and mfa.requires_mfa(actor):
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
    return read_cached(request, "membership-type-render-scopes", lambda: scopes_many(request, MANAGE))


def visible_types(request):
    manage = render_scopes(request)[MANAGE]
    kinds = MembershipType.objects.all()
    if manage is not None:
        kinds = kinds.filter(key__in=manage)
    return kinds.order_by("-is_active", "name", "pk")


def can_list(request):
    manage = render_scopes(request)[MANAGE]
    if manage is None:
        return True
    return bool(manage) and MembershipType.objects.filter(key__in=manage).exists()


def can_create(request):
    return scopes(request, MANAGE) is None


def allowed(request, key, code):
    actor = actor_for(request)
    return actor is not None and policy.allows_request(request, code, context=context(actor, key))


def archive_reference_projection(kinds):
    from fees.models import FeeRate

    return kinds.annotate(
        has_memberships=Exists(Membership.objects.filter(membership_type_id=OuterRef("pk"))),
        has_applications=Exists(MembershipApplication.objects.filter(requested_type_id=OuterRef("pk"))),
        has_fee_rates=Exists(FeeRate.objects.filter(membership_type_id=OuterRef("pk"))),
    )


def list_projection(kinds, day):
    versions = MembershipTypeVersion.objects.filter(membership_type_id=OuterRef("pk"))
    return archive_reference_projection(kinds).annotate(
        latest_id=Subquery(versions.order_by("-pk").values("pk")[:1]),
        current_id=Subquery(effective_periods(versions.filter(approved_at__isnull=False), day)
                            .order_by("pk").values("pk")[:1]),
    )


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
    if kind.archived_at is not None:
        raise ValidationError("Archivierte Mitgliedschaftstypen können nicht mehr geändert werden.")
    return actor, kind


def archive_block_reason(*, has_memberships, has_applications, has_fee_rates):
    if has_memberships:
        return "Der Typ ist in aktuellen oder historischen Mitgliedschaften hinterlegt."
    if has_applications:
        return "Der Typ ist in Mitgliedsanträgen hinterlegt."
    if has_fee_rates:
        return "Der Typ ist in bestehenden Beitragspositionen hinterlegt."
    return ""


def archive_blocked(kind):
    references = archive_reference_projection(MembershipType.objects.filter(pk=kind.pk)).values(
        "has_memberships", "has_applications", "has_fee_rates",
    ).get()
    return archive_block_reason(**references)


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


def policy_end(kind, start, end):
    """Preserve approved future plans when applying a rule immediately."""
    if start != timezone.localdate():
        return end
    next_start = kind.versions.filter(
        approved_at__isnull=False, superseded=False, valid_from__gt=start,
    ).order_by("valid_from").values_list("valid_from", flat=True).first()
    if next_start and end and end > next_start:
        raise ValidationError("Eine geplante Regeländerung liegt im Zeitraum. Planung zuerst aufheben.")
    return end or next_start


def replace_overlapping(kind, actor, version):
    overlapping = kind.versions.filter(approved_at__isnull=False, superseded=False).filter(
        Q(valid_until__isnull=True) | Q(valid_until__gt=version.valid_from),
    )
    if version.valid_until:
        overlapping = overlapping.filter(valid_from__lt=version.valid_until)
    previous = list(overlapping.select_for_update()[:2])
    if not previous:
        return
    if version.valid_from < timezone.localdate():
        raise ValidationError(
            "Der rückwirkende Zeitraum überschneidet eine bestehende freigegebene Regel. "
            "Bitte einen freien Zeitraum ohne Überschneidung wählen."
        )
    old = previous[0]
    immediate = version.valid_from == timezone.localdate() and old.valid_from <= version.valid_from
    successor = old.valid_until is None and old.valid_from < version.valid_from
    if len(previous) != 1 or not (immediate or successor):
        raise ValidationError("Der Zeitraum überschneidet eine freigegebene Regel. Geplante Änderungen ggf. zuerst aufheben.")
    before = {"valid_until": old.valid_until.isoformat() if old.valid_until else None,
              "superseded": old.superseded}
    old.valid_until = version.valid_from
    old.superseded = old.valid_from == version.valid_from
    old.save(update_fields=["valid_until", "superseded"])
    action = "supersede" if old.superseded else "close_interval"
    audit(kind, actor, action, {"version": old.pk, "successor": version.pk, "before": before,
                               "after": {"valid_until": old.valid_until.isoformat(),
                                         "superseded": old.superseded}})


@transaction.atomic
def cancel_scheduled(request, key, data):
    actor, kind = lock_type(request, key, MANAGE, data["expected"])
    version = kind.versions.select_for_update().filter(
        pk=data["version"], approved_at__isnull=False, superseded=False,
        valid_from__gt=timezone.localdate(),
    ).first()
    reason = data["reason"].strip()
    if version is None or not data["confirm"] or not reason or len(reason) > 300:
        raise ValidationError("Nur eine noch nicht wirksame Planung mit bestätigtem Grund kann aufgehoben werden.")
    # An adjacent predecessor resumes for the cancelled interval; other
    # scheduled versions and historical days are never changed.
    predecessor = kind.versions.select_for_update().filter(
        approved_at__isnull=False, superseded=False, valid_from__lt=version.valid_from,
        valid_until=version.valid_from,
    ).first()
    old_end = version.valid_until
    before = {"valid_until": old_end.isoformat() if old_end else None, "superseded": False}
    version.valid_until = version.valid_from
    version.superseded = True
    version.save(update_fields=["valid_until", "superseded"])
    audit(kind, actor, "cancel_scheduled", {
        "version": version.pk, "reason": reason, "before": before,
        "after": {"valid_until": version.valid_until.isoformat(), "superseded": True},
    })
    if predecessor:
        before = predecessor.valid_until.isoformat()
        predecessor.valid_until = old_end
        predecessor.save(update_fields=["valid_until"])
        audit(kind, actor, "restore_interval", {
            "version": predecessor.pk, "cancelled_version": version.pk, "reason": reason,
            "before": {"valid_until": before},
            "after": {"valid_until": old_end.isoformat() if old_end else None},
        })


@transaction.atomic
def save_rules(request, key, data):
    actor, kind = lock_type(request, key, MANAGE, data["expected"])
    if not kind.is_active:
        raise ValidationError("Inaktiven Typ zuerst wieder aktivieren.")
    if any(type(data.get(field)) is not bool for field, _ in FLAGS):
        raise ValidationError("Für jede Regel Ja oder Nein auswählen.")
    start, end = data["valid_from"], data["valid_until"]
    if not start:
        raise ValidationError("Ein Gültigkeitsdatum ist erforderlich.")
    if end and end <= start:
        raise ValidationError("Das Ende muss nach dem Beginn liegen.")
    previous = approved_type_version(kind, start)
    before = {**version_snapshot(previous), **effective_flags(kind, previous)}
    end = policy_end(kind, start, end)
    version = MembershipTypeVersion.objects.create(
        membership_type=kind, created_by=actor, valid_from=start, valid_until=end,
        **{field: data[field] for field, _ in FLAGS},
    )
    replace_overlapping(kind, actor, version)
    version.approved_at = timezone.now()
    version.approved_by = actor
    version.save(update_fields=["approved_at", "approved_by"])
    audit(kind, actor, "save_rules", {"version": version.pk, "before": before,
                                     "after": version_snapshot(version)})
    return version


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
