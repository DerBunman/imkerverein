"""Local-only membership transitions. Technical authority remains independent."""
from datetime import date, datetime

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from accounts import invitations, member_base_role, mfa, role_admin
from accounts.models import DirectPermissionGrant, RoleAdministration, RoleAssignment, User
from accounts.permissions import PermissionCode

from . import entry_rules, import_service, member_admin, member_invites
from .models import (
    Member,
    MemberChange,
    MemberLifecycleEvent,
    Membership,
    MembershipStatusPeriod,
    MembershipType,
)
from .selectors import membership_snapshot

END_STATES = {"resign": "ended", "exclude": "excluded", "death": "deceased", "dissolve": "dissolved"}
TERMINAL = frozenset(END_STATES.values())
MAX_DUE = 25
CORRECTION_KINDS = ("death_correct", "resign_correct", "event_correct")
GENERIC_CORRECTABLE = frozenset({"type_change", "resign", "exclude", "dissolve", "rejoin", "archive", "appeal"})


def resignation_boundary(notice):
    """First day outside membership, not last active day."""
    return date(notice.year + (1 if (notice.month, notice.day) <= (9, 30) else 2), 1, 1)


def revision(member):
    return import_service.fingerprint({
        "member": member.pk,
        "archive": member.archived_at,
        "user": member.user_id,
        "memberships": list(member.memberships.order_by("pk").values_list("pk", "membership_type_id",
                                                                          "valid_from", "valid_until", "superseded")),
        "statuses": list(member.status_periods.order_by("pk").values_list("pk", "status",
                                                                         "valid_from", "valid_until", "superseded")),
        "event": member.lifecycle_events.order_by("-pk").values_list("pk", flat=True).first(),
    })


def can_manage(request, member):
    return (member_admin.allowed(request, member, member_admin.MANAGE)
            and member_admin.allowed(request, member, PermissionCode.MEMBER_LIFECYCLE_MANAGE))


def protect_administrative_target(request, member, *, disabling=False):
    if not member.user_id or not RoleAdministration.objects.filter(
        user_id=member.user_id, revoked_at__isnull=True,
    ).exists():
        return
    authority = role_admin.current_authority(request, step_up=True)
    if not authority.recovery:
        raise PermissionDenied
    if disabling:
        raise ValidationError("Verwaltungsautorität zuerst separat und mit Recovery-Schutz übertragen oder widerrufen.")


def protected_account(user):
    return user.is_staff or user.is_superuser or RoleAdministration.objects.filter(
        user=user, revoked_at__isnull=True,
    ).exists()


def end_access(member, event, *, scheduled=False):
    """Under RoleControl lock. Keep account identity, independent recovery authority and history."""
    from . import public_profiles

    public_profiles.withdraw_for_member(member, event.actor)
    member_invites.revoke_pending(member)
    access_details = {"event": event.pk}
    if member.user_id:
        user = User.objects.select_for_update().get(pk=member.user_id)
        now = timezone.now()
        access_details.update(user=user.pk, was_active=user.is_active, prior_epoch=user.mfa_epoch)
        if protected_account(user):
            if not scheduled:
                raise ValidationError("Technische Verwaltungsautorität muss separat geschützt und übertragen werden.")
            # A technical authority may have been assigned after a future
            # resignation was recorded. Preserve that authority, revoke club
            # access and audit the conflict instead of breaking Recovery.
            access_details["account_deactivation_blocked"] = True
        else:
            user.is_active = False
            user.save(update_fields=["is_active"])
            access_details["account_deactivated"] = True
        # Business grants all require active membership; no implicit resurrection on rejoin.
        # Technical RoleAdministration is independent and is deliberately never changed here.
        access_details.update(active=user.is_active, revoked_roles=0, revoked_permissions=0)
        for grant in role_admin.live_grants(RoleAssignment.objects.filter(user=user)):
            grant.revoked_at = now
            grant.save(update_fields=["revoked_at"])
            access_details["revoked_roles"] += 1
            role_admin.audit(event.actor, "member.lifecycle.revoke_role", target=user, role=grant.role,
                             details={"grant_id": grant.pk, "event": event.pk})
        for grant in role_admin.live_grants(DirectPermissionGrant.objects.filter(user=user)):
            grant.revoked_at = now
            grant.save(update_fields=["revoked_at"])
            access_details["revoked_permissions"] += 1
            role_admin.audit(event.actor, "member.lifecycle.revoke_direct", target=user,
                             details={"grant_id": grant.pk, "event": event.pk, "permission": grant.permission})
        mfa.advance_epoch(user)
        access_details["revoked_epoch"] = user.mfa_epoch
    event.processed_at = timezone.now()
    event.save(update_fields=["processed_at"])
    MemberChange.objects.create(member=member, actor=event.actor, action="lifecycle_access_revoked",
                                details=access_details)


