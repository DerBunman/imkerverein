"""Central bounded in-app notification service (#125).

Notifications store only an allowlisted kind, a server-side HMAC dedup key and a
typed target reference. Titles/descriptions are rendered from the fixed catalog
(no user content or PII in the database). Targets are resolved and authorized
afresh on every render; read status is never an authorization fact.

Recipients are limited to active, bound members with an active online account.
Hooks run inside the successful domain transaction, are idempotent per event and
never duplicate the existing mail outbox or separate portal tasks.
"""
import re
from uuid import UUID

from django.contrib.auth.hashers import UNUSABLE_PASSWORD_PREFIX
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, F, Q, Window
from django.db.models.functions import RowNumber
from django.urls import reverse
from django.utils import timezone

from accounts import mfa, role_admin
from accounts.models import User
from members.selectors import bound_account_state

from . import outbox
from .models import (
    NOTIFICATION_KINDS,
    ROUTE_TARGET_KINDS,
    InAppNotification,
    InAppNotificationAudit,
)

MAX_PER_USER = 200
MAX_TOMBSTONES_PER_USER = 200
PRUNE_BATCH = 500
YEAR_MIN = 1900
YEAR_MAX = 9999
PROFILE_TARGET_KINDS = frozenset({
    "profile", "profile_requests", "fees_own", "fee_assessment", "colony_year",
})
EQUIPMENT_TARGET_KINDS = frozenset({"equipment_reservation", "equipment_loan"})
UUID_TARGET_KINDS = frozenset({
    "event", "equipment_reservation", "equipment_loan", "order",
})
YEAR_TARGET_KINDS = frozenset({"fee_assessment", "colony_year"})
YEAR_PATTERN = re.compile(r"[0-9]{4}")

KIND_TARGETS = {
    "application_approved": "profile",
    "application_rejected": "profile",
    "profile_request_approved": "profile_requests",
    "profile_request_rejected": "profile_requests",
    "membership_type_changed": "profile",
    "membership_rejoined": "profile",
    "membership_ended": "profile",
    "membership_corrected": "profile",
    "fee_assessment_issued": "fee_assessment",
    "fee_correction_billed": "fee_assessment",
    "fee_change_approved": "colony_year",
    "fee_change_rejected": "colony_year",
    "event_registration_confirmed": "event",
    "event_registration_waiting": "event",
    "event_confirmed": "event",
    "event_promoted": "event",
    "event_registration_cancelled": "event",
    "event_removed": "event",
    "event_cancelled": "event",
    "event_changed": "event",
    "event_reminder": "event",
    "equipment_reservation_confirmed": "equipment_reservation",
    "equipment_reservation_rejected": "equipment_reservation",
    "equipment_reservation_cancelled": "equipment_reservation",
    "equipment_extension_approved": "equipment_reservation",
    "equipment_extension_rejected": "equipment_reservation",
    "equipment_loan_issued": "equipment_loan",
    "equipment_loan_returned": "equipment_loan",
    "equipment_loan_extension_approved": "equipment_loan",
    "equipment_loan_extension_rejected": "equipment_loan",
    "equipment_loan_due_soon": "equipment_loan",
    "equipment_loan_overdue": "equipment_loan",
    "order_confirmed": "order",
    "order_cancelled": "order",
    "order_pickup_ready": "order",
    "circular_notice": "notification_center",
}

