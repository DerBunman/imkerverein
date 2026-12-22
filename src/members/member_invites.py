"""Local member-bound account invitations and login reminders, no live mail."""
from datetime import timedelta
from uuid import UUID

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Case, CharField, Exists, OuterRef, Subquery, Value, When
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from accounts import invitations, role_admin
from accounts.models import Invitation, RoleAdministration, User
from notifications import mail, outbox

from . import member_account_filters, member_admin
from .models import Member, MemberChange, MemberEmailChange, MemberInvitation
from .selectors import active_member

MAX_PER_DAY = 5


def active(member):
    return active_member(member, timezone.localdate())


def unique_address(member):
    email = User.objects.normalize_email(member.contact_email)
    return bool(member.person_kind not in {"minor", "legal"} and mail.address_allowed(email)
                and not Member.objects.exclude(pk=member.pk)
                .filter(contact_email__iexact=email).exists())


def link_usable(invitation):
    binding = MemberInvitation.objects.filter(invitation=invitation).select_related("member").first()
    if binding is None:
        # Legacy demo invitations cannot be redeemed against a member's email.
        return not Member.objects.filter(contact_email__iexact=invitation.email).exists()
    member = binding.member
    return bool(role_admin.operations_enabled()
                and member.user_id is None and active(member) and unique_address(member)
                and User.objects.normalize_email(member.contact_email) == invitation.email)


def bind_accepted(invitation, user):
    binding = MemberInvitation.objects.filter(invitation=invitation).first()
    if binding is None:
        return
    member = Member.objects.select_for_update().get(pk=binding.member_id)
    if not link_usable(invitation) or member.user_id is not None:
        raise invitations.InvitationUnavailable
    member.user = user
    member.save(update_fields=["user"])
    from accounts import member_base_role

    member_base_role.assign_member(member, binding.actor)
    MemberChange.objects.create(member=member, actor=user, action="account_activation",
                                details={"invitation": invitation.pk, "user": user.pk,
                                         "activated_by_member": True, "invited_by": binding.actor_id})


def revoke_pending(member):
    """Caller holds the shared role control lock, within its transaction."""
    ids = member.account_invitations.values_list("invitation_id", flat=True)
    return invitations.open_invitations().filter(pk__in=ids).update(revoked_at=timezone.now())


def reminder_eligible(member, verified):
    return bool(member.user_id and member.user.is_active and member.user.has_usable_password()
                and member.user.completed_login_at is None and verified
                and User.objects.normalize_email(member.contact_email) == member.user.email)


def reminder_allowed(member):
    if not reminder_eligible(member, True):
        return False
    return invitations.has_verified_email(member.user)


def eligibility(member, *, is_active, is_unique, is_claimed, is_verified, transport_ready):
    """One decision and reason for both fresh checks and read-only list facts."""
    if not is_active():
        return "", "Mitgliedschaft nicht aktiv"
    if member.person_kind in {"minor", "legal"}:
        return "", "Onlinevertretung noch nicht freigegeben"
    if not member.contact_email:
        return "", "Keine E-Mail hinterlegt"
    if not mail.address_allowed(User.objects.normalize_email(member.contact_email)):
        return "", ("Testbetrieb: nur @example.invalid" if role_admin.local_enabled()
                    else "Ungültige E-Mail-Adresse")
    if not is_unique():
        return "", "E-Mail nicht eindeutig"
    if member.user_id:
        if not member.user.is_active:
            return "", "Konto gesperrt"
        if member.user.completed_login_at is not None:
            return "", ""
        if not reminder_eligible(member, True) or not is_verified():
            return "", "Kontobindung oder E-Mail nicht verifiziert"
    elif is_claimed():
        return "", "E-Mail bereits einem Konto zugeordnet"
    if not transport_ready():
        return "", "Mailtransport nicht verfügbar"
    return ("reminder" if member.user_id else "invitation"), ""


def fresh_eligibility(member):
    return eligibility(
        member, is_active=lambda: active(member), is_unique=lambda: unique_address(member),
        is_claimed=lambda: User.objects.filter(email__iexact=member.contact_email).exists(),
        is_verified=lambda: invitations.has_verified_email(member.user),
        transport_ready=mail.transport_ready,
    )


def action_for(member):
    return fresh_eligibility(member)[0]


def blocked_reason(member):
    return fresh_eligibility(member)[1]