def close_period(period, day):
    if day < period.valid_from or (period.valid_until and day > period.valid_until):
        raise ValidationError("Das Datum liegt vor dem Beginn der aktuellen Zuordnung. Spätere Vorgänge zuerst klären.")
    # Keep a superseded daily assignment as a zero-length, non-effective interval.
    # This preserves the recorded row without inventing a day of membership.
    period.valid_until = day
    period.superseded = day == period.valid_from
    period.save(update_fields=["valid_until", "superseded"])


def record(member, actor, kind, day, reference, *, notice=None, related=None, processed=True, details=None):
    event = MemberLifecycleEvent.objects.create(
        member=member, actor=actor, kind=kind, effective_date=day, notice_date=notice,
        reference=reference, related_event=related, processed_at=timezone.now() if processed else None,
    )
    MemberChange.objects.create(member=member, actor=actor, action="lifecycle",
                                details={"event": event.pk, "kind": kind, "date": day.isoformat(), **(details or {})})
    return event


def uncorrected_events(member):
    return member.lifecycle_events.exclude(kind__in=CORRECTION_KINDS).exclude(
        related_events__kind__in=CORRECTION_KINDS,
    )


def latest_uncorrected(member):
    return uncorrected_events(member).order_by("-pk").first()


def correctable_death(member):
    """Only the latest, unarchived, actually effective erroneous death may be undone."""
    event = latest_uncorrected(member)
    snapshot = membership_snapshot(member, timezone.localdate())
    status = snapshot["status"]
    if (member.archived_at or event is None or event.kind != "death" or not event.processed_at
            or snapshot["membership"] is not None or not status or status.status != "deceased"
            or status.valid_from != event.effective_date or status.valid_until is not None):
        return None
    return event


def correction_account_allowed(request, member):
    if not member.user_id or not member_admin.allowed(request, member, member_admin.ACCOUNT_READ):
        return False
    try:
        authority = role_admin.current_authority(request, step_up=True)
    except PermissionDenied:
        return False
    return authority.recovery


def correction_predecessor(query, event, details, key):
    candidates = query.filter(valid_until=event.effective_date)
    if details.get(key):
        candidates = candidates.filter(pk=details[key])
    rows = list(candidates[:2])
    if len(rows) != 1 or rows[0].valid_from > event.effective_date:
        raise ValidationError("Die ursprüngliche Zuordnung ist nicht eindeutig. Historie zuerst klären.")
    return rows[0]


def restore_period(period, prior_end):
    period.valid_until = date.fromisoformat(prior_end) if prior_end else None
    period.superseded = False
    period.save(update_fields=["valid_until", "superseded"])