KIND_DESCRIPTIONS = {
    "application_approved": "Dein Mitgliedsantrag wurde angenommen. Weitere Schritte werden über dein Konto abgewickelt.",
    "application_rejected": "Dein Mitgliedsantrag wurde abgelehnt.",
    "profile_request_approved": "Dein Änderungswunsch wurde genehmigt.",
    "profile_request_rejected": "Dein Änderungswunsch wurde abgelehnt.",
    "membership_type_changed": "Dein Mitgliedschaftstyp wurde aktualisiert.",
    "membership_rejoined": "Deine Wiederaufnahme wurde dokumentiert.",
    "membership_ended": "Dein Mitgliedschaftsende wurde vorgemerkt.",
    "membership_corrected": "Ein Eintrag zu deiner Mitgliedschaft wurde korrigiert.",
    "fee_assessment_issued": "Eine neue Jahresabrechnung steht unter „Meine Beiträge“ bereit.",
    "fee_correction_billed": "Eine korrigierte Jahresabrechnung steht unter „Meine Beiträge“ bereit.",
    "fee_change_approved": "Dein Änderungsantrag zur Jahresmeldung wurde freigegeben.",
    "fee_change_rejected": "Dein Änderungsantrag zur Jahresmeldung wurde abgelehnt.",
    "event_registration_confirmed": "Deine Anmeldung zum Termin ist bestätigt.",
    "event_registration_waiting": "Du stehst auf der Warteliste für den Termin.",
    "event_confirmed": "Deine Teilnahme am Termin wurde bestätigt.",
    "event_promoted": "Du bist von der Warteliste nachgerückt.",
    "event_registration_cancelled": "Deine Terminanmeldung wurde abgesagt.",
    "event_removed": "Du wurdest vom Termin abgemeldet.",
    "event_cancelled": "Ein Termin deiner Anmeldung wurde abgesagt.",
    "event_changed": "Ein Termin deiner Anmeldung wurde geändert.",
    "event_reminder": "Erinnerung an deinen anstehenden Termin.",
    "equipment_reservation_confirmed": "Deine Gerätereservierung wurde bestätigt.",
    "equipment_reservation_rejected": "Deine Gerätereservierung wurde abgelehnt.",
    "equipment_reservation_cancelled": "Deine Gerätereservierung wurde storniert.",
    "equipment_extension_approved": "Deine Reservierungsverlängerung wurde genehmigt.",
    "equipment_extension_rejected": "Deine Reservierungsverlängerung wurde abgelehnt.",
    "equipment_loan_issued": "Ein Gerät wurde für dich ausgegeben.",
    "equipment_loan_returned": "Die Rückgabe des Geräts wurde dokumentiert.",
    "equipment_loan_extension_approved": "Deine Leihverlängerung wurde genehmigt.",
    "equipment_loan_extension_rejected": "Deine Leihverlängerung wurde abgelehnt.",
    "equipment_loan_due_soon": "Die Rückgabe des ausgeliehenen Geräts steht an.",
    "equipment_loan_overdue": "Die Rückgabe des ausgeliehenen Geräts ist überfällig.",
    "order_confirmed": "Deine Bestellung wurde bestätigt.",
    "order_cancelled": "Deine Bestellung wurde storniert.",
    "order_pickup_ready": "Deine Bestellung ist abholbereit.",
    "circular_notice": "Ein neues Rundschreiben des Vereins wurde versendet. Der Inhalt wird weiterhin per E-Mail zugestellt.",
}

KIND_ICONS = {
    "application_approved": "check-circle",
    "application_rejected": "user-x",
    "profile_request_approved": "check-circle",
    "profile_request_rejected": "user-x",
    "membership_type_changed": "member",
    "membership_rejoined": "user-check",
    "membership_ended": "clock",
    "membership_corrected": "edit",
    "fee_assessment_issued": "file",
    "fee_correction_billed": "file",
    "fee_change_approved": "check-circle",
    "fee_change_rejected": "clock",
    "event_registration_confirmed": "calendar",
    "event_registration_waiting": "clock",
    "event_confirmed": "check-circle",
    "event_promoted": "calendar",
    "event_registration_cancelled": "calendar",
    "event_removed": "calendar",
    "event_cancelled": "alert-circle",
    "event_changed": "edit",
    "event_reminder": "clock",
    "equipment_reservation_confirmed": "wrench",
    "equipment_reservation_rejected": "wrench",
    "equipment_reservation_cancelled": "wrench",
    "equipment_extension_approved": "check-circle",
    "equipment_extension_rejected": "clock",
    "equipment_loan_issued": "wrench",
    "equipment_loan_returned": "check-circle",
    "equipment_loan_extension_approved": "check-circle",
    "equipment_loan_extension_rejected": "clock",
    "equipment_loan_due_soon": "clock",
    "equipment_loan_overdue": "alert-circle",
    "order_confirmed": "check-circle",
    "order_cancelled": "tag",
    "order_pickup_ready": "honey",
    "circular_notice": "mail",
}