def state(member):
    binding = member.account_invitations.select_related("invitation", "mail_event").defer(
        "mail_event__encrypted_payload",
    ).order_by("-created_at", "-pk").first()
    invite = binding.invitation if binding else None
    job = binding.mail_event if binding else None
    action, reason = fresh_eligibility(member)
    from .selectors import account_login_allowed

    enabled = bool(member.user_id and member.user.is_active and account_login_allowed(member.user))
    return present_state(member, invite, job, enabled, action,
                         reason, timezone.now())


def present_state(member, invite, job, enabled, action, reason, now):
    if member.user_id:
        label = "Konto aktiviert" if enabled else "Konto gesperrt"
        tone = "success" if enabled else "error"
        icon = "user-check" if enabled else "lock"
        if enabled and member.user.completed_login_at is None:
            label = "Aktiviert – noch kein bestätigter Login"
    elif not member.contact_email:
        label, tone, icon = "Keine E-Mail hinterlegt", "warning", "mail-off"
    elif invite and not invite.revoked_at and not invite.accepted_at:
        if invite.expires_at <= now:
            label, tone, icon = "Einladung abgelaufen", "error", "clock"
        else:
            label, tone, icon = "Einladung ausstehend", "warning", "mail-open"
    else:
        label, tone, icon = "Kein Onlinekonto", "neutral", "user-x"
    return {"label": label, "tone": tone, "icon": icon, "action": action, "invite": invite,
            "blocked_reason": reason,
            "activation": invite.accepted_at if invite and member.user_id == invite.accepted_user_id else None,
            "invitation_label": member_account_filters.INVITATION_LABELS[
                member_account_filters.invitation_phase(invite, now)
            ],
            "mail_state": job.get_state_display() if job else "",
            "mail_accepted_at": job.updated_at if job and job.state == "sent" else None,
            "button": "Anmeldeerinnerung senden" if action == "reminder" else
            ("Einladung erneut senden" if invite else "Kontoeinladung senden")}


def list_eligibility(member, snapshot, facts, ready):
    status = snapshot["status"]
    return eligibility(
        member,
        is_active=lambda: bool(not member.archived_at and snapshot["membership"] and status
                               and status.status == "active"),
        is_unique=lambda: not facts["duplicate_address"],
        is_claimed=lambda: facts["claimed_address"],
        is_verified=lambda: (facts["latest_email"] == member.user.email
                             if facts["latest_email"] is not None else facts["accepted_email"]),
        transport_ready=lambda: ready,
    )


def list_states(members, snapshots):
    """Account-status display only. Send/delivery still recheck fresh facts under locks."""
    if not members:
        return {}
    keys = [member.pk for member in members]
    # Normalize with the same Python function as the mutation path. Preserve DB iexact
    # matching semantics (including legacy whitespace) instead of guessing in Python.
    normalized = Case(*[
        When(pk=member.pk, then=Value(User.objects.normalize_email(member.contact_email)))
        for member in members
    ], output_field=CharField())
    latest_email = MemberEmailChange.objects.filter(
        user_id=OuterRef("user_id"), member__user_id=OuterRef("user_id"), completed_at__isnull=False,
    ).order_by("-completed_at", "-pk").values("new_email")[:1]
    facts = {row["pk"]: row for row in Member.objects.filter(pk__in=keys).annotate(
        normalized_contact=normalized,
        duplicate_address=Exists(Member.objects.exclude(pk=OuterRef("pk")).filter(
            contact_email__iexact=OuterRef("normalized_contact"),
        )),
        claimed_address=Exists(User.objects.filter(email__iexact=OuterRef("contact_email"))),
        technical_authority=Exists(RoleAdministration.objects.filter(
            user_id=OuterRef("user_id"), revoked_at__isnull=True,
        )),
        latest_email=Subquery(latest_email),
        accepted_email=Exists(Invitation.objects.filter(
            accepted_user_id=OuterRef("user_id"), email=OuterRef("user__email"), accepted_at__isnull=False,
        )),
    ).values("pk", "duplicate_address", "claimed_address", "technical_authority", "latest_email", "accepted_email")}
    bindings = {binding.member_id: binding for binding in MemberInvitation.objects.filter(
        member_id__in=keys,
    ).select_related("invitation", "mail_event").defer(
        "mail_event__encrypted_payload",
    ).order_by("member_id", "-created_at", "-pk").distinct("member_id")}
    ready = mail.transport_ready()
    now = timezone.now()
    states = {}
    for member in members:
        binding = bindings.get(member.pk)
        invite = binding.invitation if binding else None
        job = binding.mail_event if binding else None
        snapshot, row = snapshots[member.pk], facts[member.pk]
        status = snapshot["status"]
        enabled = bool(member.user_id and member.user.is_active and (
            (not member.archived_at and (status is None or status.status not in {"ended", "excluded", "deceased", "dissolved"}))
            or member.user.is_staff or member.user.is_superuser or row["technical_authority"]
        ))
        action, reason = list_eligibility(member, snapshot, row, ready)
        states[member.pk] = present_state(member, invite, job, enabled, action, reason, now)
    return states