def reactivate_corrected_account(request, member, actor, event, control, *, legacy_death=False):
    """Only restore the account disabled by this specific event, never a separate lock."""
    if not correction_account_allowed(request, member):
        raise PermissionDenied
    user = User.objects.select_for_update().get(pk=member.user_id)
    access = member.changes.filter(action="lifecycle_access_revoked", details__event=event.pk).first()
    facts = access.details if access else {}
    latest = member.changes.filter(action__in=("account_locked", "account_unlocked", "lifecycle_access_revoked")
                                   ).order_by("-pk").first()
    recorded = (facts.get("was_active") is True and facts.get("user") == user.pk
                and facts.get("revoked_epoch") == user.mfa_epoch)
    # Preserve the existing explicitly reviewed legacy death path, but never
    # infer that a legacy exclusion or a manual lock was caused by termination.
    legacy = legacy_death and not any(key in facts for key in ("was_active", "user", "revoked_epoch"))
    if (user.is_active or user.pk == request.user.pk or protected_account(user)
            or not (recorded or legacy) or (latest is not None and latest != access)
            or facts.get("account_deactivation_blocked")
            or role_admin.live_grants(RoleAssignment.objects.filter(user=user)).exists()
            or role_admin.live_grants(DirectPermissionGrant.objects.filter(user=user)).exists()
            or not user.has_usable_password() or not member_invites.unique_address(member)
            or user.email != member.contact_email.strip().lower()
            or not invitations.has_verified_email(user)):
        raise ValidationError("Das Konto kann nicht sicher entsperrt werden. Korrektur ohne Kontoentsperrung möglich.")
    user.is_active = True
    user.save(update_fields=["is_active"])
    mfa.advance_epoch(user)
    member.user = user
    member_base_role.assign_member(member, actor, control=control)
    return True


def correct_death(request, member, actor, reference, data, control):
    event = correctable_death(member)
    if event is None:
        raise ValidationError("Kein eindeutig korrigierbarer Todesfall. Spätere Vorgänge oder Archivierung zuerst klären.")
    day = event.effective_date
    deceased = member.status_periods.get(status="deceased", valid_from=day, valid_until__isnull=True)
    if (member.memberships.filter(valid_from__gte=day, superseded=False).exists()
            or member.status_periods.filter(valid_from__gte=day, superseded=False).exclude(pk=deceased.pk).exists()):
        raise ValidationError("Spätere Zuordnungen oder Statusänderungen zuerst klären.")
    audit = member.changes.filter(action="lifecycle", details__event=event.pk).first()
    details = audit.details if audit else {}
    previous_type = correction_predecessor(member.memberships.all(), event, details, "closed_membership")
    previous_status = correction_predecessor(
        member.status_periods.filter(status__in=["active", "suspended"]), event, details, "closed_status",
    )
    # Clear the erroneous effective status before reopening its predecessor.
    close_period(deceased, day)
    restore_period(previous_type, details.get("prior_membership_end"))
    restore_period(previous_status, details.get("prior_status_end"))
    reactivated = False
    if data.get("reactivate_account"):
        reactivated = reactivate_corrected_account(request, member, actor, event, control, legacy_death=True)
    return record(member, actor, "death_correct", day, reference, related=event, details={
        "corrected_event": event.pk, "restored_membership": previous_type.pk,
        "restored_status": previous_status.pk, "superseded_status": deceased.pk,
        "old_status": "deceased", "new_status": previous_status.status,
        "new_type_name": previous_type.membership_type.name,
        "account_reactivated": reactivated,
    })


def correctable_resignation(member):
    """Only an unprocessed, future, latest resignation can be corrected here."""
    event = latest_uncorrected(member)
    if (member.archived_at or event is None or event.kind != "resign" or event.processed_at
            or event.effective_date <= timezone.localdate()):
        return None
    return event


