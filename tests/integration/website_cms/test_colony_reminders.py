from datetime import timedelta

import pytest
from django.core.management import call_command
from django.utils import timezone

from accounts import invitations
from members import colony_reminders
from members.models import ColonyCount, ColonyCountRevision, ColonyReminderEvent, MembershipType
from notifications import outbox
from notifications.models import OutboxMessage

from .test_colony_reporting import campaign
from .test_own_profile import create_profile

pytestmark = pytest.mark.django_db


@pytest.fixture
def recipient(local_cms, settings, mailoutbox):
    settings.DEFAULT_FROM_EMAIL = "dev@example.invalid"
    actor, member, _ = create_profile("colony-mail")
    # Use the same verified-email evidence as the regular invitation service.
    _, token = invitations.issue("verified-colony@example.invalid")
    verified = invitations.accept(invitations.token_digest(token), "Synthetic colony password 91!")
    member.user = verified
    member.contact_email = verified.email
    member.save(update_fields=["user", "contact_email"])
    year = campaign(actor, timezone.localdate())
    return member, year, mailoutbox


def test_reminders_are_deduplicated_and_skip_reported_or_passive(recipient):
    member, year, messages = recipient
    assert colony_reminders.schedule_due() == 1
    assert colony_reminders.schedule_due() == 0
    assert outbox.run_batch() == {"sent": 1}
    assert len(messages) == 1
    assert f"jahr={year.pk}" in messages[0].body
    event = ColonyReminderEvent.objects.get(member=member, phase="initial")
    # The outbox is short-lived; the domain dedup marker persists.
    OutboxMessage.objects.filter(pk=event.mail_event_id).delete()
    assert colony_reminders.schedule_due() == 0
    year.closes_on = timezone.localdate() + timedelta(days=5)
    year.save(update_fields=["closes_on"])
    ColonyReminderEvent.objects.filter(pk=event.pk).update(created_at=timezone.now() - timedelta(days=1))
    MembershipType.objects.filter(key="ORDINARY").update(colony_reporting_default=False)
    assert colony_reminders.schedule_due() == 0
    MembershipType.objects.filter(key="ORDINARY").update(colony_reporting_default=True)
    assert colony_reminders.schedule_due() == 1
    assert ColonyReminderEvent.objects.filter(member=member, phase="deadline").exists()
    report = ColonyCount.objects.create(member=member, reporting_year=year)
    report.current_revision = ColonyCountRevision.objects.create(
        report=report, number=1, count=0, reference_date=year.reference_date, author=member.user,
    )
    report.save(update_fields=["current_revision"])
    assert outbox.run_batch() == {"cancelled": 1}
    assert len(messages) == 1
    assert colony_reminders.schedule_due() == 0


def test_short_campaign_does_not_send_two_mails_same_day(recipient):
    member, year, messages = recipient
    year.closes_on = timezone.localdate()
    year.save(update_fields=["closes_on"])
    assert colony_reminders.schedule_due() == 1
    assert colony_reminders.schedule_due() == 0
    assert list(ColonyReminderEvent.objects.filter(member=member).values_list("phase", flat=True)) == ["initial"]
    assert outbox.run_batch() == {"sent": 1}
    assert len(messages) == 1


def test_restore_stops_scheduled_and_direct_colony_reminders(recipient):
    member, year, messages = recipient
    outbox.quarantine_restored()
    for _ in range(2):
        call_command("mail_outbox", "--scheduled")
    assert colony_reminders.schedule_due() == 0
    assert not colony_reminders.schedule_one(year.pk, member.pk, "initial")
    assert not ColonyReminderEvent.objects.exists()
    assert not OutboxMessage.objects.exists()
    assert not messages
