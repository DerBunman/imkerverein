"""Populated PostgreSQL upgrade test for #87 reminder evidence and legacy payloads."""
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.core.exceptions import ValidationError
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.urls import reverse
from django.utils import timezone

from accounts.models import Invitation, User
from members.models import (
    Member,
    Membership,
    MembershipStatusPeriod,
    MembershipType,
)
from notifications import outbox
from notifications.models import OutboxMessage, RestoreQuarantine

PREVIOUS = ("equipment", "0002_equipment_loans")
REMINDERS = ("equipment", "0003_reminder_settings_and_intervals")


def migrate(*targets):
    MigrationExecutor(connection).migrate(list(targets))


def models_at(target, *names):
    apps = MigrationExecutor(connection).loader.project_state(target).apps
    return tuple(apps.get_model("equipment", name) for name in names)


def verified_member(name):
    user = User.objects.create_user(
        f"{name}@example.invalid", password="Synthetic reminder migration 39!",
    )
    member = Member.objects.create(
        member_number=f"IV-{name}", given_names="Demo", family_name=name,
        user=user, contact_email=user.email,
    )
    day = timezone.localdate()
    kind, _ = MembershipType.objects.get_or_create(
        key="ORDINARY", defaults={"name": "Synthetischer Testtyp"},
    )
    Membership.objects.create(
        member=member, membership_type=kind, valid_from=day, recorded_by=user,
    )
    MembershipStatusPeriod.objects.create(
        member=member, status="active", valid_from=day, recorded_by=user,
    )
    now = timezone.now()
    Invitation.objects.create(
        email=user.email, token_digest=uuid4().hex + uuid4().hex,
        created_at=now - timedelta(minutes=1), expires_at=now + timedelta(days=1),
        accepted_at=now, accepted_user=user,
    )
    return user, member


def legacy_payload(job_id, loan, notice, member):
    return {
        "event": str(job_id), "kind": "loan_overdue", "loan_id": str(loan.pk),
        "notice_id": str(notice.pk), "revision": notice.decision_revision,
        "recipients": [member.contact_email.strip().lower()],
        "context": {"path": reverse("equipment:my_loans")}, "reply_to": [],
    }


def legacy_job(payload, name):
    job_id = uuid4()
    payload = {**payload, "event": str(job_id)}
    return OutboxMessage.objects.create(
        id=job_id, dedup_key=outbox.digest(name, "legacy.test"),
        payload_digest=outbox.digest(str(job_id), "legacy.test"),
        kind="loan_overdue", encrypted_payload=outbox.encode(payload),
        available_at=timezone.now(), expires_at=timezone.now() + outbox.LIFETIME,
    ), payload


