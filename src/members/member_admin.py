"""Local member administration; no production activation or account lifecycle writes."""
from uuid import UUID, uuid4

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from accounts import policy, role_admin
from accounts.permissions import PermissionCode

from . import applications, audit_history, entry_rules, import_csv, import_service, type_admin
from .member_number import next_member_number
from .models import (
    ApplicationDecision,
    Member,
    MemberChange,
    Membership,
    MembershipApplication,
    MembershipStatusPeriod,
    MembershipType,
)
from .selectors import bound_account_allows

READ = PermissionCode.MEMBERS_READ
MANAGE = PermissionCode.MEMBERS_MANAGE
ACCOUNT_READ = PermissionCode.MEMBER_ACCOUNTS_READ
INVITE = PermissionCode.MEMBER_INVITATIONS_SEND


def actor_for(request, *, lock=False):
    actor = type_admin.actor_for(request, lock=lock)
    if actor is None:
        return None
    # Existing unbound synthetic administration accounts remain usable locally.
    if not bound_account_allows(actor, timezone.localdate()):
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


def scopes_many(request, *codes):
    if request.method not in {"GET", "HEAD"}:
        return {code: scopes(request, code) for code in codes}
    return policy.local_object_scopes_batch_request(request, codes, resource="members")


def visible(request):
    projection = scopes_many(request, READ, MANAGE)
    return visible_from_scopes(projection[READ], projection[MANAGE])


def visible_from_scopes(read, manage):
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
    return any(value is None or bool(value) for value in scopes_many(request, READ, MANAGE).values())


def allowed(request, member, code):
    actor = actor_for(request)
    return actor is not None and policy.allows_request(request, code, context=context(actor, member.pk))


def can_invite(request, member):
    return (allowed(request, member, ACCOUNT_READ) and allowed(request, member, INVITE)
            and (allowed(request, member, READ) or allowed(request, member, MANAGE)))


def detail_display_scopes(request):
    """Fresh GET/HEAD presentation projection for buttons and visible audit actors."""
    if request.method not in {"GET", "HEAD"}:
        return None
    return scopes_many(request, READ, MANAGE, ACCOUNT_READ, INVITE, PermissionCode.MEMBER_LIFECYCLE_MANAGE)


def detail_action_flags(request, member, *, display_scopes=None):
    """Read projection for detail-page buttons, never for a write."""
    from . import lifecycle

    if request.method not in {"GET", "HEAD"}:
        return {"can_invite": can_invite(request, member),
                "can_manage_lifecycle": lifecycle.can_manage(request, member)}
    lifecycle_code = PermissionCode.MEMBER_LIFECYCLE_MANAGE
    scopes = detail_display_scopes(request) if display_scopes is None else display_scopes
    key = str(member.pk)
    allowed_codes = {code for code, values in scopes.items() if values is None or key in values}
    return {
        "can_invite": {ACCOUNT_READ, INVITE} <= allowed_codes and bool({READ, MANAGE} & allowed_codes),
        "can_manage_lifecycle": {MANAGE, lifecycle_code} <= allowed_codes,
    }


def can_decide(request):
    return actor_for(request) is not None and applications.can_review(request) and scopes(request, MANAGE) is None