def correct_resignation(member, actor, reference):
    event = correctable_resignation(member)
    if event is None:
        raise ValidationError("Keine eindeutig korrigierbare vorgemerkte Kündigung vorhanden.")
    day = event.effective_date
    audit = member.changes.filter(action="lifecycle", details__event=event.pk).first()
    details = audit.details if audit else {}
    if not all(key in details for key in ("closed_membership", "closed_status",
                                          "prior_membership_end", "prior_status_end")):
        raise ValidationError("Die ursprünglichen Zuordnungen sind nicht vollständig dokumentiert.")
    ended = member.status_periods.filter(status="ended", valid_from=day, valid_until__isnull=True,
                                         superseded=False).first()
    if (ended is None or member.memberships.filter(valid_from__gte=day, superseded=False).exists()
            or member.status_periods.filter(valid_from__gte=day, superseded=False).exclude(pk=ended.pk).exists()):
        raise ValidationError("Spätere oder abweichende Zuordnungen zuerst klären.")
    previous_type = correction_predecessor(member.memberships.all(), event, details, "closed_membership")
    previous_status = correction_predecessor(
        member.status_periods.filter(status__in=["active", "suspended"]), event, details, "closed_status",
    )
    current = membership_snapshot(member, timezone.localdate())
    if (current["membership"] != previous_type or current["status"] != previous_status
            or member.changes.filter(action="lifecycle_access_revoked", details__event=event.pk).exists()):
        raise ValidationError("Die ursprüngliche laufende Mitgliedschaft ist nicht mehr eindeutig.")
    # Mark the erroneous future period as historical, not effective. No grants,
    # account state or session epochs have been changed by the pending event.
    close_period(ended, day)
    restore_period(previous_type, details["prior_membership_end"])
    restore_period(previous_status, details["prior_status_end"])
    event.processed_at = timezone.now()  # handled by correction, not by end_access
    event.save(update_fields=["processed_at"])
    return record(member, actor, "resign_correct", day, reference, related=event, details={
        "corrected_event": event.pk, "restored_membership": previous_type.pk,
        "restored_status": previous_status.pk, "superseded_status": ended.pk,
        "new_type_name": previous_type.membership_type.name,
    })


def correctable_event(member):
    """Offer the most recent uncorrected event, not an arbitrary historical rewrite."""
    event = latest_uncorrected(member)
    if event is None or event.kind not in GENERIC_CORRECTABLE or not event.processed_at:
        return None
    if event.effective_date > timezone.localdate() or (member.archived_at and event.kind != "archive"):
        return None
    return event


def correction_details(member, event, required):
    audit = member.changes.filter(action="lifecycle", details__event=event.pk).first()
    details = audit.details if audit else {}
    if not all(key in details for key in required):
        raise ValidationError("Der Altvorgang enthält nicht alle ursprünglichen Intervall- oder Archivdaten. "
                              "Die Historie muss anhand der Originalunterlagen separat geklärt werden.")
    return details


def ensure_no_later_periods(member, day, *, membership=None, status=None):
    if (member.memberships.filter(superseded=False, valid_from__gte=day)
            .exclude(pk=getattr(membership, "pk", None)).exists()
            or member.status_periods.filter(superseded=False, valid_from__gte=day)
            .exclude(pk=getattr(status, "pk", None)).exists()):
        raise ValidationError("Spätere oder abweichende Zuordnungen zuerst klären.")


def _restore_terminated_membership(member, event, snapshot, facts):
    day = event.effective_date
    membership, status = snapshot["membership"], snapshot["status"]
    details = correction_details(member, event, ("closed_membership", "closed_status",
                                                 "prior_membership_end", "prior_status_end"))
    if (membership is not None or not status or status.status != END_STATES[event.kind]
            or status.valid_from != day or status.valid_until is not None):
        raise ValidationError("Der wirksame Endstatus passt nicht mehr zum ursprünglichen Vorgang.")
    ensure_no_later_periods(member, day, status=status)
    previous_type = correction_predecessor(member.memberships.all(), event, details, "closed_membership")
    previous_status = correction_predecessor(
        member.status_periods.filter(status__in=["active", "suspended"]), event, details, "closed_status",
    )
    close_period(status, day)
    restore_period(previous_type, details["prior_membership_end"])
    restore_period(previous_status, details["prior_status_end"])
    facts.update(restored_membership=previous_type.pk, restored_status=previous_status.pk,
                 superseded_status=status.pk, old_status=status.status, new_status=previous_status.status,
                 new_type_name=previous_type.membership_type.name)


