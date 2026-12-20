"""Recipient planning, deduplication and fresh revalidation for #48.

Circulars are mandatory notices (owner decision 2026-12-20): candidates are
either all members or the union of explicitly selected active, non-archived
roles. Only active, non-archived members (for roles additionally bound to an
active account with a valid active role assignment) with a usable address are
eligible. Role membership identifies the member through that active account
binding; delivery always uses the valid member contact address
(``Member.contact_email``), not the account login address. A differing account
address does not invent a verification or block delivery to the valid member
contact address. Addresses are normalized and deduplicated; previews expose
only aggregated counts and reasons, never names or addresses.
"""
import json
from collections import Counter
from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db.models import Exists, OuterRef, Q
from django.db.models.functions import Lower, Trim
from django.utils import timezone
from django.utils.crypto import constant_time_compare

from accounts.models import Role, RoleAssignment
from members.models import Member, Membership, MembershipStatusPeriod
from notifications import mail, outbox

from .models import EXCLUSION_LABEL_MAP, EXCLUSION_REASONS, Circular

REASON_ORDER = (*EXCLUSION_REASONS,)
ELIGIBLE = ""
ROLE_UNAVAILABLE = "role_unavailable"
MAX_EMAIL_LENGTH = 254
CONTROL_LOW = 32
ASCII_DELETE = 127


@dataclass(frozen=True)
class RecipientPlan:
    mode: str
    recipients: tuple[dict, ...]
    roles: tuple[dict, ...]
    excluded: dict
    excluded_total: int
    recipient_digest: str

    @property
    def recipient_count(self):
        return len(self.recipients)


def active_roles():
    return Role.objects.filter(is_active=True, archived_at__isnull=True).order_by("name", "pk")


def resolve_roles(role_ids):
    if not isinstance(role_ids, (list, tuple, set, frozenset)):
        raise ValidationError("Ungültige Rollenauswahl.")
    keys = []
    for value in role_ids:
        key = value.pk if hasattr(value, "pk") else value
        if key in (None, ""):
            raise ValidationError("Bitte nur aktive, nicht archivierte Rollen auswählen.")
        keys.append(key)
    keys = list(dict.fromkeys(keys))
    if not keys:
        raise ValidationError("Bitte mindestens eine aktive Rolle auswählen.")
    try:
        rows = list(Role.objects.filter(pk__in=keys).order_by("name", "pk"))
    except (ValueError, TypeError):
        raise ValidationError("Bitte nur aktive, nicht archivierte Rollen auswählen.") from None
    if (
        len(rows) != len(keys)
        or any(not role.is_active or role.archived_at is not None for role in rows)
    ):
        raise ValidationError("Bitte nur aktive, nicht archivierte Rollen auswählen.")
    return rows


def circular_roles(circular):
    roles = list(circular.roles.all().order_by("name", "pk"))
    if circular.recipient_mode == Circular.RecipientMode.ROLES:
        if not roles:
            raise ValidationError("Bitte mindestens eine aktive Rolle auswählen.")
        if any(not role.is_active or role.archived_at is not None for role in roles):
            raise ValidationError(
                "Mindestens eine ausgewählte Rolle ist nicht mehr aktiv oder archiviert. "
                "Bitte die Rollenauswahl anpassen."
            )
    return roles


def _annotated_members(queryset, today):
    active_membership = Membership.objects.filter(
        member_id=OuterRef("pk"), valid_from__lte=today,
    ).filter(Q(valid_until__isnull=True) | Q(valid_until__gt=today))
    active_status = MembershipStatusPeriod.objects.filter(
        member_id=OuterRef("pk"), status="active", valid_from__lte=today,
    ).filter(Q(valid_until__isnull=True) | Q(valid_until__gt=today))
    return queryset.annotate(
        _has_active_membership=Exists(active_membership),
        _has_active_status=Exists(active_status),
    )


MEMBER_FIELDS = (
    "pk", "user_id", "contact_email", "archived_at", "member_number",
    "_has_active_membership", "_has_active_status",
)


def member_rows(member_ids, today=None):
    today = today or timezone.localdate()
    ids = list(dict.fromkeys(member_ids))
    if not ids:
        return {}
    queryset = _annotated_members(Member.objects.filter(pk__in=ids), today)
    return {row["pk"]: row for row in queryset.values(*MEMBER_FIELDS)}


def normalized_address(value):
    return (value or "").strip().lower()


def _invalid_email(normalized):
    if len(normalized) > MAX_EMAIL_LENGTH or any(
        ord(char) < CONTROL_LOW or ord(char) == ASCII_DELETE for char in normalized
    ):
        return True
    try:
        validate_email(normalized)
    except ValidationError:
        return True
    return False


