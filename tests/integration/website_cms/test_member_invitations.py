from datetime import timedelta
from importlib import import_module
from types import SimpleNamespace

import pytest
from django.apps import apps
from django.db import connection
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import salted_hmac

from accounts.models import (
    DirectPermissionGrant,
    Invitation,
    Role,
    RoleAssignment,
    RoleControl,
    RolePermission,
    User,
)
from accounts.permissions import PermissionCode
from members.models import Member, Membership, MembershipStatusPeriod, MembershipType
from notifications import outbox
from notifications.models import OutboxMessage

from .helpers import account

pytestmark = pytest.mark.django_db

PASSWORD = "Synthetic invitation test password 92!"


def member(actor, email="member@example.invalid", number="IV-invite"):
    obj = Member.objects.create(member_number=number, given_names="Demo", family_name="Biene",
                                contact_email=email)
    kind = MembershipType.objects.filter(is_active=True).first()
    Membership.objects.create(member=obj, membership_type=kind, valid_from=timezone.localdate(), recorded_by=actor)
    MembershipStatusPeriod.objects.create(member=obj, status="active", valid_from=timezone.localdate(), recorded_by=actor)
    return obj


def send_url(obj):
    return reverse("member_admin:invite", kwargs={"key": obj.pk})


def accept(client):
    return client.post(reverse("accounts:invitation_accept"), {
        "new_password1": PASSWORD, "new_password2": PASSWORD,
    })


def test_member_invitation_reissue_and_accept(local_cms, mailoutbox):
    actor, manager = account("invite-manager", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBER_ACCOUNTS_READ,
                             PermissionCode.MEMBER_INVITATIONS_SEND)
    obj = member(actor)
    assert manager.post(send_url(obj)).status_code == 302
    first = Invitation.objects.get()
    assert first.expires_at - first.created_at == timedelta(days=30)
    job = OutboxMessage.objects.get()
    old_path = outbox.decode(job)["context"]["path"]
    scanner = Client()
    scanner.get(old_path)
    assert manager.post(send_url(obj)).status_code == 302
    first.refresh_from_db()
    assert first.revoked_at is not None
    assert b"nicht verf" in accept(scanner).content
    assert outbox.run_batch() == {"cancelled": 1, "sent": 1}
    assert len(mailoutbox) == 1
    assert "30 Tage gültig" in mailoutbox[0].body
    link = next(line for line in mailoutbox[0].body.splitlines() if line.startswith("https://"))
    client = Client()
    client.get(link.removeprefix("https://testserver"))
    assert accept(client).url == reverse("accounts:invitation_complete")
    obj.refresh_from_db()
    assert obj.user.email == obj.contact_email
    assert obj.user.completed_login_at is None
    detail = reverse("member_admin:detail", kwargs={"key": obj.pk})
    before = manager.get(detail).content
    assert b"Letzte Einladung" in before and b"Mailversand" in before
    assert Member.objects.count() == 1
    assert manager.post(send_url(obj)).status_code == 302
    assert Invitation.objects.count() == 2
    assert OutboxMessage.objects.filter(kind="reminder").count() == 1
    assert client.post(reverse("accounts:login"), {"username": obj.contact_email, "password": PASSWORD}).status_code == 302
    obj.user.refresh_from_db()
    assert obj.user.completed_login_at is not None
    after = manager.get(detail).content
    assert b"Letzte Einladung" not in after and b"Mailversand" not in after
    assert b"Anmeldeerinnerung senden" not in after
    assert b"Letzte vollst" in after and b"Aktivierung" in after
    assert Invitation.objects.count() == 2
    assert outbox.run_batch() == {"cancelled": 1}