def _restore_previous_type(member, event, snapshot, facts):
    day = event.effective_date
    membership, status = snapshot["membership"], snapshot["status"]
    details = correction_details(member, event, ("closed_membership", "opened_membership",
                                                 "prior_membership_end", "new_type_id"))
    if (not membership or membership.pk != details["opened_membership"]
            or membership.membership_type_id != details["new_type_id"]
            or membership.valid_from != day or membership.valid_until is not None
            or not status or status.status != "active" or status.valid_from > day):
        raise ValidationError("Der aktuelle Typ oder Status passt nicht mehr zum Typwechsel.")
    ensure_no_later_periods(member, day, membership=membership, status=status)
    previous = correction_predecessor(member.memberships.all(), event, details, "closed_membership")
    close_period(membership, day)
    restore_period(previous, details["prior_membership_end"])
    facts.update(restored_membership=previous.pk, superseded_membership=membership.pk,
                 old_type_name=membership.membership_type.name, new_type_name=previous.membership_type.name)


def _undo_readmission(request, member, event, snapshot, facts):
    day = event.effective_date
    membership, status = snapshot["membership"], snapshot["status"]
    details = correction_details(member, event, ("closed_status", "opened_status", "opened_membership",
                                                 "prior_status_end", "prior_archive", "new_type_id"))
    if (not membership or membership.pk != details["opened_membership"]
            or membership.membership_type_id != details["new_type_id"]
            or membership.valid_from != day or membership.valid_until is not None
            or not status or status.pk != details["opened_status"] or status.status != "active"
            or status.valid_from != day or status.valid_until is not None):
        raise ValidationError("Die laufende Mitgliedschaft passt nicht mehr zur Wiederaufnahme.")
    ensure_no_later_periods(member, day, membership=membership, status=status)
    previous_status = correction_predecessor(
        member.status_periods.filter(status__in=["ended", "excluded"]), event, details, "closed_status",
    )
    # Revoking a mistaken readmission must not disable the last technical
    # administrator indirectly; require a separate transfer first.
    protect_administrative_target(request, member, disabling=True)
    close_period(membership, day)
    close_period(status, day)
    restore_period(previous_status, details["prior_status_end"])
    member.archived_at = datetime.fromisoformat(details["prior_archive"]) if details["prior_archive"] else None
    member.save(update_fields=["archived_at"])
    facts.update(restored_status=previous_status.pk, superseded_membership=membership.pk,
                 superseded_status=status.pk, restored_archive=details["prior_archive"],
                 old_status=status.status, new_status=previous_status.status,
                 old_type_name=membership.membership_type.name, new_type_name="Keine aktive Zuordnung")


def _undo_archive(member, event, snapshot, facts):
    day = event.effective_date
    membership, status = snapshot["membership"], snapshot["status"]
    if (not member.archived_at or timezone.localtime(member.archived_at).date() != day
            or membership is not None or not status or status.status not in TERMINAL):
        raise ValidationError("Archivierung oder Endstatus passen nicht mehr zum Vorgang.")
    facts["prior_archive"] = member.archived_at.isoformat()
    member.archived_at = None
    member.save(update_fields=["archived_at"])


def _validate_appeal_correction(event):
    if not event.related_event_id or event.related_event.kind != "exclude":
        raise ValidationError("Die dokumentierte Berufung ist nicht eindeutig zugeordnet.")
    # An appeal was recorded only; its legal effect is deliberately not inferred.


def correct_event(request, member, actor, reference, data, control):
    event = correctable_event(member)
    if event is None:
        raise ValidationError("Kein eindeutig korrigierbarer zuletzt erfasster Vorgang vorhanden.")
    day = event.effective_date
    snapshot = membership_snapshot(member, timezone.localdate())
    facts = {"corrected_event": event.pk, "corrected_kind": event.kind}

    if event.kind in {"resign", "exclude", "dissolve"}:
        _restore_terminated_membership(member, event, snapshot, facts)
    elif event.kind == "type_change":
        _restore_previous_type(member, event, snapshot, facts)
    elif event.kind == "rejoin":
        _undo_readmission(request, member, event, snapshot, facts)
    elif event.kind == "archive":
        _undo_archive(member, event, snapshot, facts)
    elif event.kind == "appeal":
        _validate_appeal_correction(event)
    else:
        raise ValidationError("Dieser Vorgang kann hier nicht korrigiert werden.")

    if data.get("reactivate_account"):
        if event.kind not in {"resign", "exclude", "dissolve"}:
            raise PermissionDenied
        facts["account_reactivated"] = reactivate_corrected_account(request, member, actor, event, control)
    correction = record(member, actor, "event_correct", day, reference, related=event, details=facts)
    if event.kind == "rejoin":
        # A mistaken readmission may have granted access, including future grants.
        # Remove it, invalidate sessions/reset tokens and keep all audit rows.
        end_access(member, correction)
    return correction