def _target_id(kind, target_id):
    expected = KIND_TARGETS[kind]
    if expected in ROUTE_TARGET_KINDS:
        if target_id not in ("", None):
            raise ValueError("Routing target must not carry an object id.")
        return ""
    if not isinstance(target_id, str) or not target_id:
        raise ValueError("Object target requires an id.")
    if expected in UUID_TARGET_KINDS:
        return str(UUID(target_id))
    if expected in YEAR_TARGET_KINDS:
        if YEAR_PATTERN.fullmatch(target_id) is None or not YEAR_MIN <= int(target_id) <= YEAR_MAX:
            raise ValueError("Invalid year target.")
        return target_id
    raise ValueError("Unknown target kind.")


def event_digest(event_key):
    if not isinstance(event_key, str) or not event_key:
        raise ValueError("Domain event key is required.")
    return outbox.digest(event_key, "inapp.notification")


def _audit_entries(pairs, action):
    """Build minimal audit rows for ``(user_id, notification_id)`` pairs."""
    return [
        InAppNotificationAudit(
            user_id=user_id, notification_id=notification_id, action=action,
        )
        for user_id, notification_id in pairs
    ]


def _audit_pairs(pairs, action):
    if not pairs:
        return
    InAppNotificationAudit.objects.bulk_create(
        _audit_entries(pairs, action), ignore_conflicts=True, batch_size=PRUNE_BATCH,
    )


@transaction.atomic
def record(user, kind, *, target_id="", event_key):
    """Create one idempotent notification and enforce the per-user bound.

    A hidden tombstone keeps the per-user event identity so replaying a pruned
    or removed event never creates a second visible/unread notice or audit row.
    """
    if not isinstance(kind, str) or kind not in NOTIFICATION_KINDS:
        raise ValueError("Unknown notification kind.")
    if user is None or not getattr(user, "pk", None):
        return None
    if not getattr(user, "is_active", False) or not user.has_usable_password():
        return None
    normalized_target = _target_id(kind, target_id)
    digest = event_digest(event_key)
    notification, created = InAppNotification.objects.get_or_create(
        user_id=user.pk,
        dedup_key=digest,
        defaults={
            "kind": kind,
            "target_kind": KIND_TARGETS[kind],
            "target_id": normalized_target,
        },
    )
    if created:
        _audit_pairs([(user.pk, notification.pk)], InAppNotificationAudit.Action.CREATE)
        prune_user(user.pk)
    return notification


def _prune_tombstones(user_ids):
    """Trim hidden tombstones to the newest limit in bounded batches."""
    ids = [int(value) for value in dict.fromkeys(user_ids) if value is not None]
    if not ids:
        return
    for offset in range(0, len(ids), PRUNE_BATCH):
        chunk = ids[offset:offset + PRUNE_BATCH]
        ranked = InAppNotification.objects.filter(
            user_id__in=chunk, hidden_at__isnull=False,
        ).annotate(
            tombstone_rank=Window(
                expression=RowNumber(),
                partition_by=[F("user_id")],
                order_by=[
                    F("hidden_at").desc(), F("created_at").desc(), F("pk").desc(),
                ],
            ),
        ).filter(tombstone_rank__gt=MAX_TOMBSTONES_PER_USER).values_list("pk", flat=True)
        extra = list(ranked)
        if extra:
            InAppNotification.objects.filter(pk__in=extra).delete()


@transaction.atomic
def prune_user(user_id):
    rows = list(InAppNotification.objects.filter(
        user_id=user_id, hidden_at__isnull=True,
    ).order_by("-created_at", "-pk").values_list("pk", flat=True)[:MAX_PER_USER + 1])
    if len(rows) <= MAX_PER_USER:
        return
    extra = list(InAppNotification.objects.filter(
        user_id=user_id, hidden_at__isnull=True,
    ).exclude(pk__in=rows[:MAX_PER_USER]).values_list("pk", flat=True))
    if not extra:
        return
    InAppNotification.objects.filter(pk__in=extra).update(hidden_at=timezone.now())
    _audit_pairs(
        [(user_id, pk) for pk in extra], InAppNotificationAudit.Action.PRUNE,
    )
    _prune_tombstones([user_id])


def _hide_targets(targets, action):
    now = timezone.now()
    InAppNotification.objects.filter(pk__in=[pk for pk, _user_id in targets]).update(
        hidden_at=now,
    )
    _audit_pairs([(uid, pk) for pk, uid in targets], action)
    _prune_tombstones([uid for _pk, uid in targets])