def test_member_invite_denied_scope_address_and_status(local_cms):
    actor, manager = account("invite-manager-two", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBER_ACCOUNTS_READ,
                             PermissionCode.MEMBER_INVITATIONS_SEND)
    obj = member(actor, "real@example.com")
    response = manager.post(send_url(obj), follow=True)
    assert response.status_code == 200
    assert b"Kein Versand m" in response.content
    assert b'data-tone="error"' in response.content
    assert not Invitation.objects.exists()
    obj.contact_email = "member@example.invalid"
    obj.save(update_fields=["contact_email"])
    _, wrong = account("invite-wrong-scope", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBER_ACCOUNTS_READ,
                             PermissionCode.MEMBER_INVITATIONS_SEND, scope=("members", "other"))
    _, no_mfa = account("invite-no-mfa", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBER_ACCOUNTS_READ,
                             PermissionCode.MEMBER_INVITATIONS_SEND, verified=False)
    assert wrong.post(send_url(obj)).status_code == 403
    assert no_mfa.post(send_url(obj)).status_code == 403
    assert Client().post(send_url(obj)).status_code == 403
    assert not Invitation.objects.exists()
    assert manager.post(send_url(obj)).status_code == 302
    job = OutboxMessage.objects.get()
    path = outbox.decode(job)["context"]["path"]
    obj.status_periods.update(status="ended")
    client = Client()
    client.get(path)
    assert b"nicht verf" in accept(client).content
    assert not User.objects.filter(email=obj.contact_email).exists()
    assert outbox.run_batch() == {"cancelled": 1}


def test_confirmed_batch_is_atomic_and_scope_checked(local_cms):
    actor, manager = account("batch-manager", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBER_ACCOUNTS_READ,
                             PermissionCode.MEMBER_INVITATIONS_SEND)
    first = member(actor)
    second = member(actor, "second@example.invalid", "IV-second")
    url = reverse("member_admin:invite_selected")
    values = [f"{first.pk}:invitation", f"{second.pk}:invitation"]
    assert manager.post(url, {"selected": values}).status_code == 302
    assert not Invitation.objects.exists()
    _, scoped = account("batch-scoped", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBER_ACCOUNTS_READ,
                             PermissionCode.MEMBER_INVITATIONS_SEND, scope=("members", str(first.pk)))
    assert scoped.post(url, {"selected": values, "confirm": "on"}).status_code == 403
    assert not Invitation.objects.exists()
    assert manager.post(url, {"selected": [values[0], f"{second.pk}:reminder"], "confirm": "on"}).status_code == 302
    assert not Invitation.objects.exists()
    assert manager.post(url, {"selected": values, "confirm": "on"}).status_code == 302
    assert Invitation.objects.count() == OutboxMessage.objects.count() == 2


def test_address_change_revokes_pending_link(local_cms):
    from members import member_admin

    actor, manager = account("address-manager", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBER_ACCOUNTS_READ,
                             PermissionCode.MEMBER_INVITATIONS_SEND)
    obj = member(actor)
    assert manager.post(send_url(obj)).status_code == 302
    path = outbox.decode(OutboxMessage.objects.get())["context"]["path"]
    detail = reverse("member_admin:detail", kwargs={"key": obj.pk})
    assert manager.post(detail, {"expected": member_admin.revision(obj), "given_names": obj.given_names,
                                  "family_name": obj.family_name, "contact_email": "new@example.invalid"}).status_code == 302
    assert Invitation.objects.get().revoked_at is not None
    client = Client()
    client.get(path)
    assert b"nicht verf" in accept(client).content
    assert outbox.run_batch() == {"cancelled": 1}


def test_table_invitation_action_and_reason(local_cms):
    actor, manager = account("table-invite-manager", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBER_ACCOUNTS_READ,
                             PermissionCode.MEMBER_INVITATIONS_SEND)
    obj = member(actor)
    index = reverse("member_admin:index")
    page = manager.get(index)
    assert b"Kontoeinladung senden" in page.content
    assert send_url(obj).encode() in page.content
    assert b'name="return_to" value="list"' in page.content
    assert manager.post(send_url(obj), {"expected_action": "invitation", "return_to": "list"}).url == index
    assert b"Einladung erneut senden" in manager.get(index).content
    obj.contact_email = "real@example.com"
    obj.save(update_fields=["contact_email"])
    page = manager.get(index)
    assert b"Testbetrieb: nur @example.invalid" in page.content
    assert send_url(obj).encode() not in page.content
    _, reader = account("table-invite-reader", PermissionCode.MEMBERS_READ)
    assert send_url(obj).encode() not in reader.get(index).content