def member_reason(row):
    if row["archived_at"] is not None:
        return "archived_member"
    if not (row["_has_active_membership"] and row["_has_active_status"]):
        return "inactive_member"
    raw = (row["contact_email"] or "").strip()
    if not raw:
        return "missing_email"
    normalized = raw.lower()
    if _invalid_email(normalized):
        return "invalid_email"
    if not mail.synthetic_address(normalized):
        return "unsupported_email"
    return ELIGIBLE


def revalidation_reason(row, expected_digest):
    if row is None:
        return "inactive_member"
    reason = member_reason(row)
    if reason:
        return reason
    digest = outbox.digest(normalized_address(row["contact_email"]), "circular.recipient")
    if not constant_time_compare(digest, expected_digest):
        return "email_changed"
    return ELIGIBLE


def _excluded_dict(counter):
    return {reason: counter[reason] for reason in REASON_ORDER if counter.get(reason)}


def canonical_roles_snapshot(roles_snapshot, recipient_mode):
    if recipient_mode not in dict(Circular.RecipientMode.choices):
        raise ValidationError("Ungültige Empfängerauswahl.")
    if not isinstance(roles_snapshot, list):
        raise ValidationError("Ungültiger Rollen-Snapshot.")
    normalized = []
    for row in roles_snapshot:
        if not isinstance(row, dict):
            raise ValidationError("Ungültiger Rollen-Snapshot.")
        role_id = row.get("id")
        name = row.get("name")
        count = row.get("recipient_count")
        if (
            isinstance(role_id, bool) or not isinstance(role_id, (str, int))
            or not str(role_id).strip()
            or not isinstance(name, str) or not name
            or isinstance(count, bool) or not isinstance(count, int) or count < 0
        ):
            raise ValidationError("Ungültiger Rollen-Snapshot.")
        normalized.append({
            "id": str(role_id), "name": name, "recipient_count": count,
        })
    if recipient_mode == Circular.RecipientMode.ALL_ACTIVE and normalized:
        raise ValidationError("Ungültiger Rollen-Snapshot.")
    if recipient_mode == Circular.RecipientMode.ROLES and not normalized:
        raise ValidationError("Ungültiger Rollen-Snapshot.")
    return normalized


def recipient_scope_digest(recipient_mode, roles_snapshot):
    normalized = canonical_roles_snapshot(roles_snapshot, recipient_mode)
    payload = json.dumps(
        {"mode": recipient_mode, "roles": normalized},
        sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    )
    return outbox.digest(payload, "circular.scope")


def recipient_set_digest(entries, *, recipient_mode, roles_snapshot):
    normalized = canonical_roles_snapshot(roles_snapshot, recipient_mode)
    payload = json.dumps(
        {
            "mode": recipient_mode,
            "roles": normalized,
            "recipients": [
                [str(entry["member_id"]), entry["email_digest"]]
                for entry in entries
            ],
        },
        sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    )
    return outbox.digest(payload, "circular.recipients")


def _plan(mode, entries, roles, excluded):
    ordered = tuple({
        **entry, "position": position,
    } for position, entry in enumerate(entries))
    normalized_roles = canonical_roles_snapshot(list(roles), mode)
    return RecipientPlan(
        mode=mode,
        recipients=ordered,
        roles=tuple(normalized_roles),
        excluded=_excluded_dict(excluded),
        excluded_total=sum(excluded.values()),
        recipient_digest=recipient_set_digest(
            ordered, recipient_mode=mode, roles_snapshot=normalized_roles,
        ),
    )


def _all_active_plan(today):
    queryset = _annotated_members(Member.objects.all(), today)
    rows = queryset.order_by(
        Lower(Trim("contact_email")), "member_number", "pk",
    ).values(*MEMBER_FIELDS)
    excluded = Counter()
    seen = set()
    entries = []
    for row in rows.iterator(chunk_size=1000):
        reason = member_reason(row)
        if reason:
            excluded[reason] += 1
            continue
        normalized = normalized_address(row["contact_email"])
        if normalized in seen:
            excluded["duplicate_email"] += 1
            continue
        seen.add(normalized)
        entries.append({
            "member_id": row["pk"],
            "email_digest": outbox.digest(normalized, "circular.recipient"),
        })
    return _plan(Circular.RecipientMode.ALL_ACTIVE, entries, [], excluded)


def dispatch_role_ids(dispatch):
    """Bound role UUIDs from the immutable snapshot; None for all-active mode."""
    if dispatch.recipient_mode != Circular.RecipientMode.ROLES:
        return None
    snapshot = dispatch.roles_snapshot
    if not isinstance(snapshot, list):
        return frozenset()
    role_ids = set()
    for row in snapshot:
        if not isinstance(row, dict) or isinstance(row.get("id"), bool):
            return frozenset()
        try:
            role_id = int(row.get("id"))
        except (ValueError, TypeError):
            return frozenset()
        if role_id < 1:
            return frozenset()
        role_ids.add(role_id)
    return frozenset(role_ids)