@transaction.atomic
def remove_event_reminders(event_id, *, user_id=None, action=InAppNotificationAudit.Action.CANCEL):
    """Hide stale optional event reminders and append an audit action."""
    rows = InAppNotification.objects.filter(
        kind="event_reminder", target_kind="event", target_id=str(event_id),
        hidden_at__isnull=True,
    )
    if user_id is not None:
        rows = rows.filter(user_id=user_id)
    targets = list(rows.select_for_update().values_list("pk", "user_id"))
    if not targets:
        return 0
    _hide_targets(targets, action)
    return len(targets)


@transaction.atomic
def remove_optional_reminders_for_user(user, *, action=InAppNotificationAudit.Action.OPT_OUT):
    targets = list(InAppNotification.objects.filter(
        user_id=user.pk, kind="event_reminder", hidden_at__isnull=True,
    ).select_for_update().values_list("pk", "user_id"))
    if not targets:
        return 0
    _hide_targets(targets, action)
    return len(targets)


def prune_users(user_ids):
    """Bound each affected account to the newest MAX_PER_USER visible rows."""
    ids = [int(value) for value in dict.fromkeys(user_ids) if value is not None]
    if not ids:
        return
    for offset in range(0, len(ids), PRUNE_BATCH):
        chunk = ids[offset:offset + PRUNE_BATCH]
        overflowing = InAppNotification.objects.filter(
            user_id__in=chunk, hidden_at__isnull=True,
        ).values("user_id").annotate(total=Count("pk")).filter(
            total__gt=MAX_PER_USER,
        ).values_list("user_id", flat=True)
        for user_id in list(overflowing):
            prune_user(user_id)


def recipient_user(member):
    """Active bound member behind an active, usable online account."""
    if member is None or not getattr(member, "pk", None) or not member.user_id or member.archived_at:
        return None
    user = getattr(member, "user", None)
    if user is None or not user.is_active or not user.has_usable_password():
        return None
    allowed, active_bound = bound_account_state(user, timezone.localdate())
    if not allowed or not active_bound:
        return None
    return user


def notify_member(member, kind, *, target_id="", event_key):
    """Notify a bound member account after a successful domain event."""
    user = recipient_user(member)
    if user is None:
        return None
    return record(user, kind, target_id=target_id, event_key=event_key)


@transaction.atomic
def notify_circular_dispatch(dispatch):
    """General circular hint for confirmed dispatches to active online accounts.

    No subject, body, recipient or mail payload is stored or shown. The notice
    links only to the notification center and never duplicates the e-mail send.
    """
    from circulars import recipients as circular_recipients
    from circulars.models import CircularRecipient

    member_ids = list(CircularRecipient.objects.filter(
        dispatch_id=dispatch.pk,
    ).order_by("position").values_list("member_id", flat=True))
    if not member_ids:
        return 0
    created_total = 0
    notified_users = []
    for offset in range(0, len(member_ids), PRUNE_BATCH):
        chunk = member_ids[offset:offset + PRUNE_BATCH]
        rows = circular_recipients.member_rows(chunk, timezone.localdate())
        user_ids = sorted({
            row["user_id"] for row in rows.values()
            if row["user_id"] and row["archived_at"] is None
            and row["_has_active_membership"] and row["_has_active_status"]
        })
        if not user_ids:
            continue
        users = list(User.objects.filter(
            pk__in=user_ids, is_active=True,
        ).exclude(password__startswith=UNUSABLE_PASSWORD_PREFIX).only("pk"))
        items = [
            InAppNotification(
                user_id=user.pk,
                kind="circular_notice",
                dedup_key=event_digest(f"circular-dispatch:{dispatch.pk}:{user.pk}"),
                target_kind="notification_center",
                target_id="",
            )
            for user in users
        ]
        if not items:
            continue
        existing_digests = set(InAppNotification.objects.filter(
            user_id__in=[user.pk for user in users], kind="circular_notice",
            dedup_key__in=[item.dedup_key for item in items],
        ).values_list("dedup_key", flat=True))
        new_items = [item for item in items if item.dedup_key not in existing_digests]
        if not new_items:
            continue
        InAppNotification.objects.bulk_create(items, ignore_conflicts=True, batch_size=PRUNE_BATCH)
        _audit_pairs(
            [(item.user_id, item.pk) for item in new_items],
            InAppNotificationAudit.Action.CREATE,
        )
        created_total += len(new_items)
        notified_users.extend({item.user_id for item in new_items})
    if notified_users:
        prune_users(notified_users)
    return created_total


