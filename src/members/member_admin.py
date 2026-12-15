"""Local member administration; no production activation or account lifecycle writes."""
from uuid import UUID, uuid4

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from accounts import policy, role_admin
from accounts.permissions import PermissionCode

from . import applications, import_csv, import_service, type_admin
from .models import (
    ApplicationDecision,
    Member,
    MemberChange,
    Membership,
    MembershipApplication,
    MembershipStatusPeriod,
    MembershipType,
)
from .selectors import membership_snapshot

READ = PermissionCode.MEMBERS_READ
MANAGE = PermissionCode.MEMBERS_MANAGE
ACCOUNT_READ = PermissionCode.MEMBER_ACCOUNTS_READ
INVITE = PermissionCode.MEMBER_INVITATIONS_SEND


def actor_for(request, *, lock=False):
    actor = type_admin.actor_for(request, lock=lock)
    if actor is None:
        return None
    member = Member.objects.filter(user=actor).first()
    # Existing unbound synthetic administration accounts remain usable locally.
    # A linked account must have a real, currently active membership.
    if member is not None:
        snapshot = membership_snapshot(member, timezone.localdate())
        status = snapshot["status"]
        if member.archived_at or snapshot["membership"] is None or status is None or status.status != "active":
            return None
    return actor


def context(actor, key=""):
    return policy.AccessContext(user_id=actor.pk, active_membership=True,
                                resource="members", object_id=str(key), object_allowed=True)


def scopes(request, code):
    actor = actor_for(request)
    if actor is None:
        return frozenset()
    return policy.object_scopes_request(request, code, context=context(actor))


def visible(request):
    read, manage = scopes(request, READ), scopes(request, MANAGE)
    if read is None or manage is None:
        return Member.objects.all()
    # Discard malformed scope IDs without querying a UUID field with invalid input.
    keys = []
    for key in read | manage:
        try:
            keys.append(UUID(key))
        except (ValueError, TypeError):
            continue
    return Member.objects.filter(pk__in=keys)


def can_list(request):
    return any(value is None or bool(value) for value in (scopes(request, READ), scopes(request, MANAGE)))


def allowed(request, member, code):
    actor = actor_for(request)
    return actor is not None and policy.allows_request(request, code, context=context(actor, member.pk))


def can_invite(request, member):
    return (allowed(request, member, ACCOUNT_READ) and allowed(request, member, INVITE)
            and (allowed(request, member, READ) or allowed(request, member, MANAGE)))


def can_decide(request):
    return actor_for(request) is not None and applications.can_review(request) and scopes(request, MANAGE) is None


def revision(member):
    return import_service.fingerprint({
        "id": member.pk, "user": member.user_id, "archive": member.archived_at,
        **{key: getattr(member, key) for key in import_csv.CONTACT_FIELDS},
    })


@transaction.atomic
def update_contact(request, key, data):
    role_admin.lock_control()
    actor = actor_for(request, lock=True)
    member = Member.objects.select_for_update().filter(pk=key).first()
    if actor is None or member is None or not allowed(request, member, MANAGE):
        raise PermissionDenied
    if revision(member) != data["expected"]:
        raise ValidationError("Der Datensatz wurde inzwischen geändert. Bitte neu laden.")
    email = data["contact_email"].strip().lower()
    if email != member.contact_email:
        from . import member_invites

        if member.user_id:
            raise ValidationError("E-Mail eines gebundenen Kontos nur über den gesicherten Kontowechsel ändern.")
        if email and Member.objects.exclude(pk=key).filter(contact_email__iexact=email).exists():
            raise ValidationError("Diese E-Mail ist bereits einem Mitglied zugeordnet.")
        member_invites.revoke_pending(member)
    data = {**data, "contact_email": email}
    changed = [key for key in import_csv.CONTACT_FIELDS if getattr(member, key) != data[key]]
    if changed:
        for field in changed:
            setattr(member, field, data[field])
        member.full_clean()
        member.save(update_fields=changed)
        MemberChange.objects.create(member=member, actor=actor, action="contact",
                                    details={"fields": sorted(changed)})
    return member


@transaction.atomic
def decide(request, key, data):
    role_admin.lock_control()
    actor = actor_for(request, lock=True)
    if actor is None or not can_decide(request):
        raise PermissionDenied
    application = MembershipApplication.objects.select_for_update().filter(pk=key, verified_at__isnull=False).first()
    if application is None:
        raise PermissionDenied
    if ApplicationDecision.objects.filter(application=application).exists():
        raise ValidationError("Dieser Antrag wurde bereits entschieden.")
    member = None
    if not data.get("confirm"):
        raise ValidationError("Bitte die Vorstandsentscheidung bestätigen.")
    decision_date = data.get("decision_date")
    reference = (data.get("resolution_reference") or "").strip()
    if not decision_date or decision_date > timezone.localdate() or not reference or len(reference) > 200:
        raise ValidationError("Beschlussdatum und Beschlussnachweis des Vorstands angeben.")
    outcome = data["outcome"]
    if outcome == "approved":
        kind = MembershipType.objects.select_for_update().filter(pk=getattr(data.get("membership_type"), "pk", None), is_active=True, key__in=("ORDINARY", "PASSIVE")).first()
        day = data["entry_date"]
        if kind is None or day is None or day > timezone.localdate():
            raise ValidationError("Aktiven Mitgliedschaftstyp und gültiges Eintrittsdatum wählen.")
        if Member.objects.filter(
            Q(contact_email__iexact=application.email)
            | Q(given_names__iexact=application.given_names, family_name__iexact=application.family_name)
        ).exists():
            raise ValidationError("Möglicher Bestandsdatensatz. Identität vor Aufnahme separat klären.")
        identity = uuid4()
        member = Member.objects.create(
            id=identity, member_number="IV-" + identity.hex,
            given_names=application.given_names, family_name=application.family_name,
            contact_email=application.email, street=application.street, postal_code=application.postal_code,
            locality=application.locality, phone=application.phone,
            first_entry_date=day, first_entry_year=day.year,
        )
        Membership.objects.create(member=member, membership_type=kind, valid_from=day, recorded_by=actor)
        MembershipStatusPeriod.objects.create(member=member, status="active", valid_from=day, recorded_by=actor)
        MemberChange.objects.create(member=member, actor=actor, action="admission",
                                    details={"type": kind.pk, "date": day.isoformat()})
    elif outcome != "rejected":
        raise ValidationError("Ungültige Entscheidung.")
    return ApplicationDecision.objects.create(application=application, member=member, actor=actor, outcome=outcome,
                                              decision_date=decision_date, resolution_reference=reference)