@pytest.mark.django_db(transaction=True)
def test_upgrade_preserves_historical_reminder_cycle_and_legacy_delivery():
    assert connection.vendor == "postgresql"
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    try:
        migrate(PREVIOUS)
        RestoreQuarantine.objects.get_or_create(pk=1, defaults={"active": False})
        OldType, OldAsset, OldLoan, OldNotice, OldEvent = models_at(
            PREVIOUS, "EquipmentType", "EquipmentAsset", "Loan", "EquipmentNotice", "LoanEvent",
        )
        user, member = verified_member("reminder-upgrade")
        type_ = OldType.objects.create(name="Upgrade-Erinnerungsgerät")
        now = timezone.now()
        old_due = now - timedelta(hours=2)

        # Valid legacy pending #87 overdue reminder/job without cycle payload fields.
        asset_one = OldAsset.objects.create(equipment_type_id=type_.pk, inventory_number="UPG-1")
        loan_one = OldLoan.objects.create(
            asset_id=asset_one.pk, member_id=member.pk, issued_at=now - timedelta(days=2),
            due_at=old_due, issued_by_id=user.pk, status="active",
        )
        notice_one = OldNotice.objects.create(
            loan_id=loan_one.pk, decision=None, decision_revision=0,
            kind="loan_overdue", recipient_kind="member",
        )
        job_one, payload_one = legacy_job(
            legacy_payload(uuid4(), loan_one, notice_one, member), "legacy-valid",
        )
        notice_one.mail_event = job_one.pk
        notice_one.save(update_fields=["mail_event"])
        OldEvent.objects.create(
            loan_id=loan_one.pk, actor_id=None, action="overdue_reminder",
            details={
                "due_at": old_due.isoformat(), "notice_id": str(notice_one.pk),
                "mail": True, "automatic": True,
            },
        )

        # Superseded reminder after extension keeps the historical due_at from
        # its reminder event rather than today's extended Loan.due_at.
        new_due = now + timedelta(days=5)
        asset_two = OldAsset.objects.create(equipment_type_id=type_.pk, inventory_number="UPG-2")
        loan_two = OldLoan.objects.create(
            asset_id=asset_two.pk, member_id=member.pk, issued_at=now - timedelta(days=3),
            due_at=new_due, issued_by_id=user.pk, status="active", revision=2,
        )
        notice_two = OldNotice.objects.create(
            loan_id=loan_two.pk, decision=None, decision_revision=0,
            kind="loan_overdue", recipient_kind="member", state="superseded",
        )
        OldEvent.objects.create(
            loan_id=loan_two.pk, actor_id=user.pk, action="issued", details={
                "issued_at": (now - timedelta(days=3)).isoformat(),
                "due_at": old_due.isoformat(),
            },
        )
        OldEvent.objects.create(
            loan_id=loan_two.pk, actor_id=None, action="overdue_reminder",
            details={
                "due_at": old_due.isoformat(), "notice_id": str(notice_two.pk),
                "mail": True, "automatic": True,
            },
        )
        OldEvent.objects.create(
            loan_id=loan_two.pk, actor_id=user.pk, action="extension_approved", details={
                "extension_id": str(uuid4()),
                "changes": {"due_at": {"before": old_due.isoformat(), "after": new_due.isoformat()}},
            },
        )
        job_two, payload_two = legacy_job(
            legacy_payload(uuid4(), loan_two, notice_two, member), "legacy-superseded",
        )
        notice_two.mail_event = job_two.pk
        notice_two.save(update_fields=["mail_event"])

        migrate(REMINDERS)
        from equipment.models import EquipmentNotice

        migrated_one = EquipmentNotice.objects.get(pk=notice_one.pk)
        migrated_two = EquipmentNotice.objects.get(pk=notice_two.pk)
        assert (migrated_one.reminder_due_at, migrated_one.reminder_scheduled_for,
                migrated_one.legacy_reminder) == (old_due, old_due, True)
        assert (migrated_two.reminder_due_at, migrated_two.reminder_scheduled_for,
                migrated_two.legacy_reminder) == (old_due, old_due, True)
        assert migrated_two.reminder_due_at != new_due
        # Valid legacy pending job remains deliverable after the transition.
        with patch("accounts.role_admin.local_enabled", return_value=True):
            assert outbox.delivery_allowed(job_one, payload_one)
            # Superseded reminder/job is not revived.
            assert not outbox.delivery_allowed(job_two, payload_two)
            assert not outbox.delivery_allowed(
                job_one, {**payload_one, "reminder_due_at": new_due.isoformat()},
            )
            now = timezone.now()
            terminal_ids = []
            for state, code in (("expired", "expired"), ("uncertain", "lease_expired")):
                job = OutboxMessage.objects.create(
                    id=uuid4(), dedup_key=outbox.digest(state, "legacy.terminal"),
                    payload_digest=outbox.digest(state, "legacy.terminal.contents"),
                    kind="loan_overdue", state=state, encrypted_payload="",
                    available_at=now, expires_at=now + outbox.LIFETIME, error_code=code,
                )
                terminal_ids.append(job.pk)
            for job_id in terminal_ids:
                with pytest.raises(ValidationError):
                    outbox.retry_dead(job_id)
                assert OutboxMessage.objects.get(pk=job_id).state in {"expired", "uncertain"}
    finally:
        migrate(*latest)