def center_queryset(request, user):
    """Visible own notifications; inaccessible optional reminders stay hidden.

    A lost event audience, unpublished event or cancelled event hides only
    optional ``event_reminder`` rows from list and counters. The row and its
    audit history remain stored; mandatory decisions stay visible without CTA.
    """
    rows = InAppNotification.objects.filter(
        user_id=user.pk, hidden_at__isnull=True,
    )
    targets = list(rows.filter(kind="event_reminder").values_list(
        "target_id", flat=True,
    ).distinct())
    if not targets:
        return rows
    keys = [key for value in targets if (key := _uuid_key(value)) is not None]
    from events import selectors as event_selectors

    try:
        visible = set(str(pk) for pk in event_selectors.visible_events(request).filter(
            pk__in=keys, published=True, cancelled=False,
        ).values_list("pk", flat=True)) if keys else set()
    except PermissionDenied:
        visible = set()
    return rows.filter(~Q(kind="event_reminder") | Q(target_id__in=visible))


@transaction.atomic
def mark_read(user, notification_id, *, request=None):
    """Own-row idempotent update with a bounded row lock."""
    try:
        key = UUID(str(notification_id))
    except (ValueError, TypeError, AttributeError):
        return None
    rows = InAppNotification.objects.select_for_update().filter(
        pk=key, user_id=user.pk, hidden_at__isnull=True,
    )
    if request is not None:
        rows = rows.filter(pk__in=center_queryset(request, user).values("pk"))
    row = rows.first()
    if row is None:
        return None
    if row.read_at is None:
        row.read_at = timezone.now()
        row.save(update_fields=["read_at"])
        _audit_pairs([(user.pk, row.pk)], InAppNotificationAudit.Action.READ)
    return row


@transaction.atomic
def mark_all_read(user, *, request=None):
    """Mark at most the retained visible own notifications as read, idempotently."""
    source = (
        center_queryset(request, user) if request is not None
        else InAppNotification.objects.filter(user_id=user.pk, hidden_at__isnull=True)
    )
    rows = list(source.select_for_update().filter(
        read_at__isnull=True,
    ).order_by("pk").values_list("pk", flat=True)[:MAX_PER_USER])
    if not rows:
        return 0
    updated = InAppNotification.objects.filter(
        user_id=user.pk, pk__in=rows, read_at__isnull=True, hidden_at__isnull=True,
    ).update(read_at=timezone.now())
    _audit_pairs([(user.pk, pk) for pk in rows], InAppNotificationAudit.Action.READ_ALL)
    return updated


def unread_count(user, *, request=None):
    rows = (
        center_queryset(request, user) if request is not None
        else InAppNotification.objects.filter(user_id=user.pk, hidden_at__isnull=True)
    )
    return rows.filter(read_at__isnull=True).count()


def decorate(row):
    row.title = NOTIFICATION_KINDS[row.kind]
    row.description = KIND_DESCRIPTIONS[row.kind]
    row.icon = KIND_ICONS[row.kind]
    row.unread = row.read_at is None
    return row


def _profile_member(request):
    from members import profile

    return profile.render_authorized_member(request)


def _uuid_key(value):
    try:
        return UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


def _year_ids(values):
    return sorted({
        int(value) for value in values
        if isinstance(value, str) and YEAR_PATTERN.fullmatch(value)
        and YEAR_MIN <= int(value) <= YEAR_MAX
    })


def _uuid_ids(values):
    return [key for value in values if (key := _uuid_key(value)) is not None]


def _resolve_fee_urls(member, values):
    from fees.models import AnnualAssessment

    years = _year_ids(values)
    existing = set(AnnualAssessment.objects.filter(
        member=member, campaign_id__in=years,
    ).values_list("campaign_id", flat=True)) if years else set()
    urls = {}
    for value in values:
        if value in {str(year) for year in existing}:
            urls[("fee_assessment", value)] = reverse(
                "accounts:fees_own_detail", args=[int(value)],
            )
    return urls