def _record_appeal(member, actor, day, reference, today):
    if not day or day > today:
        raise ValidationError("Gültiges Eingangsdatum der Berufung angeben.")
    excluded = uncorrected_events(member).filter(kind="exclude").order_by("-effective_date", "-pk").first()
    if excluded is None or day < excluded.effective_date:
        raise ValidationError("Kein nachvollziehbarer Ausschluss für diese Berufung vorhanden.")
    if uncorrected_events(member).filter(kind="appeal", related_event=excluded).exists():
        raise ValidationError("Eine Berufung wurde bereits dokumentiert.")
    return record(member, actor, "appeal", day, reference, related=excluded)


def _end_membership(member, actor, reference, data, today):
    kind, day, notice = data.get("kind"), data.get("effective_date"), data.get("notice_date")
    snapshot = membership_snapshot(member, today)
    membership, status = snapshot["membership"], snapshot["status"]
    memberships = member.memberships.filter(superseded=False)
    statuses = member.status_periods.filter(superseded=False)
    if not membership or not status or status.status not in {"active", "suspended"} or member.archived_at:
        raise ValidationError("Keine änderbare laufende Mitgliedschaft.")
    if kind == "resign":
        if not notice or notice > today:
            raise ValidationError("Eingangsdatum der Kündigung angeben.")
        day = resignation_boundary(notice)
    elif not day or day > today:
        raise ValidationError("Bestätigtes Wirksamkeitsdatum bis heute angeben.")
    if memberships.filter(valid_from__gte=day).exclude(pk=membership.pk).exists() or (
        statuses.filter(valid_from__gte=day).exclude(pk=status.pk).exists()
    ):
        raise ValidationError("Nach diesem Datum bestehen weitere Zuordnungen oder Statusänderungen. Diese müssen zuerst geklärt werden.")
    prior_ends = {
        "prior_membership_end": membership.valid_until.isoformat() if membership.valid_until else None,
        "prior_status_end": status.valid_until.isoformat() if status.valid_until else None,
    }
    close_period(membership, day)
    close_period(status, day)
    MembershipStatusPeriod.objects.create(member=member, status=END_STATES[kind],
                                           valid_from=day, recorded_by=actor)
    event = record(member, actor, kind, day, reference, notice=notice if kind == "resign" else None,
                   processed=False, details={"closed_membership": membership.pk, "closed_status": status.pk,
                                             "old_status": status.status, "new_status": END_STATES[kind],
                                              "old_type_name": membership.membership_type.name,
                                              "new_type_name": "Keine aktive Zuordnung", **prior_ends})
    if day <= today:
        end_access(member, event)
    return event


def _archive_member(member, actor, reference, today):
    status = membership_snapshot(member, today)["status"]
    if not status or status.status not in TERMINAL or member.archived_at:
        raise ValidationError("Nur bereits beendete Mitgliedschaften archivieren.")
    member.archived_at = timezone.now()
    member.save(update_fields=["archived_at"])
    event = record(member, actor, "archive", today, reference, processed=False)
    end_access(member, event)
    return event