def test_activation_assigns_configured_safe_role(local_cms):
    from accounts import mfa

    actor, manager = account("base-invite-manager", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBER_ACCOUNTS_READ,
                             PermissionCode.MEMBER_INVITATIONS_SEND)
    obj = member(actor)
    role = Role.objects.create(name="Test-Grundrolle")
    RolePermission.objects.create(role=role, permission=PermissionCode.CONTENT_READ_INTERNAL)
    RoleControl.objects.filter(pk=1).update(member_base_role=role)
    assert manager.post(send_url(obj)).status_code == 302
    path = outbox.decode(OutboxMessage.objects.get())["context"]["path"]
    client = Client()
    client.get(path)
    assert accept(client).url == reverse("accounts:invitation_complete")
    obj.refresh_from_db()
    grant = RoleAssignment.objects.get(user=obj.user, role=role)
    assert grant.automatic_member_role
    assert not mfa.requires_mfa(obj.user)

def test_account_metadata_and_send_are_separate(local_cms):
    actor, manager = account("manage-without-account", PermissionCode.MEMBERS_MANAGE)
    obj = member(actor)
    detail = reverse("member_admin:detail", kwargs={"key": obj.pk})
    assert "Letzte vollständig erfolgreiche Anmeldung".encode() not in manager.get(detail).content
    assert "Mitgliederkontostatus lesen".encode() in manager.get(detail).content
    index = reverse("member_admin:index")
    assert b"Keine Leseberechtigung" in manager.get(index).content
    assert b"Keine Versandberechtigung" in manager.get(index).content
    assert send_url(obj).encode() not in manager.get(index).content
    assert manager.post(send_url(obj)).status_code == 403
    _, reader = account("status-only", PermissionCode.MEMBERS_READ, PermissionCode.MEMBER_ACCOUNTS_READ)
    assert "Letzte vollständig erfolgreiche Anmeldung".encode() in reader.get(detail).content
    assert reader.post(send_url(obj)).status_code == 403
    assert b"Keine Versandberechtigung" in reader.get(index).content
    assert not Invitation.objects.exists()


def test_member_list_mobile_cards_share_single_invitation_selection(local_cms):
    actor, manager = account("mobile-list-manager", PermissionCode.MEMBERS_MANAGE,
                             PermissionCode.MEMBER_ACCOUNTS_READ, PermissionCode.MEMBER_INVITATIONS_SEND)
    obj = member(actor)
    index = reverse("member_admin:index")
    page = manager.get(index)
    assert page.status_code == 200
    html = page.content.decode()
    assert 'class="portal-table member-list-table"' in html
    assert 'class="member-list-row" role="row"' in html
    assert 'class="member-cell-name"' in html
    assert 'class="member-cell-account"' in html
    assert html.count(f'value="{obj.pk}:invitation"') == 1
    assert html.count(f'action="{send_url(obj)}"') == 1
    assert 'Für Versand auswählen' in html
    _, reader = account("mobile-list-reader", PermissionCode.MEMBERS_READ)
    denied = reader.get(index).content.decode()
    assert 'class="member-list-row" role="row"' in denied
    assert f'action="{send_url(obj)}"' not in denied
    assert 'Keine Leseberechtigung' in denied
    assert 'Für Versand auswählen' not in denied