def revision(member):
    return import_service.fingerprint({
        "id": member.pk, "user": member.user_id, "archive": member.archived_at, "birth_date": member.birth_date,
        "person_kind": member.person_kind, "organization_name": member.organization_name,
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
    if member.person_kind == "legal" and any(getattr(member, key) != data[key]
                                              for key in ("given_names", "family_name")):
        raise ValidationError("Vertretungswechsel separat mit Nachweis bearbeiten.")
    email = data["contact_email"].strip().lower()
    if email != member.contact_email:
        from . import member_invites

        if member.user_id:
            raise ValidationError("E-Mail eines gebundenen Kontos nur über den gesicherten Kontowechsel ändern.")
        if email and Member.objects.exclude(pk=key).filter(contact_email__iexact=email).exists():
            raise ValidationError("Diese E-Mail ist bereits einem Mitglied zugeordnet.")
        member_invites.revoke_pending(member)
    data = {**data, "contact_email": email}
    fields = (*import_csv.CONTACT_FIELDS, "birth_date") if "birth_date" in data else import_csv.CONTACT_FIELDS
    if data.get("birth_date") and (member.person_kind == "legal" or data["birth_date"] > timezone.localdate()):
        raise ValidationError("Geburtsdatum ungültig.")
    changed = [key for key in fields if getattr(member, key) != data[key]]
    if changed:
        changes = audit_history.field_changes(member, data, changed)
        for field in changed:
            setattr(member, field, data[field])
        member.full_clean()
        member.save(update_fields=changed)
        MemberChange.objects.create(member=member, actor=actor, action="contact",
                                    details={"fields": sorted(changed), "changes": changes})
    return member


def _approve_application(application, actor, data, decision_date, reference):
    person_kind = data.get("person_kind")
    organization = (data.get("organization_name") or "").strip()
    representation = (data.get("representation_reference") or "").strip()
    if person_kind not in {"adult", "minor", "legal"} or (person_kind == "legal") != bool(organization):
        raise ValidationError("Personenart und gegebenenfalls Organisationsname prüfen.")
    if application.person_kind != "unknown" and (person_kind != application.person_kind or organization != application.organization_name):
        raise ValidationError("Abweichende Personenart oder Organisation separat mit Nachweis klären.")
    if len(organization) > 200 or len(representation) > 200 or (person_kind in {"minor", "legal"} and not representation):
        raise ValidationError("Zustimmung gesetzlicher Vertreter bzw. Vertretungsnachweis erforderlich.")
    kind = MembershipType.objects.select_for_update().filter(pk=getattr(data.get("membership_type"), "pk", None), is_active=True, statutory_class__in=("ordinary", "passive")).first()
    day = data["entry_date"]
    if kind is None or day is None or day > timezone.localdate():
        raise ValidationError("Aktiven Mitgliedschaftstyp und gültiges Eintrittsdatum wählen.")
    late_details = entry_rules.validate_late_entry_exception(
        day, data.get("late_entry_exception"), data.get("late_entry_reason"),
    )
    duplicate = Q(contact_email__iexact=application.email)
    if person_kind == "legal":
        duplicate |= Q(organization_name__iexact=organization)
    else:
        duplicate |= Q(given_names__iexact=application.given_names, family_name__iexact=application.family_name)
    if Member.objects.filter(duplicate).exists():
        raise ValidationError("Möglicher Bestandsdatensatz. Identität vor Aufnahme separat klären.")
    identity = uuid4()
    member = Member.objects.create(
        id=identity, member_number=next_member_number(),
        given_names=application.given_names, family_name=application.family_name,
        person_kind=person_kind, organization_name=organization,
        contact_email=application.email, street=application.street, postal_code=application.postal_code,
        locality=application.locality, phone=application.phone, mobile=application.mobile,
        salutation=application.salutation, birth_date=application.birth_date if person_kind != "legal" else None,
        initial_beekeeping=application.beekeeping, initial_colony_count=application.colony_count,
        initial_reported_on=timezone.localtime(application.created_at).date() if application.beekeeping else None,
        first_entry_date=day, first_entry_year=day.year,
    )
    Membership.objects.create(member=member, membership_type=kind, valid_from=day, recorded_by=actor)
    MembershipStatusPeriod.objects.create(member=member, status="active", valid_from=day, recorded_by=actor)
    MemberChange.objects.create(member=member, actor=actor, action="admission",
                                details={"type": kind.pk, "type_name": kind.name, "date": day.isoformat(),
                                         "status": "active", "decision_date": decision_date.isoformat(),
                                         "resolution_reference": reference,
                                         "representation_reference": representation,
                                         **late_details})
    return member, representation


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
    representation = ""
    if outcome == "approved":
        member, representation = _approve_application(application, actor, data, decision_date, reference)
    elif outcome != "rejected":
        raise ValidationError("Ungültige Entscheidung.")
    decision = ApplicationDecision.objects.create(
        application=application, member=member, actor=actor, outcome=outcome,
        decision_date=decision_date, resolution_reference=reference,
        representation_reference=representation,
    )
    from notifications import inbox

    inbox.notify_member(
        decision.member,
        "application_approved" if decision.outcome == "approved" else "application_rejected",
        event_key=f"application-decision:{decision.pk}:{decision.outcome}",
    )
    return decision



def _check_manual_admission_duplicate(person, organization, email, data):
    duplicate = (Q(organization_name__iexact=organization) if person == "legal" else
                 Q(given_names__iexact=data["given_names"], family_name__iexact=data["family_name"]))
    if email:
        duplicate |= Q(contact_email__iexact=email)
    if Member.objects.filter(duplicate).exists():
        raise ValidationError("Möglicher Bestandsdatensatz. Identität vor Aufnahme separat klären.")
    if email and MembershipApplication.objects.filter(email__iexact=email).exclude(
        decision__outcome="rejected",
    ).exists():
        raise ValidationError("Zu dieser Adresse liegt ein Onlineantrag vor. Bitte diesen separat klären.")


@transaction.atomic
def admit_manually(request, data):
    """Record a documented offline admission without pretending an email was verified."""
    role_admin.lock_control()
    actor = actor_for(request, lock=True)
    if actor is None or not can_decide(request):
        raise PermissionDenied
    now = timezone.localdate()
    person = data.get("person_kind")
    organization = (data.get("organization_name") or "").strip()
    representation = (data.get("representation_reference") or "").strip() if person in {"minor", "legal"} else ""
    reference = (data.get("resolution_reference") or "").strip()
    paper = (data.get("paper_reference") or "").strip()
    day, decision_day = data.get("entry_date"), data.get("decision_date")
    if not data.get("confirm") or not reference or not paper or not day or not decision_day or max(day, decision_day) > now:
        raise ValidationError("Schriftlichen Antrag und Vorstandsentscheidung mit Datum und Nachweis bestätigen.")
    late_details = entry_rules.validate_late_entry_exception(
        day, data.get("late_entry_exception"), data.get("late_entry_reason"),
    )
    if max(len(reference), len(paper), len(representation)) > 200:
        raise ValidationError("Nachweise dürfen höchstens 200 Zeichen umfassen.")
    if person not in {"adult", "minor", "legal"} or (person == "legal") != bool(organization):
        raise ValidationError("Personenart und Organisationsname prüfen.")
    if person in {"minor", "legal"} and not representation:
        raise ValidationError("Zustimmungs- bzw. Vertretungsnachweis erforderlich.")
    if data.get("birth_date") and (person == "legal" or data["birth_date"] > now):
        raise ValidationError("Geburtsdatum ungültig.")
    kind = MembershipType.objects.select_for_update().filter(
        pk=getattr(data.get("membership_type"), "pk", None), is_active=True,
        statutory_class__in=("ordinary", "passive"),
    ).first()
    if kind is None:
        raise ValidationError("Aktiven regulären Mitgliedschaftstyp wählen.")
    email = (data.get("email") or "").strip().lower()
    _check_manual_admission_duplicate(person, organization, email, data)
    identity = uuid4()
    member = Member(
        id=identity, member_number=next_member_number(),
        given_names=data["given_names"], family_name=data["family_name"],
        person_kind=person, organization_name=organization, salutation=data.get("salutation", ""),
        birth_date=data.get("birth_date"), contact_email=email, street=data["street"],
        postal_code=data["postal_code"], locality=data["locality"], phone=data.get("phone", ""),
        mobile=data.get("mobile", ""), first_entry_date=day, first_entry_year=day.year,
        initial_beekeeping=data.get("beekeeping", ""), initial_colony_count=data.get("colony_count"),
        initial_reported_on=None,  # Paper application date not recorded; do not invent it.
    )
    member.full_clean()
    member.save()
    Membership.objects.create(member=member, membership_type=kind, valid_from=day, recorded_by=actor)
    MembershipStatusPeriod.objects.create(member=member, status="active", valid_from=day, recorded_by=actor)
    MemberChange.objects.create(member=member, actor=actor, action="manual_admission", details={
        "type": kind.pk, "type_name": kind.name, "status": "active",
        "date": day.isoformat(), "decision_date": decision_day.isoformat(),
        "resolution_reference": reference, "paper_reference": paper, "representation_reference": representation,
        **late_details,
    })
    return member


def can_classify(request, member):
    return not member.archived_at and member.person_kind == "unknown" and allowed(request, member, MANAGE)


def _check_classification_representation(member, kind, representation):
    from . import member_invites

    if kind in {"minor", "legal"}:
        if not representation:
            raise ValidationError("Zustimmungs- bzw. Vertretungsnachweis erforderlich.")
        if member.user_id:
            raise ValidationError("Bestehendes Onlinekonto zuerst im geschützten Vertretungsprozess klären.")
        if kind == "legal" and member.birth_date:
            raise ValidationError("Vor der Zuordnung als juristische Person ein vorhandenes Geburtsdatum klären.")
        member_invites.revoke_pending(member)


@transaction.atomic
def classify_person(request, key, data):
    """Classify a previously unknown identity without changing membership or account."""
    role_admin.lock_control()
    actor = actor_for(request, lock=True)
    member = Member.objects.select_for_update().filter(pk=key).first()
    if actor is None or member is None or not allowed(request, member, MANAGE):
        raise PermissionDenied
    if not can_classify(request, member) or revision(member) != data.get("expected"):
        raise ValidationError("Die Personenart oder der Datensatz wurde inzwischen geändert. Bitte neu laden.")
    kind = data.get("person_kind")
    organization = (data.get("organization_name") or "").strip()
    reference = (data.get("reference") or "").strip()
    representation = (data.get("representation_reference") or "").strip()
    if kind not in {"adult", "minor", "legal"} or not data.get("confirm") or not reference:
        raise ValidationError("Personenart und Nachweis der Prüfung bestätigen.")
    if max(len(organization), len(reference), len(representation)) > 200:
        raise ValidationError("Angaben dürfen höchstens 200 Zeichen umfassen.")
    if (kind == "legal") != bool(organization):
        raise ValidationError("Organisationsname nur bei juristischen Personen angeben.")
    _check_classification_representation(member, kind, representation)
    if kind == "legal" and Member.objects.exclude(pk=key).filter(organization_name__iexact=organization).exists():
        raise ValidationError("Möglicher Bestandsdatensatz. Organisation zuerst eindeutig klären.")
    member.person_kind = kind
    member.organization_name = organization
    member.full_clean()
    member.save(update_fields=["person_kind", "organization_name"])
    MemberChange.objects.create(member=member, actor=actor, action="person_classified", details={
        "previous": "unknown", "kind": kind, "organization_name": organization, "reference": reference,
        "representation_reference": representation if kind in {"minor", "legal"} else "",
    })
    return member
