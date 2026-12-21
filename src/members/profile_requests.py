"""Protected-field requests and single, scoped administrative decisions."""
from datetime import date, timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from accounts import mfa, role_admin

from . import audit_history, member_admin, profile
from .models import Member, MemberChange, ProfileChangeRequest
from .selectors import active_member


def allowed_fields(member):
    return () if member.person_kind == "legal" else ProfileChangeRequest.FIELDS


def _text(value):
    return audit_history.stored_value(value) or ""


def _reason(reason):
    reason = reason.strip()
    if not reason or len(reason) > 300:
        raise ValidationError("Bitte eine Begründung angeben (maximal 300 Zeichen).")
    return reason


def _value(member, field, value):
    if field not in dict(allowed_fields(member)):
        raise ValidationError("Dieses Feld kann nicht auf diesem Weg geändert werden.")
    value = value.strip()
    if field == "birth_date":
        try:
            value = date.fromisoformat(value) if value else None
        except ValueError as error:
            raise ValidationError("Geburtsdatum bitte als JJJJ-MM-TT angeben.") from error
        if value and value > timezone.localdate():
            raise ValidationError("Das Geburtsdatum darf nicht in der Zukunft liegen.")
    return Member._meta.get_field(field).clean(value, member)


def own_history(member, user):
    return list(member.profile_requests.filter(requester=user).order_by(
        F("decided_at").desc(nulls_first=True), "-created_at", "-pk",
    )[:20])


def recent_decisions(member, user):
    """Bounded informational feedback, not an actionable or unread counter."""
    return list(member.profile_requests.filter(
        requester=user, outcome__in=("approved", "rejected"),
        decided_at__gte=timezone.now() - timedelta(days=30),
    ).order_by("-decided_at", "-pk")[:5])


@transaction.atomic
def submit(request, *, field, new_value, reason, expected):
    role_admin.lock_control()
    user = mfa.current_account(request, lock=True)
    member = profile.editable_member(request, user, lock=True)
    if member_admin.revision(member) != expected:
        raise ValidationError("Die Stammdaten wurden inzwischen geändert. Bitte neu laden.")
    value = _value(member, field, new_value)
    old = _text(getattr(member, field))
    if old == _text(value):
        raise ValidationError("Der vorgeschlagene Wert ist unverändert.")
    if member.profile_requests.filter(field=field, outcome="pending").exists():
        raise ValidationError("Für dieses Feld gibt es bereits einen offenen Änderungswunsch.")
    proposal = ProfileChangeRequest.objects.create(
        member=member, requester=user, field=field, old_value=old, new_value=_text(value), reason=_reason(reason),
    )
    MemberChange.objects.create(member=member, actor=user, action="profile_request",
                                details={"request": proposal.pk, "fields": [field], "reason": proposal.reason})
    return proposal


def actionable(members):
    """Pending requests within the administrator's authorized member scope."""
    return ProfileChangeRequest.objects.filter(member__in=members, outcome="pending")


def manageable(request):
    scope = member_admin.scopes(request, member_admin.MANAGE)
    if scope is not None and not scope:
        raise PermissionDenied
    return member_admin.visible_from_scopes(scope, frozenset())


@transaction.atomic
def decide(request, key, *, outcome, reason):
    role_admin.lock_control()
    actor = member_admin.actor_for(request, lock=True)
    proposal = ProfileChangeRequest.objects.select_for_update().filter(pk=key).first()
    if actor is None or proposal is None:
        raise PermissionDenied
    member = Member.objects.select_for_update().get(pk=proposal.member_id)
    if not member_admin.allowed(request, member, member_admin.MANAGE):
        raise PermissionDenied
    if proposal.outcome != "pending" or outcome not in {"approved", "rejected"}:
        raise ValidationError("Dieser Änderungswunsch ist bereits entschieden oder die Aktion ist ungültig.")
    reason = _reason(reason)
    changes = {}
    if outcome == "approved":
        if member.user_id != proposal.requester_id or not active_member(member, timezone.localdate()):
            raise ValidationError("Die Mitgliedschaft oder Kontobindung hat sich geändert. Bitte den Wunsch ablehnen.")
        value = _value(member, proposal.field, proposal.new_value)
        if _text(getattr(member, proposal.field)) != proposal.old_value:
            raise ValidationError("Das Feld wurde inzwischen geändert. Bitte den Wunsch ablehnen und neu beantragen.")
        changes = audit_history.field_changes(member, {proposal.field: value}, [proposal.field])
        setattr(member, proposal.field, value)
        member.full_clean()
        member.save(update_fields=[proposal.field])
    proposal.outcome = outcome
    proposal.decided_by = actor
    proposal.decided_at = timezone.now()
    proposal.decision_reason = reason
    proposal.save(update_fields=["outcome", "decided_by", "decided_at", "decision_reason"])
    MemberChange.objects.create(
        member=member, actor=actor, action="profile_request_" + outcome,
        details={"request": proposal.pk, "fields": [proposal.field], "changes": changes, "reason": reason},
    )
    if member.user_id == proposal.requester_id:
        from notifications import inbox

        inbox.notify_member(
            member, "profile_request_" + outcome,
            event_key=f"profile-request:{proposal.pk}:{outcome}",
        )
    return proposal


@transaction.atomic
def withdraw(request, key):
    role_admin.lock_control()
    actor = mfa.current_account(request, lock=True)
    member = profile.editable_member(request, actor, lock=True)
    proposal = ProfileChangeRequest.objects.select_for_update().filter(
        pk=key, member=member, requester=actor,
    ).first()
    if proposal is None:
        raise PermissionDenied
    if proposal.outcome != "pending":
        raise ValidationError("Nur offene Änderungswünsche können zurückgezogen werden.")
    reason = "Vom Mitglied zurückgezogen."
    proposal.outcome = "withdrawn"
    proposal.decided_by = actor
    proposal.decided_at = timezone.now()
    proposal.decision_reason = reason
    proposal.save(update_fields=["outcome", "decided_by", "decided_at", "decision_reason"])
    MemberChange.objects.create(
        member=member, actor=actor, action="profile_request_withdrawn",
        details={"request": proposal.pk, "fields": [proposal.field], "reason": reason},
    )
    return proposal