def _resolve_colony_urls(member, values):
    from members.models import ColonyReportingYear

    years = _year_ids(values)
    existing = set(ColonyReportingYear.objects.filter(
        pk__in=years,
    ).values_list("pk", flat=True)) if years else set()
    urls = {}
    for value in values:
        if value in {str(year) for year in existing}:
            urls[("colony_year", value)] = reverse("accounts:colonies") + f"?jahr={int(value)}"
    return urls


def _resolve_member_urls(request, grouped):
    member = _profile_member(request)
    if member is None:
        return {}
    urls = {}
    for kind, url in (
        ("profile", reverse("accounts:profile")),
        ("profile_requests", reverse("accounts:profile") + "#profile-requests"),
        ("fees_own", reverse("accounts:fees_own")),
    ):
        if kind in grouped:
            urls[(kind, "")] = url
    if "fee_assessment" in grouped:
        urls.update(_resolve_fee_urls(member, grouped["fee_assessment"]))
    if "colony_year" in grouped:
        urls.update(_resolve_colony_urls(member, grouped["colony_year"]))
    return urls


def _resolve_event_urls(request, values):
    from events import selectors as event_selectors

    keys = _uuid_ids(values)
    try:
        visible = set(event_selectors.visible_events(request).filter(
            pk__in=keys,
        ).values_list("pk", flat=True)) if keys else set()
    except PermissionDenied:
        return {}
    urls = {}
    for value in values:
        key = _uuid_key(value)
        if key in visible:
            urls[("event", value)] = reverse("events:detail", kwargs={"event_id": key})
    return urls


def _resolve_uuid_targets(kind, values, queryset, url_name, kwarg):
    keys = _uuid_ids(values)
    existing = set(queryset.filter(
        pk__in=keys,
    ).values_list("pk", flat=True)) if keys else set()
    urls = {}
    for value in values:
        key = _uuid_key(value)
        if key in existing:
            urls[(kind, value)] = reverse(url_name, kwargs={kwarg: key})
    return urls


def _resolve_equipment_urls(request, grouped):
    from equipment import access as equipment_access
    from equipment.models import Loan, Reservation

    member = equipment_access.current_member(request)
    if member is None:
        return {}
    urls = {}
    if "equipment_reservation" in grouped:
        urls.update(_resolve_uuid_targets(
            "equipment_reservation", grouped["equipment_reservation"],
            Reservation.objects.filter(member=member),
            "equipment:reservation_detail", "reservation_id",
        ))
    if "equipment_loan" in grouped:
        urls.update(_resolve_uuid_targets(
            "equipment_loan", grouped["equipment_loan"],
            Loan.objects.filter(member=member),
            "equipment:member_loan_detail", "loan_id",
        ))
    return urls


def _resolve_order_urls(request, values):
    from orders import access as order_access
    from orders.models import Order

    member = order_access.current_member(request)
    if member is None:
        return {}
    return _resolve_uuid_targets(
        "order", values, Order.objects.filter(member=member),
        "orders:order_detail", "order_id",
    )


def resolve_target_urls(request, rows):
    """Resolve typed targets to code-owned URLs with fresh authorization.

    Returns ``{(target_kind, target_id): url_or_None}``. Missing targets,
    revoked permissions, inactive membership or failed MFA checks omit the CTA.
    """
    grouped = {}
    for row in rows:
        grouped.setdefault(row.target_kind, set()).add(row.target_id)
    if not grouped or getattr(request, "method", None) not in {"GET", "HEAD"}:
        return {}
    if request.user is None or not request.user.is_authenticated:
        return {}
    if not role_admin.operations_enabled() or mfa.current_account(request) is None:
        return {}
    urls = {}
    if grouped.keys() & PROFILE_TARGET_KINDS:
        urls.update(_resolve_member_urls(request, grouped))
    if "notification_center" in grouped:
        urls[("notification_center", "")] = reverse("accounts:notification_center")
    if "event" in grouped:
        urls.update(_resolve_event_urls(request, grouped["event"]))
    if grouped.keys() & EQUIPMENT_TARGET_KINDS:
        urls.update(_resolve_equipment_urls(request, grouped))
    if "order" in grouped:
        urls.update(_resolve_order_urls(request, grouped["order"]))
    return urls