def _change_type(member, day, new_type, snapshot):
    membership, status = snapshot["membership"], snapshot["status"]
    statuses = member.status_periods.filter(superseded=False)
    if not membership or not status or status.status != "active" or member.archived_at:
        raise ValidationError("Aktive Mitgliedschaft erforderlich.")
    old_class = membership.membership_type.statutory_class
    if old_class == MembershipType.StatutoryClass.HONORARY:
        raise ValidationError("Eine bestehende Ehrenmitgliedschaft kann im Portal noch nicht regulär geändert werden.")
    # An unresolved legacy/custom assignment may be explicitly resolved for
    # this member. Do not classify the source type or infer honorary status.
    if old_class not in {MembershipType.StatutoryClass.ORDINARY, MembershipType.StatutoryClass.PASSIVE,
                         MembershipType.StatutoryClass.UNCLASSIFIED}:
        raise ValidationError("Die bisherige Satzungszuordnung ist ungültig.")
    if membership.membership_type_id == new_type.pk:
        raise ValidationError("Der Mitgliedschaftstyp ist bereits zugeordnet.")
    if day < status.valid_from or statuses.filter(valid_from__gt=day).exists():
        raise ValidationError("Spätere Statusänderungen zuerst klären.")
    details = {"old_type_id": membership.membership_type_id, "old_type_name": membership.membership_type.name,
               "new_type_id": new_type.pk, "new_type_name": new_type.name, "closed_membership": membership.pk,
               "old_statutory_class": old_class, "new_statutory_class": new_type.statutory_class,
               "prior_membership_end": membership.valid_until.isoformat() if membership.valid_until else None}
    close_period(membership, day)
    return details


def _reopen_membership(member, actor, day, new_type, snapshot):
    membership, status = snapshot["membership"], snapshot["status"]
    memberships = member.memberships.filter(superseded=False)
    statuses = member.status_periods.filter(superseded=False)
    if membership or not status or status.status not in {"ended", "excluded"}:
        raise ValidationError("Nur beendete, wiederaufnahmefähige Mitgliedschaft wählen.")
    if memberships.filter(valid_until__gt=day).exists():
        raise ValidationError("Datum überschneidet eine frühere Typzuordnung.")
    if statuses.filter(valid_from__gte=day).exclude(pk=status.pk).exists():
        raise ValidationError("Datum überschneidet eine vorhandene Statuszuordnung.")
    details = {"closed_status": status.pk, "new_type_id": new_type.pk, "new_type_name": new_type.name,
               "old_status": status.status, "new_status": "active",
               "prior_status_end": status.valid_until.isoformat() if status.valid_until else None,
               "prior_archive": member.archived_at.isoformat() if member.archived_at else None}
    close_period(status, day)
    opened_status = MembershipStatusPeriod.objects.create(member=member, status="active", valid_from=day,
                                                           recorded_by=actor)
    details["opened_status"] = opened_status.pk
    if member.archived_at:
        member.archived_at = None
        member.save(update_fields=["archived_at"])
    return details


def _assign_membership_type(member, actor, reference, data, today):
    kind, day = data.get("kind"), data.get("effective_date")
    snapshot = membership_snapshot(member, today)
    membership = snapshot["membership"]
    memberships = member.memberships.filter(superseded=False)
    if kind not in {"type_change", "rejoin"}:
        raise ValidationError("Unbekannter Vorgang.")
    if not day or day > today:
        raise ValidationError("Gültigkeitsdatum bis heute angeben.")
    new_type = MembershipType.objects.select_for_update().filter(
        pk=getattr(data.get("membership_type"), "pk", None), is_active=True,
        statutory_class__in=("ordinary", "passive"),
    ).first()
    if new_type is None:
        raise ValidationError("Ordentlichen oder fördernden Mitgliedschaftstyp wählen.")
    late_details = {}
    if kind == "rejoin":
        late_details = entry_rules.validate_late_entry_exception(
            day, data.get("late_entry_exception"), data.get("late_entry_reason"),
        )
    if kind == "type_change" and membership and day < membership.valid_from:
        raise ValidationError("Datum liegt vor der aktuellen Typzuordnung. Spätere Typwechsel zuerst klären.")
    later_types = memberships.filter(valid_from__gte=day)
    if kind == "type_change" and membership:
        later_types = later_types.exclude(pk=membership.pk)
    if later_types.exists():
        raise ValidationError("Nach diesem Datum besteht eine weitere Typzuordnung. Diese zuerst klären.")
    if kind == "type_change":
        details = _change_type(member, day, new_type, snapshot)
    else:
        details = _reopen_membership(member, actor, day, new_type, snapshot)
    opened_membership = Membership.objects.create(member=member, membership_type=new_type, valid_from=day,
                                                  recorded_by=actor)
    details["opened_membership"] = opened_membership.pk
    details.update(late_details)
    event = record(member, actor, kind, day, reference, details=details)
    return event