def test_member_action_toolbar_follows_existing_permissions(local_cms):
    actor, manager = account(
        "action-toolbar", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBERS_APPLICATIONS,
        PermissionCode.MEMBERS_EXPORT, PermissionCode.MEMBER_ACCOUNTS_READ,
        PermissionCode.MEMBER_INVITATIONS_SEND,
    )
    obj = member(actor)
    index = reverse("member_admin:index")
    page = manager.get(index, {"q": obj.member_number})
    assert page.status_code == 200
    html = page.content.decode()
    assert 'aria-label="Mitgliederaktionen"' in html
    assert reverse("member_admin:manual_admission") in html
    assert f'{reverse("member_admin:export")}?q={obj.member_number}' in html
    assert '<details class="portal-toolbar-details" id="member-invitations">' in html
    assert 'name="confirm" required' in html
    assert 'form="member-batch"' in html
    assert html.count('id="member-invitations"') == 1
    assert html.count('id="member-batch"') == 1
    assert html.count(f'value="{obj.pk}:invitation"') == 1
    _, reader = account("action-toolbar-reader", PermissionCode.MEMBERS_READ)
    denied = reader.get(index).content.decode()
    assert 'aria-label="Mitgliederaktionen"' not in denied
    assert 'id="member-invitations"' not in denied
    assert 'id="member-batch"' not in denied
    assert reverse("member_admin:manual_admission") not in denied
    assert reverse("member_admin:export") not in denied
    assert not Invitation.objects.exists()


def test_account_and_invitation_filters_are_object_scoped(local_cms):
    actor, manager = account(
        "filter-accounts", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBER_ACCOUNTS_READ,
        PermissionCode.MEMBER_INVITATIONS_SEND, PermissionCode.MEMBERS_EXPORT,
    )
    first = member(actor, "first-filter@example.invalid", "IV-filter-first")
    second = member(actor, "second-filter@example.invalid", "IV-filter-second")
    third = member(actor, "third-filter@example.invalid", "IV-filter-third")
    third.user = User.objects.create_user(third.contact_email)
    third.save(update_fields=["user"])
    for obj in (first, second):
        assert manager.post(send_url(obj)).status_code == 302
    Invitation.objects.filter(member_binding__member=second).update(revoked_at=timezone.now())
    index = reverse("member_admin:index")

    def keys(client, **filters):
        page = client.get(index, filters)
        assert page.status_code == 200
        return {row.pk for row in page.context["page_obj"]}

    assert keys(manager, account="unbound") == {first.pk, second.pk}
    assert keys(manager, account="never_logged_in") == {third.pk}
    assert keys(manager, account="logged_in") == set()
    assert keys(manager, invitation="pending") == {first.pk}
    assert keys(manager, invitation="revoked") == {second.pk}
    assert keys(manager, invitation="none") == {third.pk}
    _, reader = account("filter-no-account-read", PermissionCode.MEMBERS_READ)
    assert reader.get(index, {"invitation": "pending"}).status_code == 403
    scoped_actor, scoped = account("filter-scoped", PermissionCode.MEMBERS_READ)
    DirectPermissionGrant.objects.create(
        user=scoped_actor, permission=PermissionCode.MEMBER_ACCOUNTS_READ,
        scope_resource="members", scope_id=str(second.pk),
    )
    assert keys(scoped, account="unbound") == {second.pk}
    assert keys(scoped, invitation="pending") == set()
    assert keys(scoped, invitation="revoked") == {second.pk}
    DirectPermissionGrant.objects.filter(user=scoped_actor, permission=PermissionCode.MEMBER_ACCOUNTS_READ).update(
        revoked_at=timezone.now(),
    )
    assert scoped.get(index, {"account": "unbound"}).status_code == 403
    page = manager.get(index, {"q": "IV-filter", "invitation": "pending"})
    assert b"Export ohne Kontofilter" in page.content
    export_path = reverse("member_admin:export")
    assert f'href="{export_path}?q=IV-filter"'.encode() in page.content
    assert b"Versandstatus:" in page.content
    third.user.is_active = False
    third.user.save(update_fields=["is_active"])
    assert keys(manager, account="blocked") == {third.pk}