def eligible_role_users(role_ids, user_ids):
    """Active selected-role assignments within their valid interval for accounts."""
    if not role_ids:
        return set()
    ids = {user_id for user_id in user_ids if user_id is not None}
    if not ids:
        return set()
    now = timezone.now()
    active = (
        Q(valid_from__lte=now, revoked_at__isnull=True)
        & (Q(valid_until__isnull=True) | Q(valid_until__gt=now))
    )
    return set(RoleAssignment.objects.filter(
        active, role_id__in=role_ids, user_id__in=ids,
        role__is_active=True, role__archived_at__isnull=True,
        user__is_active=True,
    ).values_list("user_id", flat=True).distinct())


def role_revalidation_reason(row, role_ids):
    if row is None or not row.get("user_id") or not role_ids:
        return ROLE_UNAVAILABLE
    if row["user_id"] in eligible_role_users(role_ids, [row["user_id"]]):
        return ELIGIBLE
    return ROLE_UNAVAILABLE


def _role_assignment_maps(roles):
    now = timezone.now()
    active = (
        Q(valid_from__lte=now, revoked_at__isnull=True)
        & (Q(valid_until__isnull=True) | Q(valid_until__gt=now))
    )
    role_ids = [role.pk for role in roles]
    role_users = {role.pk: set() for role in roles}
    users = {}
    assignments = RoleAssignment.objects.filter(
        active, role_id__in=role_ids, role__is_active=True, role__archived_at__isnull=True,
    ).values_list("role_id", "user_id", "user__is_active").distinct()
    for role_id, user_id, user_active in assignments.iterator(chunk_size=1000):
        if role_id not in role_users or user_id is None:
            continue
        role_users[role_id].add(user_id)
        users[user_id] = bool(user_active)
    return role_users, users


def _eligible_role_users(users, today, excluded):
    member_by_user = {}
    if users:
        queryset = _annotated_members(Member.objects.filter(user_id__in=users.keys()), today)
        for row in queryset.values(*MEMBER_FIELDS).iterator(chunk_size=1000):
            member_by_user[row["user_id"]] = row
    eligible_by_user = {}
    for user_id, user_active in users.items():
        if not user_active:
            excluded["inactive_account"] += 1
            continue
        row = member_by_user.get(user_id)
        if row is None:
            excluded["unbound_account"] += 1
            continue
        reason = member_reason(row)
        if reason:
            excluded[reason] += 1
            continue
        normalized = normalized_address(row["contact_email"])
        eligible_by_user[user_id] = (
            normalized,
            outbox.digest(normalized, "circular.recipient"),
            row["member_number"],
            row["pk"],
        )
    return eligible_by_user


def _deduplicated_entries(eligible_by_user, excluded):
    ordered_users = sorted(
        eligible_by_user.items(),
        key=lambda item: (item[1][0], item[1][2], str(item[1][3]), item[0]),
    )
    seen = set()
    entries = []
    for _user_id, (normalized, digest, _number, member_id) in ordered_users:
        if normalized in seen:
            excluded["duplicate_email"] += 1
            continue
        seen.add(normalized)
        entries.append({"member_id": member_id, "email_digest": digest})
    return entries


def _role_counts(roles, role_users, eligible_by_user):
    role_counts = []
    for role in roles:
        addresses = {
            eligible_by_user[user_id][0]
            for user_id in role_users[role.pk]
            if user_id in eligible_by_user
        }
        role_counts.append({
            "id": str(role.pk), "name": role.name, "recipient_count": len(addresses),
        })
    return role_counts


def _roles_plan(roles, today):
    role_users, users = _role_assignment_maps(roles)
    excluded = Counter()
    eligible_by_user = _eligible_role_users(users, today, excluded)
    entries = _deduplicated_entries(eligible_by_user, excluded)
    role_counts = _role_counts(roles, role_users, eligible_by_user)
    return _plan(Circular.RecipientMode.ROLES, entries, role_counts, excluded)


def compute_plan(mode, roles):
    if mode not in dict(Circular.RecipientMode.choices):
        raise ValidationError("Ungültige Empfängerauswahl.")
    today = timezone.localdate()
    if mode == Circular.RecipientMode.ALL_ACTIVE:
        return _all_active_plan(today)
    return _roles_plan(roles, today)


def plan_summary(plan):
    """Presentation-safe aggregate view; never contains recipient identities."""
    return {
        "mode": plan.mode,
        "recipient_count": plan.recipient_count,
        "roles": list(plan.roles),
        "excluded": [
            {"reason": reason, "label": EXCLUSION_LABEL_MAP[reason], "count": count}
            for reason, count in plan.excluded.items()
        ],
        "excluded_total": plan.excluded_total,
        "excluded_by_reason": plan.excluded,
    }