def _apply_transition(member, actor, reference, data, control):
    today = timezone.localdate()
    kind = data.get("kind")
    if kind == "appeal":
        return _record_appeal(member, actor, data.get("effective_date"), reference, today)

    if member.lifecycle_events.filter(processed_at__isnull=True).exists():
        raise ValidationError("Eine vorgemerkte Beendigung muss zuerst wirksam und verarbeitet sein.")

    if kind in END_STATES:
        return _end_membership(member, actor, reference, data, today)
    if kind == "archive":
        return _archive_member(member, actor, reference, today)
    event = _assign_membership_type(member, actor, reference, data, today)
    if kind == "rejoin":
        member_base_role.assign_member(member, actor, control=control)
    return event


def _notify_lifecycle(member, event):
    if event is None:
        return
    if event.kind == "type_change":
        kind = "membership_type_changed"
    elif event.kind == "rejoin":
        kind = "membership_rejoined"
    elif event.kind == "resign":
        kind = "membership_ended"
    elif event.kind in CORRECTION_KINDS:
        kind = "membership_corrected"
    else:
        return
    from notifications import inbox

    inbox.notify_member(
        member, kind, event_key=f"lifecycle:{event.pk}:{event.kind}",
    )


def _validated_reference(member, data):
    if data.get("expected") != revision(member):
        raise ValidationError("Mitgliedschaft wurde inzwischen geändert. Bitte neu laden.")
    if not data.get("confirm"):
        raise ValidationError("Die dokumentierte Änderung ausdrücklich bestätigen.")
    reference = (data.get("reference") or "").strip()
    if not reference or len(reference) > 200:
        raise ValidationError("Nachweis oder Beschlussreferenz angeben.")
    return reference


@transaction.atomic
def apply(request, key, data):
    control = role_admin.lock_control()
    actor = member_admin.actor_for(request, lock=True)
    member = Member.objects.select_for_update().filter(pk=key).first()
    if actor is None or member is None or not can_manage(request, member):
        raise PermissionDenied
    reference = _validated_reference(member, data)
    kind = data.get("kind")
    disabling = kind in END_STATES or kind == "archive"
    protect_administrative_target(request, member, disabling=disabling)
    if disabling and member.user_id and protected_account(member.user):
        raise ValidationError("Technisches Verwaltungskonto zuerst separat klären.")
    if kind == "death_correct":
        event = correct_death(request, member, actor, reference, data, control)
    elif kind == "resign_correct":
        event = correct_resignation(member, actor, reference)
    elif kind == "event_correct":
        event = correct_event(request, member, actor, reference, data, control)
    else:
        event = _apply_transition(member, actor, reference, data, control)
    _notify_lifecycle(member, event)
    return event


def process_due():
    """Bounded local scheduler; effective-date policy already denies access before cleanup."""
    if not role_admin.operations_enabled():
        return 0
    due = list(MemberLifecycleEvent.objects.filter(processed_at__isnull=True,
                                                   effective_date__lte=timezone.localdate())
               .order_by("effective_date", "pk").values_list("pk", flat=True)[:MAX_DUE])
    count = 0
    for key in due:
        with transaction.atomic():
            role_admin.lock_control()
            event = MemberLifecycleEvent.objects.select_for_update().filter(
                pk=key, processed_at__isnull=True, kind__in=END_STATES,
            ).first()
            if event is None:
                continue
            member = Member.objects.select_for_update().get(pk=event.member_id)
            end_access(member, event, scheduled=True)
            count += 1
    return count