@sensitive_variables()
@transaction.atomic
def send(request, key, *, expected_action=None):
    role_admin.lock_control()
    actor = member_admin.actor_for(request, lock=True)
    member = Member.objects.select_for_update().filter(pk=key).first()
    if actor is None or member is None or not member_admin.can_invite(request, member):
        raise PermissionDenied
    action = action_for(member)
    if expected_action and action != expected_action:
        raise ValidationError("Kontostatus wurde geändert. Bitte Auswahl erneut prüfen.")
    if not action:
        raise ValidationError("Kein Versand möglich. Aktive Mitgliedschaft und eindeutige Testadresse erforderlich; bestehende Konten nicht überschreiben.")
    since = timezone.now() - timedelta(days=1)
    if member.changes.filter(action__in=["invitation", "login_reminder"], created_at__gte=since).count() >= MAX_PER_DAY:
        raise ValidationError("Versandlimit erreicht. Bitte später erneut versuchen.")
    if action == "reminder":
        event = outbox.enqueue_member_mail(member, kind="reminder")
        MemberChange.objects.create(member=member, actor=actor, action="login_reminder",
                                    details={"event": str(event.pk)})
        return
    revoked_count = revoke_pending(member)
    try:
        invite, token = invitations.issue(member.contact_email, member_bound=True)
    except invitations.InvitationUnavailable as error:
        raise ValidationError("Für diese Adresse ist keine Einladung möglich.") from error
    binding = MemberInvitation.objects.create(member=member, invitation=invite, actor=actor)
    binding.mail_event = outbox.enqueue_member_mail(member, kind="invitation", invitation=invite, token=token)
    binding.save(update_fields=["mail_event"])
    MemberChange.objects.create(member=member, actor=actor, action="invitation", details={"invitation": invite.pk, "expires_at": invite.expires_at.isoformat(),
                                         "revoked_count": revoked_count})


@sensitive_variables()
def delivery_allowed(payload):
    member = Member.objects.filter(pk=payload["member_id"]).select_related("user").first()
    if member is None or not role_admin.operations_enabled() or not mail.transport_ready():
        return False
    if not active(member) or not unique_address(member):
        return False
    if payload["recipients"] != [User.objects.normalize_email(member.contact_email)]:
        return False
    if payload["kind"] == "reminder":
        return reminder_allowed(member)
    if payload["kind"] != "invitation":
        return False
    path = payload["context"]["path"]
    token = path.rstrip("/").rsplit("/", 1)[-1]
    invite = invitations.usable(invitations.token_digest(token))
    return bool(invite and invite.pk == payload["invitation_id"]
                and MemberInvitation.objects.filter(member=member, invitation=invite).exists())


@transaction.atomic
def send_selected(request, selected, *, confirmed):
    """Bounded atomic batch; all targets and expected actions are rechecked."""
    if member_admin.actor_for(request) is None:
        raise PermissionDenied
    if not confirmed or not 1 <= len(selected) <= 25:
        raise ValidationError("Bitte bis zu 25 Mitglieder auswählen und den Versand bestätigen.")
    actions = {}
    for value in selected:
        try:
            raw_id, action = value.split(":", 1)
            key = UUID(raw_id)
        except (ValueError, AttributeError) as error:
            raise ValidationError("Ungültige Auswahl.") from error
        if key in actions or action not in {"invitation", "reminder"}:
            raise ValidationError("Ungültige Auswahl.")
        actions[key] = action
    role_admin.lock_control()
    for key in sorted(actions):
        send(request, key, expected_action=actions[key])
    return len(actions)
