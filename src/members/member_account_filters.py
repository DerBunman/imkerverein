"""Object-scoped account and invitation filters for the protected member list."""
from django.core.exceptions import PermissionDenied
from django.db.models import Case, CharField, Exists, OuterRef, Q, Subquery, Value, When

from accounts.models import RoleAdministration

from . import member_admin
from .models import MemberInvitation, MembershipStatusPeriod
from .selectors import effective_periods

ACCOUNT_CHOICES = (
    ("", "Alle Onlinekonten"),
    ("unbound", "Ohne Onlinekonto"),
    ("no_email", "Ohne E-Mail und Konto"),
    ("never_logged_in", "Aktiviert – noch kein Login"),
    ("logged_in", "Aktiviert – bereits angemeldet"),
    ("blocked", "Konto gesperrt"),
)
INVITATION_CHOICES = (
    ("", "Alle Einladungen"),
    ("none", "Noch nie eingeladen"),
    ("pending", "Einladung ausstehend"),
    ("expired", "Einladung abgelaufen"),
    ("accepted", "Einladung angenommen"),
    ("revoked", "Einladung widerrufen"),
)
INVITATION_LABELS = dict(INVITATION_CHOICES)


def params(data):
    return {"account": data.get("account", "")[:24], "invitation": data.get("invitation", "")[:24]}


def enabled_condition(day):
    ended = effective_periods(MembershipStatusPeriod.objects.filter(
        member_id=OuterRef("pk"), status__in=("ended", "excluded", "deceased", "dissolved"),
    ), day)
    technical_authority = RoleAdministration.objects.filter(
        user_id=OuterRef("user_id"), revoked_at__isnull=True,
    )
    return Q(user__is_active=True) & (
        (Q(archived_at__isnull=True) & ~Q(Exists(ended)))
        | Q(user__is_staff=True) | Q(user__is_superuser=True) | Q(Exists(technical_authority))
    )


def _filter_account(members, account, day):
    if not account:
        return members
    if account == "unbound":
        return members.filter(user__isnull=True)
    if account == "no_email":
        return members.filter(user__isnull=True, contact_email="")
    members = members.filter(user__isnull=False)
    enabled = enabled_condition(day)
    if account == "blocked":
        return members.exclude(enabled)
    return members.filter(enabled, user__completed_login_at__isnull=account == "never_logged_in")


def invitation_phase(invitation, now):
    if invitation is None:
        return "none"
    if invitation.revoked_at:
        return "revoked"
    if invitation.accepted_at:
        return "accepted"
    return "expired" if invitation.expires_at <= now else "pending"


def _filter_invitation(members, invitation, now):
    if not invitation:
        return members
    latest = MemberInvitation.objects.filter(member_id=OuterRef("pk")).order_by("-created_at", "-pk")
    if invitation == "none":
        return members.filter(~Exists(latest))
    phase = Case(
        When(invitation__revoked_at__isnull=False, then=Value("revoked")),
        When(invitation__accepted_at__isnull=False, then=Value("accepted")),
        When(invitation__expires_at__lte=now, then=Value("expired")),
        default=Value("pending"), output_field=CharField(),
    )
    return members.alias(
        latest_invitation_phase=Subquery(latest.annotate(phase=phase).values("phase")[:1]),
    ).filter(latest_invitation_phase=invitation)


def apply(members, filters, account_scopes, *, day, now):
    """Apply before counting/pagination; never use hidden account facts as a filter."""
    account, invitation = filters["account"], filters["invitation"]
    if not (account or invitation):
        return members
    if account_scopes is not None:
        if not account_scopes:
            raise PermissionDenied
        visible = member_admin.visible_from_scopes(account_scopes, frozenset())
        members = members.filter(pk__in=visible.values("pk"))
    if account not in dict(ACCOUNT_CHOICES) or invitation not in INVITATION_LABELS:
        return members.none()
    members = _filter_account(members, account, day)
    return _filter_invitation(members, invitation, now)