def test_latest_invitation_mail_filter_and_retention_are_scoped(local_cms):
    actor, manager = account(
        "mail-filter-manager", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBER_ACCOUNTS_READ,
        PermissionCode.MEMBER_INVITATIONS_SEND,
    )
    first = member(actor, "mail-filter-first@example.invalid", "IV-mail-first")
    second = member(actor, "mail-filter-second@example.invalid", "IV-mail-second")
    third = member(actor, "mail-filter-third@example.invalid", "IV-mail-third")
    for obj in (first, second):
        assert manager.post(send_url(obj)).status_code == 302
    assert outbox.run_batch() == {"sent": 2}
    assert manager.post(send_url(first)).status_code == 302
    latest = first.account_invitations.order_by("-created_at", "-pk").first()
    assert latest.mail_event.state == "pending"
    index = reverse("member_admin:index")

    def keys(client, state):
        result = client.get(index, {"mail": state})
        assert result.status_code == 200
        return {row.pk for row in result.context["page_obj"]}

    assert keys(manager, "pending") == {first.pk}
    assert keys(manager, "sent") == {second.pk}
    assert keys(manager, "unknown") == set()
    assert keys(manager, "invalid") == set()
    assert "SMTP angenommen:".encode() in manager.get(index, {"mail": "sent"}).content
    _, reader = account("mail-filter-denied", PermissionCode.MEMBERS_READ)
    assert reader.get(index, {"mail": "sent"}).status_code == 403
    scoped_actor, scoped = account("mail-filter-scoped", PermissionCode.MEMBERS_READ)
    DirectPermissionGrant.objects.create(
        user=scoped_actor, permission=PermissionCode.MEMBER_ACCOUNTS_READ,
        scope_resource="members", scope_id=str(second.pk),
    )
    assert keys(scoped, "pending") == set()
    assert keys(scoped, "sent") == {second.pk}
    # Normal outbox retention removes only the message; invitation history survives.
    second.account_invitations.get().mail_event.delete()
    assert second.account_invitations.get().mail_event_id is None
    assert keys(manager, "unknown") == {second.pk}
    assert keys(scoped, "unknown") == {second.pk}
    assert third.pk not in keys(manager, "unknown")


def test_existing_invitation_mail_links_backfill_without_delivery(local_cms):
    actor, manager = account(
        "mail-backfill-manager", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBER_ACCOUNTS_READ,
        PermissionCode.MEMBER_INVITATIONS_SEND,
    )
    first = member(actor, "mail-backfill-first@example.invalid", "IV-backfill-first")
    second = member(actor, "mail-backfill-second@example.invalid", "IV-backfill-second")
    for obj in (first, second):
        assert manager.post(send_url(obj)).status_code == 302
    current = first.account_invitations.get()
    legacy = second.account_invitations.get()
    current_id, legacy_id = current.mail_event_id, legacy.mail_event_id
    fallback = "synthetic-previous-key-for-migration-test"
    old_key = salted_hmac(
        "imkerverein.outbox.invitation.event", str(legacy.invitation_id),
        secret=fallback, algorithm="sha256",
    ).hexdigest()
    OutboxMessage.objects.filter(pk=legacy_id).update(dedup_key=old_key)
    for binding in (current, legacy):
        binding.mail_event = None
        binding.save(update_fields=["mail_event"])
    migration = import_module("members.migrations.0020_invitation_mail_event")
    with override_settings(SECRET_KEY_FALLBACKS=[fallback]):
        migration.link_existing_events(apps, SimpleNamespace(connection=connection))
        migration.link_existing_events(apps, SimpleNamespace(connection=connection))
    current.refresh_from_db()
    legacy.refresh_from_db()
    assert current.mail_event_id == current_id
    assert legacy.mail_event_id == legacy_id
    assert OutboxMessage.objects.filter(state="pending").count() == 2
