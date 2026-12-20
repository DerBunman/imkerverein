"""PostgreSQL integration tests for club circulars (#48)."""
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from http import HTTPStatus
from io import StringIO
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

import pyotp
import pytest
from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import CommandError, call_command
from django.db import close_old_connections, connection, connections
from django.test import Client, RequestFactory
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts import mfa
from accounts.models import (
    DirectPermissionGrant,
    MFADevice,
    Role,
    RoleAssignment,
    RolePermission,
    User,
)
from accounts.permissions import PermissionCode
from circulars import access, audit_history, recipients, rendering, selectors, services
from circulars import notifications as circular_notifications
from circulars.models import Circular, CircularAudit, CircularDispatch, CircularRecipient
from events.models import Event
from members.models import Member, Membership, MembershipStatusPeriod, MembershipType
from notifications import outbox
from notifications.models import OutboxMessage, RestoreQuarantine
from website import portal
from website.models import Document

from .helpers import (
    account,
    create_news,
    page_data,
    rich_document,
)
from .helpers import path as cms_path
from .helpers import publish as cms_publish

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]

EDIT = PermissionCode.CONTENT_EDIT
PUBLISH = PermissionCode.CONTENT_PUBLISH
SEND = PermissionCode.MEMBERS_CIRCULARS_SEND
ALL_CODES = (EDIT, PUBLISH, SEND)
ALL_ACTIVE_RECIPIENTS = 3
ALL_ACTIVE_INACTIVE = 2
ALL_ACTIVE_EXCLUDED = 7
ROLE_UNION_RECIPIENTS = 2
ROLE_UNION_EXCLUDED = 5
TWO_RECIPIENTS = 2
THREE_RECIPIENTS = 3
FOUR_RECIPIENTS = 4
SEVEN = 7
REVISION_TWO = 2
PREVIEW_QUERY_BUDGET = 90
DETAIL_QUERY_BUDGET = 90
LIST_QUERY_BUDGET = 70
PAGE_SIZE = 25
PREVIEW_MEMBER_COUNT = 25
SEARCH_TOTAL = 28
SEARCH_SECOND_PAGE = 3
AUDIT_MIN_ENTRIES = 3
MATERIALIZE_BATCH = 50
LARGE_PLAIN_RICH_COUNT = 30
LINK_TARGET_COUNT = 5
LIST_CIRCULAR_QUERY_BUDGET = 8


def request_for(user, client):
    request = RequestFactory().post("/")
    request.user = user
    request.session = client.session
    return request


def role_account(name, *codes, verified=True):
    user = User.objects.create_user(
        f"{name}@example.invalid", password="Synthetic circular role passphrase 48!",
    )
    if codes:
        role = Role.objects.create(name=f"Rolle {name}")
        for code in codes:
            RolePermission.objects.create(role=role, permission=code)
        RoleAssignment.objects.create(user=user, role=role)
    MFADevice.objects.create(
        user=user, encrypted_seed=mfa.encrypt_seed(user, pyotp.random_base32()),
    )
    client = Client()
    client.force_login(user)
    if verified:
        session = client.session
        session[mfa.MARKER] = {
            "user": user.pk, "epoch": user.mfa_epoch, "at": int(timezone.now().timestamp()),
        }
        session.save()
    return user, client


def path(action, circular_id):
    return reverse(f"circulars_admin:{action}", kwargs={"circular_id": circular_id})


def make_member(actor, key, **options):
    member = Member.objects.create(
        member_number=f"CIRC-{key}-{uuid4().hex[:6]}",
        given_names=f"Demo {key}", family_name="Biene",
        contact_email=options.get("email", f"{key}@example.invalid"),
        user=options.get("user"),
        archived_at=timezone.now() if options.get("archived", False) else None,
    )
    today = timezone.localdate() - timedelta(days=1)
    if options.get("with_membership", True):
        Membership.objects.create(
            member=member, membership_type=MembershipType.objects.get(key="ORDINARY"),
            valid_from=today, recorded_by=actor,
        )
    if options.get("with_status", True):
        MembershipStatusPeriod.objects.create(
            member=member, status="active" if options.get("active", True) else "ended",
            valid_from=today, recorded_by=actor,
        )
    return member


def create_draft(client, **options):
    subject = options.get("subject", "Synthetisches Rundschreiben")
    body = options.get("body", "Synthetischer Inhalt")
    mode = options.get("mode", "all_active")
    roles = options.get("roles", ())
    rich = options.get("rich")
    response = client.post(reverse("circulars_admin:create"), {"subject": subject})
    assert response.status_code == HTTPStatus.FOUND
    circular_id = re.search(r"[0-9a-f-]{36}", response.url).group(0)
    circular = Circular.objects.get(pk=circular_id)
    data = {
        "expected": circular.revision, "subject": subject, "body": body,
        "recipient_mode": mode, "roles": [str(role.pk) for role in roles],
    }
    if rich is not None:
        data["rich"] = json.dumps(rich)
    response = client.post(path("edit", circular.pk), data)
    circular.refresh_from_db()
    return circular, response


def preview_page(client, circular):
    return client.get(path("preview", circular.pk))


def send_confirmed(client, circular, *, token=None, expected=None, confirm="on"):
    page = preview_page(client, circular)
    assert page.status_code == HTTPStatus.OK
    circular.refresh_from_db()
    return client.post(path("send", circular.pk), {
        "expected": circular.revision if expected is None else expected,
        "preview_token": page.context["preview_token"] if token is None else token,
        "confirm": confirm,
    })


def assert_unique_ids(response):
    ids = re.findall(r'\bid="([^"]+)"', response.content.decode())
    assert len(ids) == len(set(ids)), ids


def test_permissions_are_global_privileged_fresh_and_mfa_bound(local_cms):
    plain, plain_client = account("circ-plain")
    assert plain_client.get(reverse("circulars_admin:index")).status_code == HTTPStatus.FORBIDDEN
    assert plain_client.post(reverse("circulars_admin:create"), {"subject": "X"}).status_code == HTTPStatus.FORBIDDEN

    editor, editor_client = account("circ-editor", EDIT)
    assert editor_client.get(reverse("circulars_admin:index")).status_code == HTTPStatus.OK
    circular, response = create_draft(editor_client, subject="Rechteprüfung")
    assert response.status_code == HTTPStatus.FOUND
    assert editor_client.get(path("edit", circular.pk)).status_code == HTTPStatus.OK
    assert editor_client.get(path("preview", circular.pk)).status_code == HTTPStatus.OK
    assert editor_client.post(path("send", circular.pk), {
        "expected": circular.revision, "preview_token": "0" * 64, "confirm": "on",
    }).status_code == HTTPStatus.FORBIDDEN

    publisher, publisher_client = account("circ-publisher", PUBLISH)
    assert publisher_client.get(reverse("circulars_admin:index")).status_code == HTTPStatus.OK
    assert publisher_client.get(path("detail", circular.pk)).status_code == HTTPStatus.OK
    assert publisher_client.get(path("preview", circular.pk)).status_code == HTTPStatus.OK
    assert publisher_client.get(path("edit", circular.pk)).status_code == HTTPStatus.FORBIDDEN
    assert publisher_client.post(reverse("circulars_admin:create"), {"subject": "X"}).status_code == HTTPStatus.FORBIDDEN

    sender_only, sender_only_client = account("circ-send-only", SEND)
    assert sender_only_client.get(reverse("circulars_admin:index")).status_code == HTTPStatus.FORBIDDEN
    assert sender_only_client.post(path("send", circular.pk), {
        "expected": circular.revision, "preview_token": "0" * 64, "confirm": "on",
    }).status_code == HTTPStatus.FORBIDDEN

    scoped, scoped_client = account("circ-scoped", EDIT, PUBLISH, scope=("content", "home"))
    assert scoped_client.get(reverse("circulars_admin:index")).status_code == HTTPStatus.FORBIDDEN
    assert scoped_client.post(reverse("circulars_admin:create"), {"subject": "X"}).status_code == HTTPStatus.FORBIDDEN

    scoped_send, scoped_send_client = account("circ-scoped-send", PUBLISH)
    DirectPermissionGrant.objects.create(
        user=scoped_send, permission=SEND, scope_resource="members", scope_id="x",
    )
    assert scoped_send_client.get(reverse("circulars_admin:index")).status_code == HTTPStatus.OK
    assert scoped_send_client.post(path("send", circular.pk), {
        "expected": circular.revision, "preview_token": "0" * 64, "confirm": "on",
    }).status_code == HTTPStatus.FORBIDDEN

    no_mfa, no_mfa_client = account("circ-no-mfa", *ALL_CODES, verified=False)
    assert no_mfa_client.get(reverse("circulars_admin:index")).status_code == HTTPStatus.FORBIDDEN
    assert no_mfa_client.post(reverse("circulars_admin:create"), {"subject": "X"}).status_code == HTTPStatus.FORBIDDEN
    assert not Circular.objects.filter(created_by=no_mfa).exists()
    expired_client = Client()
    expired_client.force_login(editor)
    expired_session = expired_client.session
    expired_session[mfa.MARKER] = {
        "user": editor.pk, "epoch": editor.mfa_epoch,
        "at": int(timezone.now().timestamp()) - settings.SESSION_COOKIE_AGE - 1,
    }
    expired_session.save()
    assert expired_client.get(reverse("circulars_admin:index")).status_code == HTTPStatus.FORBIDDEN

    strict = Client(enforce_csrf_checks=True)
    strict.force_login(editor)
    assert strict.post(reverse("circulars_admin:create"), {"subject": "CSRF"}).status_code == HTTPStatus.FORBIDDEN
    assert not Circular.objects.filter(subject="CSRF").exists()

    grant = DirectPermissionGrant.objects.get(user=editor, permission=EDIT)
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    assert editor_client.get(reverse("circulars_admin:index")).status_code == HTTPStatus.FORBIDDEN
    assert editor_client.post(reverse("circulars_admin:create"), {"subject": "X"}).status_code == HTTPStatus.FORBIDDEN
    del plain, publisher, sender_only, scoped, scoped_send, no_mfa


def test_role_names_do_not_grant_and_required_codes_are_explicit(local_cms):
    user = User.objects.create_user("circ-office@example.invalid")
    role, _ = Role.objects.get_or_create(
        name="Vorsitzender Testamt", defaults={"office_hint": "1. Vorsitz"},
    )
    RoleAssignment.objects.create(user=user, role=role)
    assert not access.permissions(request_for(user, Client()))["read"]
    _, client = account("circ-role", EDIT)
    circular, _ = create_draft(client)
    preview = preview_page(client, circular)
    assert preview.status_code == HTTPStatus.OK
    assert preview.context["send_available"] is False
    content = preview.content.decode()
    assert f'action="{path("send", circular.pk)}"' not in content
    assert "Inhalte veröffentlichen" in content
    assert "Rundschreiben versenden" in content


def test_all_active_preview_union_dedup_exclusions_and_no_open_recipients(local_cms):
    actor, client = account("circ-all", *ALL_CODES)
    first = make_member(actor, "alpha")
    second = make_member(actor, "beta", email="beta@example.invalid")
    duplicate = make_member(actor, "duplicate", email="  DUP@Example.Invalid ")
    duplicate_active = make_member(actor, "duplicate-active", email="dup@example.invalid")
    archived = make_member(actor, "archived", archived=True)
    inactive = make_member(actor, "inactive", active=False)
    no_membership = make_member(actor, "no-membership", with_membership=False)
    missing = make_member(actor, "missing", email="")
    invalid = make_member(actor, "invalid", email="not-an-email")
    unsupported = make_member(actor, "unsupported", email="real@example.org")
    circular, response = create_draft(client, subject="Alle aktiven Mitglieder")
    assert response.status_code == HTTPStatus.FOUND
    page = preview_page(client, circular)
    assert page.status_code == HTTPStatus.OK
    summary = page.context["summary"]
    assert summary["recipient_count"] == ALL_ACTIVE_RECIPIENTS  # alpha, beta and the merged duplicate address
    assert summary["mode"] == "all_active"
    assert summary["excluded_by_reason"]["archived_member"] == 1
    assert summary["excluded_by_reason"]["inactive_member"] == ALL_ACTIVE_INACTIVE
    assert summary["excluded_by_reason"]["missing_email"] == 1
    assert summary["excluded_by_reason"]["invalid_email"] == 1
    assert summary["excluded_by_reason"]["unsupported_email"] == 1
    assert summary["excluded_by_reason"]["duplicate_email"] == 1
    assert summary["excluded_total"] == ALL_ACTIVE_EXCLUDED
    content = page.content.decode()
    for member in (first, second, duplicate, duplicate_active, archived, inactive, no_membership,
                   missing, invalid, unsupported):
        assert member.given_names not in content
        if member.contact_email.strip():
            assert member.contact_email.strip() not in content
    assert "recipients" not in page.context
    assert page.context["preview_token"]


def test_role_union_preview_per_role_counts_and_exclusions(local_cms):
    actor, client = account("circ-roles", *ALL_CODES)
    role_a = Role.objects.create(name="Rolle A")
    role_b = Role.objects.create(name="Rolle B")
    users = {
        name: User.objects.create_user(f"role-{name}@example.invalid")
        for name in ("a", "b", "dup", "missing", "inactive-member", "inactive-account")
    }
    users["inactive-account"].is_active = False
    users["inactive-account"].save(update_fields=["is_active"])
    unbound = User.objects.create_user("role-unbound@example.invalid")
    member_a = make_member(actor, "member-a", user=users["a"])
    member_b = make_member(actor, "member-b", user=users["b"])
    duplicate = make_member(actor, "member-dup", email=member_a.contact_email, user=users["dup"])
    missing_email = make_member(actor, "member-missing", email="", user=users["missing"])
    inactive_member = make_member(actor, "member-inactive", active=False, user=users["inactive-member"])
    inactive_account_member = make_member(
        actor, "member-inactive-account", user=users["inactive-account"],
    )
    offline_not_selected = make_member(actor, "member-offline")
    for user in (users["a"], users["b"], users["dup"], users["missing"],
                 users["inactive-member"], unbound):
        RoleAssignment.objects.create(user=user, role=role_a if user in (
            users["a"], users["dup"], unbound,
        ) else role_b)
    RoleAssignment.objects.create(user=users["a"], role=role_b)
    RoleAssignment.objects.create(user=users["inactive-account"], role=role_a)
    archived_role = Role.objects.create(name="Archiviert", is_active=False, archived_at=timezone.now())
    assert archived_role not in list(recipients.active_roles())
    circular, response = create_draft(
        client, subject="Rollenvereinigung", mode="roles", roles=(role_a, role_b),
    )
    assert response.status_code == HTTPStatus.FOUND
    page = preview_page(client, circular)
    assert page.status_code == HTTPStatus.OK
    summary = page.context["summary"]
    assert summary["recipient_count"] == ROLE_UNION_RECIPIENTS  # union, deduplicated
    roles = {row["name"]: row["recipient_count"] for row in summary["roles"]}
    assert roles == {"Rolle A": 1, "Rolle B": 2}
    assert summary["excluded_by_reason"]["duplicate_email"] == 1
    assert summary["excluded_by_reason"]["missing_email"] == 1
    assert summary["excluded_by_reason"]["inactive_member"] == 1
    assert summary["excluded_by_reason"]["unbound_account"] == 1
    assert summary["excluded_by_reason"]["inactive_account"] == 1
    assert summary["excluded_total"] == ROLE_UNION_EXCLUDED
    content = page.content.decode()
    for value in (member_a.contact_email, member_b.contact_email, member_a.given_names,
                  member_b.given_names, users["inactive-account"].email):
        assert value not in content
    assert "Rolle A" in content and "Rolle B" in content
    plan = recipients.compute_plan(Circular.RecipientMode.ROLES, [role_a, role_b])
    assert offline_not_selected.pk not in [row["member_id"] for row in plan.recipients]
    assert inactive_account_member.pk not in [row["member_id"] for row in plan.recipients]
    assert inactive_member.pk not in [row["member_id"] for row in plan.recipients]
    assert duplicate.pk not in [row["member_id"] for row in plan.recipients]
    assert missing_email.pk not in [row["member_id"] for row in plan.recipients]


def test_archived_or_inactive_role_selection_fails_closed(local_cms):
    actor, client = account("circ-role-archive", *ALL_CODES)
    role = Role.objects.create(name="Wird archiviert")
    make_member(actor, "member-role")
    circular, _ = create_draft(client, subject="Rollenarchiv", mode="roles", roles=(role,))
    Role.objects.filter(pk=role.pk).update(is_active=False, archived_at=timezone.now())
    page = preview_page(client, circular)
    assert page.status_code == HTTPStatus.OK
    assert "nicht mehr aktiv oder archiviert" in page.content.decode()
    assert page.context["send_available"] is False
    response = client.post(path("send", circular.pk), {
        "expected": circular.revision, "preview_token": "0" * 64, "confirm": "on",
    })
    assert response.status_code == HTTPStatus.CONFLICT
    assert not CircularDispatch.objects.filter(circular=circular).exists()
    assert not OutboxMessage.objects.filter(kind="circular").exists()
    inactive = Role.objects.create(name="Inaktiv", is_active=False)
    response = client.post(path("edit", circular.pk), {
        "expected": circular.revision, "subject": "Rollenarchiv", "body": "Inhalt",
        "recipient_mode": "roles", "roles": [str(inactive.pk), str(role.pk)],
    })
    assert response.status_code == HTTPStatus.OK
    assert response.context["form"].errors["roles"]


def oversized_rich_document():
    href = "https://example.invalid/" + "a" * 1800
    return rich_document(*[
        {"type": "paragraph", "content": [{
            "type": "text", "text": "X",
            "marks": [{"type": "link", "attrs": {"href": href}}],
        }]}
        for _ in range(110)
    ])



def large_plain_rich_document():
    href = "https://example.invalid/" + "a" * 900
    return rich_document(*[
        {"type": "paragraph", "content": [{
            "type": "text", "text": "X",
            "marks": [{"type": "link", "attrs": {"href": href}}],
        }]}
        for _ in range(LARGE_PLAIN_RICH_COUNT)
    ])


def publish_pages(client, keys):
    for key in keys:
        response = client.post(cms_path("edit", key), page_data(body=f"Seite {key}"))
        assert response.status_code == HTTPStatus.FOUND
        draft = Document.objects.get(pk=key).draft
        assert cms_publish(client, key, draft).status_code == HTTPStatus.FOUND


def make_public_event(title, offset=0):
    start = timezone.now() + timedelta(days=10 + offset)
    return Event.objects.create(
        title=title, starts_at=start, ends_at=start + timedelta(hours=1),
        audience="public", published=True, cancelled=False, capacity=10,
    )


def club_link_targets(keys):
    return rich_document({"type": "paragraph", "content": [
        {"type": "clubLink", "attrs": {
            "target": f"page:{key}", "label": f"Ziel {key}", "button": False,
        }}
        for key in keys
    ]})

def rich_circular_content():
    return rich_document(
        {"type": "heading", "attrs": {"level": 2}, "content": [{"type": "text", "text": "<script>alert(1)</script>"}]},
        {"type": "paragraph", "content": [
            {"type": "text", "text": "Sicherer Text", "marks": [{"type": "bold"}]},
            {"type": "text", "text": " "},
            {"type": "text", "text": "Extern", "marks": [{"type": "link", "attrs": {"href": "https://example.invalid/z"}}]},
        ]},
        {"type": "paragraph", "content": [
            {"type": "clubLink", "attrs": {"target": "action:account", "label": "Zum Konto", "button": True}},
        ]},
    )


def test_rich_content_validation_xss_media_rejection_and_unsafe_links(local_cms):
    actor, client = account("circ-rich", *ALL_CODES)
    make_member(actor, "rich-member")
    circular, response = create_draft(
        client, subject="Inhalt & Sicherheit", body="Fallback", rich=rich_circular_content(),
    )
    assert response.status_code == HTTPStatus.FOUND
    page = preview_page(client, circular)
    assert page.status_code == HTTPStatus.OK
    html = page.content.decode()
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "<script>alert(1)</script>" not in html
    assert 'href="https://example.invalid/z"' in html
    image_rich = rich_document({"type": "mediaImage", "attrs": {
        "id": str(uuid4()), "alt": "Bild", "caption": "Bild",
    }})
    response = client.post(path("edit", circular.pk), {
        "expected": circular.revision, "subject": "Bild", "body": "Bild",
        "recipient_mode": "all_active", "rich": json.dumps(image_rich),
    })
    assert response.context["form"].errors["rich"]
    assert Circular.objects.get(pk=circular.pk).revision == circular.revision
    bad_link = rich_document({"type": "paragraph", "content": [
        {"type": "text", "text": "Unsicher", "marks": [{"type": "link", "attrs": {"href": "http://example.invalid"}}]},
    ]})
    response = client.post(path("edit", circular.pk), {
        "expected": circular.revision, "subject": "Link", "body": "Link",
        "recipient_mode": "all_active", "rich": json.dumps(bad_link),
    })
    assert response.context["form"].errors["rich"]
    response = client.post(path("edit", circular.pk), {
        "expected": circular.revision, "subject": "Zeile\nZwei", "body": "Inhalt",
        "recipient_mode": "all_active",
    })
    assert response.context["form"].errors["subject"]
    response = client.post(path("edit", circular.pk), {
        "expected": circular.revision, "subject": "Ohne formatierten Inhalt", "body": "Inhalt",
        "recipient_mode": "all_active",
    })
    assert response.context["form"].errors["rich"]


def test_editor_asset_endpoint_authorization_and_response_with_temporary_asset(local_cms, tmp_path):
    script = tmp_path / "editor.js"
    script.write_text("/* synthetic editor asset */", encoding="utf-8")
    licenses = tmp_path / "LICENSES.txt"
    licenses.write_text("synthetic licenses", encoding="utf-8")
    asset_url = reverse("website:editor_asset")
    assert Client().get(asset_url).status_code == HTTPStatus.FORBIDDEN
    _, plain_client = account("circ-editor-asset-none")
    assert plain_client.get(asset_url).status_code == HTTPStatus.FORBIDDEN
    _, client = account("circ-editor-asset", EDIT)
    with patch(
        "website.cms_views.Path",
        side_effect=lambda value: licenses if str(value).endswith("LICENSES.txt") else script,
    ) as resolve_asset:
        response = client.get(asset_url)
        assert response.status_code == HTTPStatus.OK
        assert response["Content-Type"] == "text/javascript; charset=utf-8"
        assert b"".join(response.streaming_content) == b"/* synthetic editor asset */"
        license_response = client.get(reverse("website:editor_licenses"))
        assert license_response.status_code == HTTPStatus.OK
        assert license_response["Content-Type"] == "text/plain; charset=utf-8"
        assert b"".join(license_response.streaming_content) == b"synthetic licenses"
        expected_asset_calls = 2
        assert resolve_asset.call_count == expected_asset_calls
    with patch("website.cms_views.Path", return_value=tmp_path / "missing.js"):
        missing = client.get(asset_url)
    assert missing.status_code == HTTPStatus.NOT_FOUND


def test_rich_content_email_output_is_escaped_and_canonical(local_cms, mailoutbox):
    actor, client = account("circ-rich-mail", *ALL_CODES)
    make_member(actor, "rich-member")
    circular, _ = create_draft(
        client, subject="Inhalt & Sicherheit", body="Fallback", rich=rich_circular_content(),
    )
    response = send_confirmed(client, circular)
    assert response.status_code == HTTPStatus.FOUND
    dispatch = CircularDispatch.objects.get(circular=circular)
    assert "&lt;script&gt;" in dispatch.body_html and "<script>" not in dispatch.body_html
    assert "https://testserver/konto/" in dispatch.body_html
    assert outbox.run_batch() == {"sent": 1}
    message = mailoutbox[0]
    assert message.subject == "Inhalt & Sicherheit"
    plain = message.body
    html_body = message.alternatives[0][0]
    assert "Sicherer Text" in plain and "Zum Konto" in plain
    assert "https://testserver/konto/" in plain and "https://testserver/" in plain
    assert "https://example.invalid/z" in html_body
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_body
    assert "<script>alert(1)</script>" not in html_body
    assert "rich-member@example.invalid" not in plain
    assert "rich-member@example.invalid" not in html_body


def test_draft_edit_audit_revision_and_stale_forms(local_cms):
    actor, client = account("circ-edit", *ALL_CODES)
    make_member(actor, "edit-member")
    circular, response = create_draft(client, subject="Entwurf", body="Erste Fassung")
    assert response.status_code == HTTPStatus.FOUND
    assert CircularAudit.objects.filter(circular=circular, action="circular_created").count() == 1
    assert CircularAudit.objects.filter(circular=circular, action="circular_updated").count() == 1
    revised = client.post(path("edit", circular.pk), {
        "expected": circular.revision, "subject": "Entwurf geändert", "body": "Zweite Fassung",
        "recipient_mode": "all_active",
    })
    assert revised.status_code == HTTPStatus.FOUND
    circular.refresh_from_db()
    assert circular.revision == REVISION_TWO
    changes = CircularAudit.objects.filter(circular=circular, action="circular_updated").order_by("created_at")
    last = changes.last().details["changes"]
    assert last["subject"] == {"before": "Entwurf", "after": "Entwurf geändert"}
    assert last["content"] == {"before": "Vorherige Fassung", "after": "Neue Fassung"}
    stale = client.post(path("edit", circular.pk), {
        "expected": 1, "subject": "Veraltet", "body": "Inhalt", "recipient_mode": "all_active",
    })
    assert stale.status_code == HTTPStatus.OK and stale.context["form"].errors
    circular.refresh_from_db()
    assert circular.revision == REVISION_TWO and circular.subject == "Entwurf geändert"
    invalid_json = client.post(path("edit", circular.pk), {
        "expected": circular.revision, "subject": "", "body": "Text", "recipient_mode": "all_active",
    }, HTTP_ACCEPT="application/json")
    assert invalid_json.status_code == HTTPStatus.UNPROCESSABLE_ENTITY and "errors" in invalid_json.json()


def test_confirmed_snapshot_and_audit_are_immutable(local_cms):
    actor, client = account("circ-immutable", *ALL_CODES)
    make_member(actor, "edit-member")
    circular, _ = create_draft(client, subject="Entwurf", body="Erste Fassung")
    response = send_confirmed(client, circular)
    assert response.status_code == HTTPStatus.FOUND
    dispatch = CircularDispatch.objects.get(circular=circular)
    detail = client.get(path("detail", circular.pk))
    assert detail.status_code == HTTPStatus.OK
    content = detail.content.decode()
    assert "In Versand" in content
    assert "edit-member@example.invalid" not in content
    assert client.get(path("edit", circular.pk)).status_code == HTTPStatus.FOUND
    assert client.post(path("edit", circular.pk), {
        "expected": circular.revision, "subject": "Verändert", "body": "Verändert",
        "recipient_mode": "all_active",
    }).status_code == HTTPStatus.FORBIDDEN
    circular.refresh_from_db()
    assert circular.subject == "Entwurf"
    with pytest.raises(ValueError):
        CircularDispatch.objects.filter(pk=dispatch.pk).update(subject="Anders")
    with pytest.raises(ValueError):
        dispatch.save()
    with pytest.raises(ValueError):
        dispatch.delete()
    recipient = CircularRecipient.objects.get(dispatch=dispatch)
    recipient.email_digest = "x" * 64
    with pytest.raises(ValueError):
        recipient.save()
    with pytest.raises(ValueError):
        CircularRecipient.objects.filter(pk=recipient.pk).update(position=99)
    with pytest.raises(ValueError):
        recipient.delete()
    audit = CircularAudit.objects.filter(circular=circular).first()
    with pytest.raises(ValueError):
        CircularAudit.objects.filter(pk=audit.pk).update(action="changed")
    with pytest.raises(ValueError):
        audit.save()
    with pytest.raises(ValueError):
        audit.delete()
    assert "edit-member@example.invalid" not in json.dumps(list(
        CircularAudit.objects.filter(circular=circular).values_list("details", flat=True),
    ))


def test_snapshot_guard_blocks_field_and_attname_bypasses(local_cms):
    actor, client = account("circ-guard-bypass", *ALL_CODES)
    make_member(actor, "guard-member")
    circular, _ = create_draft(client, subject="Bypass", body="Inhalt")
    assert send_confirmed(client, circular).status_code == HTTPStatus.FOUND
    dispatch = CircularDispatch.objects.get(circular=circular)
    recipient = CircularRecipient.objects.get(dispatch=dispatch)
    audit = CircularAudit.objects.filter(circular=circular).first()
    other_member = make_member(actor, "guard-other")
    for key, value in (
        ("dispatch_id", uuid4()),
        ("dispatch", dispatch),
        ("member_id", other_member.pk),
        ("member", other_member),
        ("event_id", uuid4()),
        ("email_digest", "y" * 64),
        ("position", 41),
    ):
        with pytest.raises(ValueError):
            CircularRecipient.objects.filter(pk=recipient.pk).update(**{key: value})
    for field in (
        "dispatch", "dispatch_id", "event_id", "member", "member_id", "email_digest", "position",
    ):
        with pytest.raises(ValueError):
            CircularRecipient.objects.bulk_update([recipient], [field])
    for attr, value in (
        ("dispatch_id", uuid4()),
        ("member", other_member),
        ("member_id", other_member.pk),
        ("event_id", uuid4()),
        ("email_digest", "z" * 64),
        ("position", 42),
    ):
        fresh = CircularRecipient.objects.get(pk=recipient.pk)
        setattr(fresh, attr, value)
        with pytest.raises(ValueError):
            fresh.save()
    with pytest.raises(ValueError):
        CircularRecipient.objects.filter(pk=recipient.pk).delete()
    with pytest.raises(ValueError):
        CircularDispatch.objects.filter(pk=dispatch.pk).delete()
    with pytest.raises(ValueError):
        CircularDispatch.objects.filter(pk=dispatch.pk).bulk_update([dispatch], ["subject"])
    with pytest.raises(ValueError):
        CircularDispatch.objects.bulk_create(
            [dispatch], update_conflicts=True, update_fields=["subject"],
        )
    with pytest.raises(ValueError):
        CircularRecipient.objects.bulk_create(
            [recipient], update_conflicts=True, unique_fields=["event_id"],
            update_fields=["position"],
        )
    with pytest.raises(ValueError):
        CircularRecipient.objects.bulk_create([recipient], None, False, True)
    with pytest.raises(ValueError):
        CircularAudit.objects.filter(pk=audit.pk).delete()
    with pytest.raises(ValueError):
        CircularAudit.objects.filter(pk=audit.pk).bulk_update([audit], ["action"])
    with pytest.raises(ValueError):
        CircularAudit.objects.bulk_create([audit], update_conflicts=True, update_fields=["action"])


def test_preview_token_binding_stale_confirmation_and_idempotent_double_send(local_cms):
    actor, client = account("circ-confirm", *ALL_CODES)
    make_member(actor, "confirm-one")
    circular, _ = create_draft(client, subject="Bestätigung", body="Inhalt")
    preview = preview_page(client, circular)
    token = preview.context["preview_token"]
    assert preview.status_code == HTTPStatus.OK
    assert_unique_ids(preview)
    stale = client.post(path("send", circular.pk), {
        "expected": circular.revision + 1, "preview_token": token, "confirm": "on",
    })
    assert stale.status_code == HTTPStatus.CONFLICT
    assert not CircularDispatch.objects.filter(circular=circular).exists()
    assert not OutboxMessage.objects.filter(kind="circular").exists()
    assert CircularAudit.objects.filter(circular=circular, action="circular_confirmed").count() == 0
    make_member(actor, "confirm-two")
    changed = client.post(path("send", circular.pk), {
        "expected": circular.revision, "preview_token": token, "confirm": "on",
    })
    assert changed.status_code == HTTPStatus.CONFLICT
    assert "nicht mehr aktuell" in changed.content.decode()
    assert not CircularDispatch.objects.filter(circular=circular).exists()
    fresh = preview_page(client, circular)
    fresh_token = fresh.context["preview_token"]
    assert fresh.context["summary"]["recipient_count"] == TWO_RECIPIENTS
    missing_confirm = client.post(path("send", circular.pk), {
        "expected": circular.revision, "preview_token": fresh_token,
    })
    assert missing_confirm.status_code == HTTPStatus.BAD_REQUEST
    assert not CircularDispatch.objects.filter(circular=circular).exists()
    first = client.post(path("send", circular.pk), {
        "expected": circular.revision, "preview_token": fresh_token, "confirm": "on",
    })
    assert first.status_code == HTTPStatus.FOUND
    dispatch = CircularDispatch.objects.get(circular=circular)
    assert dispatch.recipient_count == TWO_RECIPIENTS
    assert CircularRecipient.objects.filter(dispatch=dispatch).count() == TWO_RECIPIENTS
    jobs = OutboxMessage.objects.filter(kind="circular").count()
    assert jobs == TWO_RECIPIENTS
    assert CircularAudit.objects.filter(circular=circular, action="circular_confirmed").count() == 1
    second = client.post(path("send", circular.pk), {
        "expected": circular.revision, "preview_token": fresh_token, "confirm": "on",
    })
    assert second.status_code == HTTPStatus.FOUND
    assert CircularDispatch.objects.filter(circular=circular).count() == 1
    assert CircularRecipient.objects.filter(dispatch=dispatch).count() == TWO_RECIPIENTS
    assert OutboxMessage.objects.filter(kind="circular").count() == jobs
    assert circular_notifications.materialize_due() == {"queued": 0, "skipped": 0}
    assert client.get(path("preview", circular.pk)).status_code == HTTPStatus.FOUND
    detail = client.get(path("detail", circular.pk))
    assert detail.status_code == HTTPStatus.OK
    content = detail.content.decode()
    assert "confirm-one@example.invalid" not in content
    assert "confirm-two@example.invalid" not in content


def test_confirmation_rolls_back_atomically_on_materialization_failure(local_cms):
    actor, client = account("circ-rollback", *ALL_CODES)
    make_member(actor, "rollback-member")
    circular, _ = create_draft(client, subject="Rollback", body="Inhalt")
    page = preview_page(client, circular)
    token = page.context["preview_token"]
    circular.refresh_from_db()
    request = request_for(actor, client)
    with patch(
        "circulars.notifications.materialize_due",
        side_effect=RuntimeError("synthetic materialization failure"),
    ), pytest.raises(RuntimeError):
        services.confirm_and_send(
            request, circular.pk, expected=circular.revision, preview_token=token,
        )
    assert not CircularDispatch.objects.filter(circular=circular).exists()
    assert not CircularRecipient.objects.exists()
    assert not OutboxMessage.objects.filter(kind="circular").exists()
    assert not CircularAudit.objects.filter(circular=circular, action="circular_confirmed").exists()
    assert CircularAudit.objects.filter(circular=circular, action="circular_updated").exists()
    # The untouched draft can still be previewed and confirmed afterwards.
    assert preview_page(client, circular).status_code == HTTPStatus.OK


def test_worker_delivery_revalidation_errors_and_bounded_capacity(local_cms, mailoutbox):
    actor, client = account("circ-worker", *ALL_CODES)
    make_member(actor, "a")
    member_b = make_member(actor, "b")
    make_member(actor, "c")
    circular, _ = create_draft(client, subject="Worker", body="Arbeiterinhalt")
    with patch("notifications.outbox.MAX_QUEUE", 1):
        response = send_confirmed(client, circular)
        assert response.status_code == HTTPStatus.FOUND
        dispatch = CircularDispatch.objects.get(circular=circular)
        assert dispatch.recipient_count == THREE_RECIPIENTS
        assert CircularRecipient.objects.filter(dispatch=dispatch, queued_at__isnull=False).count() == 1
        assert OutboxMessage.objects.filter(kind="circular").count() == 1
        call_command("mail_outbox", "--scheduled", stdout=StringIO())
        assert len(mailoutbox) == 1
        assert CircularRecipient.objects.filter(dispatch=dispatch, queued_at__isnull=False).count() == TWO_RECIPIENTS
        Member.objects.filter(pk=member_b.pk).update(archived_at=timezone.now())
        call_command("mail_outbox", "--scheduled", stdout=StringIO())
        assert len(mailoutbox) == 1
        assert CircularRecipient.objects.filter(dispatch=dispatch, queued_at__isnull=False).count() == THREE_RECIPIENTS
        call_command("mail_outbox", "--scheduled", stdout=StringIO())
        call_command("mail_outbox", "--scheduled", stdout=StringIO())
    assert len(mailoutbox) == TWO_RECIPIENTS
    assert OutboxMessage.objects.filter(
        kind="circular", state="cancelled", error_code="circular_unavailable",
    ).count() == 1
    detail = client.get(path("detail", circular.pk))
    assert detail.status_code == HTTPStatus.OK
    content = detail.content.decode()
    assert "Nicht zugestellt" in content
    assert "b@example.invalid" not in content
    summary = selectors.delivery_summaries([dispatch.pk])[dispatch.pk]
    assert summary["total"] == THREE_RECIPIENTS
    assert summary["counts"]["sent"] == TWO_RECIPIENTS
    assert summary["counts"]["cancelled"] == 1
    assert summary["errors"]
    issues = client.get(reverse("circulars_admin:index"), {"status": "issues"})
    assert issues.status_code == HTTPStatus.OK
    assert issues.context["page"].paginator.count == 1
    assert_unique_ids(detail)


def test_materialize_skips_revalidation_failure_and_retains_terminal_history(local_cms, mailoutbox):
    actor, client = account("circ-materialize", *ALL_CODES)
    one = make_member(actor, "mat-one", email="mat-one@example.invalid")
    two = make_member(actor, "mat-two", email="mat-two@example.invalid")
    circular, _ = create_draft(client, subject="Nachprüfung", body="Inhalt")
    with patch("notifications.outbox.MAX_QUEUE", 0):
        response = send_confirmed(client, circular)
        assert response.status_code == HTTPStatus.FOUND
    dispatch = CircularDispatch.objects.get(circular=circular)
    assert OutboxMessage.objects.filter(kind="circular").count() == 0
    Member.objects.filter(pk=one.pk).update(contact_email="mat-one-neu@example.invalid")
    result = circular_notifications.materialize_due()
    assert result == {"queued": 1, "skipped": 1}
    skipped = CircularRecipient.objects.get(dispatch=dispatch, member=one)
    assert skipped.skipped_reason == "email_changed"
    assert outbox.run_batch() == {"sent": 1}
    assert len(mailoutbox) == 1 and mailoutbox[0].to == ["mat-two@example.invalid"]
    job = OutboxMessage.objects.get(kind="circular")
    OutboxMessage.objects.filter(pk=job.pk).update(
        updated_at=timezone.now() - outbox.RETENTION - timedelta(seconds=1),
    )
    outbox.maintain()
    assert not OutboxMessage.objects.filter(pk=job.pk).exists()
    recipient = CircularRecipient.objects.get(dispatch=dispatch, member=two)
    assert recipient.mail_event is None and recipient.mail_state == "sent"
    summary = selectors.delivery_summaries([dispatch.pk])[dispatch.pk]
    assert summary["counts"]["sent"] == 1
    assert summary["counts"]["skipped"] == 1
    assert outbox.run_batch() == {}
    assert len(mailoutbox) == 1


def test_restore_fence_and_transport_gate_block_confirmation_and_materialization(local_cms, mailoutbox):
    actor, client = account("circ-fence", *ALL_CODES)
    make_member(actor, "fence-member")
    circular, _ = create_draft(client, subject="Sperre", body="Inhalt")
    with patch("accounts.role_admin.local_enabled", return_value=True):
        outbox.quarantine_restored()
    assert outbox.restore_quarantine_active()
    response = send_confirmed(client, circular)
    assert response.status_code == HTTPStatus.CONFLICT
    assert "Wiederherstellung" in response.content.decode()
    assert not CircularDispatch.objects.filter(circular=circular).exists()
    RestoreQuarantine.objects.filter(pk=1).update(active=False)
    with patch("circulars.notifications.mail.transport_ready", return_value=False):
        page = preview_page(client, circular)
        assert page.status_code == HTTPStatus.OK
        assert page.context["send_available"] is False
        response = client.post(path("send", circular.pk), {
            "expected": circular.revision, "preview_token": page.context["preview_token"],
            "confirm": "on",
        })
        assert response.status_code == HTTPStatus.CONFLICT
    assert not CircularDispatch.objects.filter(circular=circular).exists()
    assert not OutboxMessage.objects.filter(kind="circular").exists()
    # Confirm once the gate reopens, then quarantine the queued job: the
    # restored-outbox entry becomes visibly uncertain and is never resent.
    assert send_confirmed(client, circular).status_code == HTTPStatus.FOUND
    job = OutboxMessage.objects.get(kind="circular")
    assert job.state == "pending"
    with patch("accounts.role_admin.local_enabled", return_value=True):
        outbox.quarantine_restored()
    job.refresh_from_db()
    assert job.state == "uncertain" and job.error_code == "restore_review"
    assert not job.encrypted_payload
    assert circular_notifications.materialize_due() == {"queued": 0, "skipped": 0}
    assert outbox.run_batch() == {}
    assert not mailoutbox
    detail = client.get(path("detail", circular.pk))
    assert "Unklar" in detail.content.decode()
    assert "Nach Wiederherstellung gesperrt" in detail.content.decode()
    # Unqueued snapshot rows are also quarantined fail-closed on restore: they
    # could have been materialized after the backup and must not send twice.
    RestoreQuarantine.objects.filter(pk=1).update(active=False)
    pending_circular, _ = create_draft(client, subject="Offene Zeilen", body="Inhalt")
    with patch("notifications.outbox.MAX_QUEUE", 0):
        assert send_confirmed(client, pending_circular).status_code == HTTPStatus.FOUND
    pending_dispatch = CircularDispatch.objects.get(circular=pending_circular)
    assert CircularRecipient.objects.filter(
        dispatch=pending_dispatch, mail_state="", skipped_reason="",
    ).count() == 1
    with patch("accounts.role_admin.local_enabled", return_value=True):
        outbox.quarantine_restored()
    row = CircularRecipient.objects.get(dispatch=pending_dispatch)
    assert row.mail_state == "uncertain" and row.mail_error == "restore_review"
    RestoreQuarantine.objects.filter(pk=1).update(active=False)
    assert circular_notifications.materialize_due() == {"queued": 0, "skipped": 0}
    assert not CircularRecipient.objects.filter(
        dispatch=pending_dispatch, mail_event__isnull=False,
    ).exists()


def test_outbox_unknown_delivery_is_visible_and_never_retried(local_cms, mailoutbox):
    actor, client = account("circ-unknown", *ALL_CODES)
    make_member(actor, "unknown-member")
    circular, _ = create_draft(client, subject="Unklar", body="Inhalt")
    assert send_confirmed(client, circular).status_code == HTTPStatus.FOUND
    job = OutboxMessage.objects.get(kind="circular")
    claimed = outbox.claim()
    assert claimed.pk == job.pk
    with patch("notifications.outbox.get_connection") as backend_factory:
        backend = backend_factory.return_value
        backend.open.return_value = None
        backend.send_messages.side_effect = OSError("synthetic unknown")
        backend.close.return_value = None
        assert outbox.process(claimed) == "uncertain"
    job.refresh_from_db()
    assert job.state == "uncertain" and job.error_code == "send_unknown"
    assert not job.encrypted_payload
    assert not mailoutbox
    with pytest.raises(ValidationError):
        outbox.retry_dead(job.pk)
    assert outbox.run_batch() == {}
    detail = client.get(path("detail", circular.pk))
    assert "Unklar" in detail.content.decode()
    assert "Sendung unklar" in detail.content.decode()


def _authenticated_requests(actor, client):
    second_client = Client()
    second_client.force_login(actor)
    session = second_client.session
    session[mfa.MARKER] = dict(client.session[mfa.MARKER])
    session.save()
    return [request_for(actor, client), request_for(actor, second_client)]


@pytest.mark.django_db(transaction=True)
def test_parallel_confirmation_creates_only_one_snapshot(local_cms):
    MembershipType.objects.get_or_create(key="ORDINARY", defaults={"name": "Ordentlich"})
    RestoreQuarantine.objects.get_or_create(pk=1, defaults={"active": False})
    actor, client = account("circ-race", *ALL_CODES)
    make_member(actor, "race-one")
    make_member(actor, "race-two")
    circular, _ = create_draft(client, subject="Parallel", body="Inhalt")
    page = preview_page(client, circular)
    token = page.context["preview_token"]
    circular.refresh_from_db()
    requests = _authenticated_requests(actor, client)
    barrier = Barrier(2)

    def confirm(index):
        close_old_connections()
        try:
            barrier.wait(timeout=10)
            try:
                dispatch = services.confirm_and_send(
                    requests[index], circular.pk,
                    expected=circular.revision, preview_token=token,
                )
                return dispatch.pk
            except (ValidationError, PermissionDenied):
                return "conflict"
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(confirm, range(2)))
    assert len([value for value in outcomes if value != "conflict"]) == 1
    assert outcomes.count("conflict") == 1
    dispatch = CircularDispatch.objects.get(circular=circular)
    assert CircularRecipient.objects.filter(dispatch=dispatch).count() == TWO_RECIPIENTS
    assert OutboxMessage.objects.filter(kind="circular").count() == TWO_RECIPIENTS


@pytest.mark.django_db(transaction=True)
def test_parallel_materialization_is_idempotent(local_cms):
    MembershipType.objects.get_or_create(key="ORDINARY", defaults={"name": "Ordentlich"})
    RestoreQuarantine.objects.get_or_create(pk=1, defaults={"active": False})
    actor, client = account("circ-mat-race", *ALL_CODES)
    make_member(actor, "mat-a")
    make_member(actor, "mat-b")
    pending_circular, _ = create_draft(client, subject="Materialisieren", body="Inhalt")
    with patch("notifications.outbox.MAX_QUEUE", 0):
        assert send_confirmed(client, pending_circular).status_code == HTTPStatus.FOUND
    pending_dispatch = CircularDispatch.objects.get(circular=pending_circular)
    pending_count = CircularRecipient.objects.filter(dispatch=pending_dispatch).count()
    assert pending_count == TWO_RECIPIENTS
    before_jobs = OutboxMessage.objects.filter(kind="circular").count()
    results = []
    barrier = Barrier(2)

    def materialize(_index):
        close_old_connections()
        try:
            barrier.wait(timeout=10)
            results.append(circular_notifications.materialize_due())
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(materialize, range(2)))
    assert sum(item["queued"] for item in results) == pending_count
    assert OutboxMessage.objects.filter(kind="circular").count() == before_jobs + pending_count
    assert CircularRecipient.objects.filter(
        dispatch=pending_dispatch, mail_event__isnull=False,
    ).count() == pending_count


def test_preview_and_detail_query_growth_is_bounded(local_cms):
    actor, client = account("circ-query", *ALL_CODES)
    for index in range(5):
        make_member(actor, f"query-{index}")
    circular, _ = create_draft(client, subject="Abfragen", body="Inhalt")
    with CaptureQueriesContext(connection) as small:
        page = preview_page(client, circular)
    assert page.status_code == HTTPStatus.OK
    for index in range(5, 25):
        make_member(actor, f"query-{index}")
    with CaptureQueriesContext(connection) as large:
        page = preview_page(client, circular)
    assert page.status_code == HTTPStatus.OK
    assert len(large) <= len(small) + 2, (len(small), len(large))
    assert len(large) <= PREVIEW_QUERY_BUDGET, len(large)
    send = client.post(path("send", circular.pk), {
        "expected": circular.revision, "preview_token": page.context["preview_token"],
        "confirm": "on",
    })
    assert send.status_code == HTTPStatus.FOUND
    dispatch = CircularDispatch.objects.get(circular=circular)
    assert dispatch.recipient_count == PREVIEW_MEMBER_COUNT
    with CaptureQueriesContext(connection) as detail_small:
        detail = client.get(path("detail", circular.pk))
    assert detail.status_code == HTTPStatus.OK
    assert len(detail_small) <= DETAIL_QUERY_BUDGET, len(detail_small)
    assert_unique_ids(detail)


def test_list_search_filter_pagination_and_unique_ids(local_cms):
    actor, client = account("circ-query-list", *ALL_CODES)
    make_member(actor, "query-member")
    confirmed_circular, _ = create_draft(client, subject="Bestaetigt", body="Inhalt")
    assert send_confirmed(client, confirmed_circular).status_code == HTTPStatus.FOUND
    for index in range(28):
        create_draft(client, subject=f"Suche {index:02d}", body=f"Inhalt {index}")
    with CaptureQueriesContext(connection) as list_queries:
        listing = client.get(reverse("circulars_admin:index"), {"q": "Suche"})
    assert listing.status_code == HTTPStatus.OK
    assert listing.context["page"].paginator.count == SEARCH_TOTAL
    assert len(listing.context["page"]) == PAGE_SIZE
    second_page = client.get(reverse("circulars_admin:index"), {"q": "Suche", "page": 2})
    assert second_page.status_code == HTTPStatus.OK
    assert len(second_page.context["page"]) == SEARCH_SECOND_PAGE
    assert len(list_queries) <= LIST_QUERY_BUDGET, len(list_queries)
    assert "Suche 27" in listing.content.decode()
    assert "Suche 00" not in listing.content.decode()
    assert "Suche 00" in second_page.content.decode()
    filtered = client.get(reverse("circulars_admin:index"), {"status": "draft"})
    assert filtered.status_code == HTTPStatus.OK
    assert filtered.context["page"].paginator.count == SEARCH_TOTAL
    confirmed = client.get(reverse("circulars_admin:index"), {"status": "confirmed"})
    assert confirmed.status_code == HTTPStatus.OK
    assert confirmed.context["page"].paginator.count == 1
    issues = client.get(reverse("circulars_admin:index"), {"status": "issues"})
    assert issues.status_code == HTTPStatus.OK
    for response in (listing, second_page, filtered, confirmed, issues):
        assert_unique_ids(response)


def test_navigation_and_editor_shared_toolbar_for_circulars(local_cms):
    actor, client = account("circ-nav", *ALL_CODES)
    make_member(actor, "nav-member")
    circular, _ = create_draft(client, subject="Navigation", body="Inhalt")
    home = client.get(reverse("accounts:home"))
    html = home.content.decode()
    nav = html.split('aria-label="Kontonavigation"', 1)[1].split("</nav>", 1)[0]
    assert reverse("circulars_admin:index") in nav and "Rundschreiben" in nav
    assert portal.NAVIGATION["circulars"].group == "club"
    editor_page = client.get(path("edit", circular.pk))
    assert editor_page.status_code == HTTPStatus.OK
    content = editor_page.content.decode()
    assert 'data-editor-mode="email"' in content
    assert "data-rich-editor" in content
    assert 'data-command="bold"' in content and 'data-command="table"' in content
    assert 'id="editor-image"' not in content
    assert "data-image-upload" not in content
    assert "data-selected-image" not in content
    assert "data-upload-url" not in content
    assert "data-media-template" not in content
    assert "Bild hochladen" not in content
    assert 'data-link-check-url="' + path("editor_link_check", circular.pk) + '"' in content
    assert "Inhalt des Rundschreibens" in content
    assert reverse("website:editor_asset") in content
    assert_unique_ids(editor_page)
    targets = client.get(path("editor_targets", circular.pk), {"q": "Mitglieder"})
    assert targets.status_code == HTTPStatus.OK
    assert any(item[0] == "action:account" for item in targets.json()["targets"])
    _, publisher_client = account("circ-nav-pub", PUBLISH)
    assert publisher_client.get(path("editor_targets", circular.pk)).status_code == HTTPStatus.FORBIDDEN
    assert publisher_client.get(path("edit", circular.pk)).status_code == HTTPStatus.FORBIDDEN
    listing = publisher_client.get(reverse("circulars_admin:index"))
    assert listing.status_code == HTTPStatus.OK
    assert "Rundschreiben anlegen" not in listing.content.decode()
    assert_unique_ids(listing)


def test_audit_display_has_no_recipient_pii_and_no_public_route(local_cms):
    actor, client = account("circ-audit", *ALL_CODES)
    make_member(actor, "audit-member")
    circular, _ = create_draft(client, subject="Audit", body="Inhalt")
    assert send_confirmed(client, circular).status_code == HTTPStatus.FOUND
    detail = client.get(path("detail", circular.pk))
    page, entries = audit_history.paginated_entries(detail.wsgi_request, circular)
    assert page.paginator.count >= AUDIT_MIN_ENTRIES
    rendered = json.dumps(entries, default=str)
    assert "audit-member@example.invalid" not in rendered
    assert "Demo audit-member" not in rendered
    assert "Konto #" in rendered
    assert "audit-member@example.invalid" not in detail.content.decode()
    anonymous = Client()
    assert anonymous.get(path("detail", circular.pk)).status_code == HTTPStatus.FORBIDDEN
    assert anonymous.get(path("preview", circular.pk)).status_code == HTTPStatus.FORBIDDEN
    assert anonymous.get(reverse("circulars_admin:index")).status_code == HTTPStatus.FORBIDDEN
    assert "Audit" not in anonymous.get(reverse("website:home")).content.decode()
    assert client.get(path("detail", uuid4())).status_code == HTTPStatus.NOT_FOUND
    assert anonymous.get(path("detail", uuid4())).status_code == HTTPStatus.FORBIDDEN
    assert "Audit" in client.get(path("detail", circular.pk)).content.decode()


def test_rendered_size_limits_reject_drafts_and_invalid_snapshots_fail_closed(local_cms):
    actor, client = account("circ-size", *ALL_CODES)
    make_member(actor, "size-member")
    document = rendering.plain_document("xy")
    with patch.object(rendering, "MAX_HTML_LENGTH", 1), pytest.raises(ValidationError, match="zu groß"):
        rendering.render_bodies(document)
    with patch.object(rendering, "MAX_TEXT_LENGTH", 1), pytest.raises(ValidationError, match="zu groß"):
        rendering.render_bodies(document)
    oversized = oversized_rich_document()
    with pytest.raises(ValidationError, match="zu groß"):
        rendering.render_bodies(oversized)
    circular, response = create_draft(client, subject="Größengrenze", body="Inhalt")
    assert response.status_code == HTTPStatus.FOUND
    revision = circular.revision
    rejected = client.post(path("edit", circular.pk), {
        "expected": revision, "subject": "Größengrenze", "body": "Inhalt",
        "recipient_mode": "all_active", "rich": json.dumps(oversized),
    })
    assert rejected.status_code == HTTPStatus.OK
    assert rejected.context["form"].errors["rich"]
    assert "zu groß" in " ".join(rejected.context["form"].errors["rich"])
    with patch.object(rendering, "MAX_HTML_LENGTH", 5):
        plain_rejected = client.post(path("edit", circular.pk), {
            "expected": revision, "subject": "Größengrenze", "body": "Sichtbarer Text",
            "recipient_mode": "all_active",
        })
    assert plain_rejected.status_code == HTTPStatus.OK
    assert plain_rejected.context["form"].errors["body"]
    assert "zu groß" in " ".join(plain_rejected.context["form"].errors["body"])
    circular.refresh_from_db()
    assert circular.revision == revision
    Circular.objects.filter(pk=circular.pk).update(rich=oversized)
    page = preview_page(client, circular)
    assert page.status_code == HTTPStatus.OK
    assert "zu groß" in page.content.decode()
    assert page.context["has_preview"] is False
    assert page.context["send_available"] is False
    assert page.context["preview_token"] == ""
    send = client.post(path("send", circular.pk), {
        "expected": circular.revision, "preview_token": "a" * 64, "confirm": "on",
    })
    assert send.status_code == HTTPStatus.CONFLICT
    assert not CircularDispatch.objects.filter(circular=circular).exists()
    assert not OutboxMessage.objects.filter(kind="circular").exists()


def test_invalid_snapshot_is_rejected_by_mail_content_and_marked_terminal(local_cms):
    actor, client = account("circ-invalid-snapshot", *ALL_CODES)
    make_member(actor, "snapshot-member")
    snapshot_circular, _ = create_draft(client, subject="Snapshot-Größe", body="Inhalt")
    with patch("notifications.outbox.MAX_QUEUE", 0):
        assert send_confirmed(client, snapshot_circular).status_code == HTTPStatus.FOUND
    dispatch = CircularDispatch.objects.get(circular=snapshot_circular)
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE circulars_circulardispatch SET body_html = %s WHERE id = %s",
            ["x" * (rendering.MAX_HTML_LENGTH + 1), dispatch.pk],
        )
    dispatch.refresh_from_db()
    with pytest.raises(ValidationError):
        circular_notifications.mail_content(circular_notifications.context_for(dispatch))
    result = circular_notifications.materialize_due()
    assert result == {"queued": 0, "skipped": 0, "failed": 1}
    recipient = CircularRecipient.objects.get(dispatch=dispatch)
    assert recipient.mail_state == "dead" and recipient.mail_error == "invalid_snapshot"
    detail = client.get(path("detail", snapshot_circular.pk))
    content = detail.content.decode()
    assert "Fehlgeschlagen" in content
    assert "Ungültiger Snapshot" in content


def test_queue_full_marks_invalid_snapshot_terminal_and_keeps_valid_rows_pending(local_cms):
    actor, client = account("circ-queue-invalid", *ALL_CODES)
    make_member(actor, "queue-member")
    bad_circular, _ = create_draft(client, subject="Voll kaputt", body="Inhalt")
    good_circular, _ = create_draft(client, subject="Voll wartend", body="Inhalt")
    with patch("notifications.outbox.MAX_QUEUE", 0):
        assert send_confirmed(client, bad_circular).status_code == HTTPStatus.FOUND
        assert send_confirmed(client, good_circular).status_code == HTTPStatus.FOUND
    bad_dispatch = CircularDispatch.objects.get(circular=bad_circular)
    good_dispatch = CircularDispatch.objects.get(circular=good_circular)
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE circulars_circulardispatch SET body_plain = %s WHERE id = %s",
            ["x" * (rendering.MAX_TEXT_LENGTH + 1), bad_dispatch.pk],
        )
    with patch("notifications.outbox.MAX_QUEUE", 0):
        result = circular_notifications.materialize_due()
    assert result == {"queued": 0, "skipped": 0, "failed": 1}
    bad_row = CircularRecipient.objects.get(dispatch=bad_dispatch)
    assert bad_row.mail_state == "dead" and bad_row.mail_error == "invalid_snapshot"
    good_row = CircularRecipient.objects.get(dispatch=good_dispatch)
    assert good_row.queued_at is None and good_row.mail_state == ""
    assert not OutboxMessage.objects.filter(kind="circular").exists()
    detail = client.get(path("detail", good_circular.pk))
    assert detail.status_code == HTTPStatus.OK
    assert "Wartend" in detail.content.decode()
    with patch("notifications.outbox.MAX_QUEUE", 10):
        released = circular_notifications.materialize_due()
    assert released == {"queued": 1, "skipped": 0}
    good_row.refresh_from_db()
    assert good_row.queued_at is not None and good_row.mail_event_id is not None
    assert OutboxMessage.objects.filter(kind="circular").count() == 1


def test_materialize_invalid_snapshot_does_not_block_other_dispatches(local_cms):
    actor, client = account("circ-hol", *ALL_CODES)
    make_member(actor, "hol-member")
    bad_circular, _ = create_draft(client, subject="HOL kaputt", body="Inhalt")
    good_circular, _ = create_draft(client, subject="HOL gut", body="Inhalt")
    with patch("notifications.outbox.MAX_QUEUE", 0):
        assert send_confirmed(client, bad_circular).status_code == HTTPStatus.FOUND
        assert send_confirmed(client, good_circular).status_code == HTTPStatus.FOUND
    bad_dispatch = CircularDispatch.objects.get(circular=bad_circular)
    good_dispatch = CircularDispatch.objects.get(circular=good_circular)
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE circulars_circulardispatch SET body_html = %s WHERE id = %s",
            ["x" * (rendering.MAX_HTML_LENGTH + 1), bad_dispatch.pk],
        )
    result = circular_notifications.materialize_due()
    assert result == {"queued": 1, "skipped": 0, "failed": 1}
    bad_row = CircularRecipient.objects.get(dispatch=bad_dispatch)
    assert bad_row.mail_state == "dead" and bad_row.mail_error == "invalid_snapshot"
    good_row = CircularRecipient.objects.get(dispatch=good_dispatch)
    assert good_row.queued_at is not None and good_row.mail_event_id is not None
    assert OutboxMessage.objects.filter(kind="circular").count() == 1


def test_materialize_generic_item_failure_is_isolated_and_visible(local_cms):
    actor, client = account("circ-item-isolation", *ALL_CODES)
    make_member(actor, "isolation-member")
    bad_circular, _ = create_draft(client, subject="Fehlerkaputt", body="Inhalt")
    good_circular, _ = create_draft(client, subject="Fehlergut", body="Inhalt")
    with patch("notifications.outbox.MAX_QUEUE", 0):
        assert send_confirmed(client, bad_circular).status_code == HTTPStatus.FOUND
        assert send_confirmed(client, good_circular).status_code == HTTPStatus.FOUND
    bad_dispatch = CircularDispatch.objects.get(circular=bad_circular)
    good_dispatch = CircularDispatch.objects.get(circular=good_circular)
    real_materialize = circular_notifications._materialize_item

    def flaky(item, *args, **kwargs):
        if item.dispatch_id == bad_dispatch.pk:
            raise RuntimeError("synthetic materialization crash")
        return real_materialize(item, *args, **kwargs)

    with patch("circulars.notifications._materialize_item", side_effect=flaky):
        result = circular_notifications.materialize_due()
    assert result == {"queued": 1, "skipped": 0, "failed": 1}
    bad_row = CircularRecipient.objects.get(dispatch=bad_dispatch)
    assert bad_row.mail_state == "dead" and bad_row.mail_error == "materialization_error"
    good_row = CircularRecipient.objects.get(dispatch=good_dispatch)
    assert good_row.queued_at is not None and good_row.mail_event_id is not None
    detail = client.get(path("detail", bad_circular.pk))
    content = detail.content.decode()
    assert "Fehlgeschlagen" in content
    assert "Materialisierung fehlgeschlagen" in content


def test_mail_worker_isolates_unexpected_planner_failure(local_cms):
    called = []

    def spy():
        called.append("equipment")
        return 0

    with (
        patch("circulars.notifications.materialize_due", side_effect=RuntimeError("synthetic")),
        patch("equipment.reminders.schedule_due", side_effect=spy),
        pytest.raises(CommandError, match="Mailworker-Durchlauf fehlgeschlagen"),
    ):
        call_command("mail_outbox", "--scheduled", stdout=StringIO())
    assert called == ["equipment"]


def test_role_recipient_uses_member_contact_address_not_account_address(local_cms, mailoutbox):
    actor, client = account("circ-role-address", *ALL_CODES)
    role = Role.objects.create(name="Adressrolle")
    login_user = User.objects.create_user("role-login@example.invalid")
    member = make_member(
        actor, "role-contact", email="  Member.Contact@Example.Invalid ", user=login_user,
    )
    RoleAssignment.objects.create(user=login_user, role=role)
    circular, response = create_draft(
        client, subject="Adressregel", mode="roles", roles=(role,),
    )
    assert response.status_code == HTTPStatus.FOUND
    page = preview_page(client, circular)
    assert page.status_code == HTTPStatus.OK
    assert page.context["summary"]["recipient_count"] == 1
    assert send_confirmed(client, circular).status_code == HTTPStatus.FOUND
    dispatch = CircularDispatch.objects.get(circular=circular)
    recipient = CircularRecipient.objects.get(dispatch=dispatch)
    assert recipient.member_id == member.pk
    assert recipient.email_digest == outbox.digest(
        recipients.normalized_address(member.contact_email), "circular.recipient",
    )
    assert outbox.run_batch() == {"sent": 1}
    assert len(mailoutbox) == 1
    message = mailoutbox[0]
    assert message.to == ["member.contact@example.invalid"]
    assert "role-login@example.invalid" not in message.to
    assert "role-login@example.invalid" not in message.body
    assert "role-login@example.invalid" not in message.alternatives[0][0]


def test_role_granted_circular_permissions_authorize_http_flow(local_cms):
    user, client = role_account("circ-role-all", EDIT, PUBLISH, SEND)
    make_member(user, "role-grant-member")
    circular, response = create_draft(client, subject="Rollenrechte", body="Inhalt")
    assert response.status_code == HTTPStatus.FOUND
    assert preview_page(client, circular).status_code == HTTPStatus.OK
    assert send_confirmed(client, circular).status_code == HTTPStatus.FOUND
    dispatch = CircularDispatch.objects.get(circular=circular)
    assert CircularRecipient.objects.filter(dispatch=dispatch).count() == 1
    assert client.get(path("detail", circular.pk)).status_code == HTTPStatus.OK

    _, editor_client = role_account("circ-role-edit-only", EDIT)
    edit_circular, _ = create_draft(editor_client, subject="Nur Bearbeitung", body="Inhalt")
    preview = preview_page(editor_client, edit_circular)
    assert preview.status_code == HTTPStatus.OK
    assert preview.context["send_available"] is False
    denied = editor_client.post(path("send", edit_circular.pk), {
        "expected": edit_circular.revision, "preview_token": "0" * 64, "confirm": "on",
    })
    assert denied.status_code == HTTPStatus.FORBIDDEN
    assert not CircularDispatch.objects.filter(circular=edit_circular).exists()


def test_bound_account_ended_or_archived_member_is_denied_on_http(local_cms):
    user, client = account("circ-bound", *ALL_CODES)
    member = make_member(user, "bound-member", user=user)
    assert client.get(reverse("circulars_admin:index")).status_code == HTTPStatus.OK
    assert client.post(reverse("circulars_admin:create"), {"subject": "Vor Ende"}).status_code == HTTPStatus.FOUND
    circular, _ = create_draft(client, subject="Gebunden", body="Inhalt")
    assert client.get(path("detail", circular.pk)).status_code == HTTPStatus.OK
    assert client.get(path("edit", circular.pk)).status_code == HTTPStatus.OK
    assert preview_page(client, circular).status_code == HTTPStatus.OK
    MembershipStatusPeriod.objects.filter(member=member).update(status="ended")
    assert client.get(reverse("circulars_admin:index")).status_code == HTTPStatus.FORBIDDEN
    assert client.post(reverse("circulars_admin:create"), {"subject": "Nach Ende"}).status_code == HTTPStatus.FORBIDDEN
    assert client.get(path("detail", circular.pk)).status_code == HTTPStatus.FORBIDDEN
    assert client.get(path("edit", circular.pk)).status_code == HTTPStatus.FORBIDDEN
    assert preview_page(client, circular).status_code == HTTPStatus.FORBIDDEN
    assert client.post(path("send", circular.pk), {
        "expected": circular.revision, "preview_token": "0" * 64, "confirm": "on",
    }).status_code == HTTPStatus.FORBIDDEN
    assert not Circular.objects.filter(subject="Nach Ende").exists()
    MembershipStatusPeriod.objects.filter(member=member).update(status="active")
    assert client.get(reverse("circulars_admin:index")).status_code == HTTPStatus.OK
    Member.objects.filter(pk=member.pk).update(archived_at=timezone.now())
    assert client.get(reverse("circulars_admin:index")).status_code == HTTPStatus.FORBIDDEN
    assert client.post(reverse("circulars_admin:create"), {"subject": "Archiviert"}).status_code == HTTPStatus.FORBIDDEN
    assert client.get(path("detail", circular.pk)).status_code == HTTPStatus.FORBIDDEN
    assert preview_page(client, circular).status_code == HTTPStatus.FORBIDDEN
    assert not Circular.objects.filter(subject="Archiviert").exists()
    assert not CircularDispatch.objects.filter(circular=circular).exists()


def test_role_assignment_intervals_and_revoke_gate_role_recipients(local_cms):
    actor, _client = account("circ-role-interval", *ALL_CODES)
    role = Role.objects.create(name="Intervallrolle")
    now = timezone.now()
    users = {}
    members = {}
    for key in ("active", "future-start", "expired", "revoked", "future-end"):
        users[key] = User.objects.create_user(f"interval-{key}@example.invalid")
        members[key] = make_member(
            actor, f"interval-{key}", user=users[key],
            email=f"{key}.member@example.invalid",
        )
    RoleAssignment.objects.create(
        user=users["active"], role=role, valid_from=now - timedelta(days=1),
    )
    RoleAssignment.objects.create(
        user=users["future-start"], role=role, valid_from=now + timedelta(days=1),
    )
    RoleAssignment.objects.create(
        user=users["expired"], role=role,
        valid_from=now - timedelta(days=2), valid_until=now - timedelta(days=1),
    )
    RoleAssignment.objects.create(
        user=users["revoked"], role=role,
        valid_from=now - timedelta(days=1), revoked_at=now - timedelta(hours=1),
    )
    RoleAssignment.objects.create(
        user=users["future-end"], role=role,
        valid_from=now - timedelta(days=1), valid_until=now + timedelta(days=1),
    )
    plan = recipients.compute_plan(Circular.RecipientMode.ROLES, [role])
    assert plan.recipient_count == TWO_RECIPIENTS
    assert {row["member_id"] for row in plan.recipients} == {
        members["active"].pk, members["future-end"].pk,
    }
    assert plan.excluded_total == 0


def test_membership_and_status_interval_boundaries_gate_all_active_recipients(local_cms):
    actor, _client = account("circ-boundaries", *ALL_CODES)
    kind = MembershipType.objects.get(key="ORDINARY")
    today = timezone.localdate()

    def member(key, **options):
        row = Member.objects.create(
            member_number=f"BOUND-{key}-{uuid4().hex[:6]}",
            given_names=f"Demo {key}", family_name="Biene",
            contact_email=f"{key}.member@example.invalid",
            archived_at=timezone.now() if options.get("archived", False) else None,
        )
        Membership.objects.create(
            member=row, membership_type=kind,
            valid_from=options.get("membership_from", today - timedelta(days=10)),
            valid_until=options.get("membership_until"),
            recorded_by=actor,
        )
        MembershipStatusPeriod.objects.create(
            member=row, status="active",
            valid_from=options.get("status_from", today - timedelta(days=10)),
            valid_until=options.get("status_until"),
            recorded_by=actor,
        )
        return row

    active = member(
        "active",
        membership_from=today, membership_until=today + timedelta(days=1),
        status_from=today, status_until=today + timedelta(days=1),
    )
    membership_ended = member(
        "membership-ended",
        membership_from=today - timedelta(days=10), membership_until=today,
    )
    membership_future = member(
        "membership-future", membership_from=today + timedelta(days=1),
    )
    status_ended = member(
        "status-ended",
        status_from=today - timedelta(days=10), status_until=today,
    )
    status_future = member("status-future", status_from=today + timedelta(days=1))
    archived = member("archived", archived=True)
    plan = recipients.compute_plan(Circular.RecipientMode.ALL_ACTIVE, [])
    assert {row["member_id"] for row in plan.recipients} == {active.pk}
    assert plan.excluded["inactive_member"] == FOUR_RECIPIENTS
    assert plan.excluded["archived_member"] == 1
    eligible = {active.pk}
    assert not eligible & {
        membership_ended.pk, membership_future.pk, status_ended.pk, status_future.pk, archived.pk,
    }


def test_large_recipient_snapshot_bulk_chunks_and_bounded_materialization(local_cms):
    actor, client = account("circ-large", *ALL_CODES)
    kind = MembershipType.objects.get(key="ORDINARY")
    day = timezone.localdate() - timedelta(days=1)
    total = 501
    members = Member.objects.bulk_create([
        Member(
            member_number=f"LARGE-{index:04d}", given_names=f"Demo {index:04d}",
            family_name="Biene", contact_email=f"large-{index:04d}@example.invalid",
        )
        for index in range(total)
    ])
    Membership.objects.bulk_create([
        Membership(member=member, membership_type=kind, valid_from=day, recorded_by=actor)
        for member in members
    ])
    MembershipStatusPeriod.objects.bulk_create([
        MembershipStatusPeriod(member=member, status="active", valid_from=day, recorded_by=actor)
        for member in members
    ])
    circular, _ = create_draft(client, subject="Große Empfängermenge", body="Inhalt")
    with patch("notifications.outbox.MAX_QUEUE", 10000):
        page = preview_page(client, circular)
        assert page.status_code == HTTPStatus.OK
        assert page.context["summary"]["recipient_count"] == total
        send = client.post(path("send", circular.pk), {
            "expected": circular.revision, "preview_token": page.context["preview_token"],
            "confirm": "on",
        })
        assert send.status_code == HTTPStatus.FOUND
        dispatch = CircularDispatch.objects.get(circular=circular)
        assert dispatch.recipient_count == total
        assert CircularRecipient.objects.filter(dispatch=dispatch).count() == total
        assert OutboxMessage.objects.filter(kind="circular").count() == MATERIALIZE_BATCH
        batches = []
        while CircularRecipient.objects.filter(
            dispatch=dispatch, queued_at__isnull=True, skipped_reason="", mail_state="",
        ).exists():
            result = circular_notifications.materialize_due()
            assert result["queued"] <= circular_notifications.MAX_ITEMS_PER_RUN
            batches.append(result["queued"])
        assert batches == [MATERIALIZE_BATCH] * 9 + [1]
        assert OutboxMessage.objects.filter(kind="circular").count() == total


def test_editor_initial_link_warnings_and_plain_text_preview(local_cms):
    actor, client = account("circ-warnings", *ALL_CODES)
    make_member(actor, "warnings-member")
    missing = f"news:news-{'a' * 24}"
    rich = rich_document(
        {"type": "paragraph", "content": [
            {"type": "clubLink", "attrs": {
                "target": missing, "label": "Fehlendes Ziel", "button": False,
            }},
            {"type": "text", "text": " Klartext"},
        ]},
        {"type": "paragraph", "content": [
            {"type": "clubLink", "attrs": {
                "target": "action:account", "label": "Zum Konto", "button": True,
            }},
        ]},
    )
    circular, response = create_draft(client, subject="Linkwarnung", rich=rich)
    assert response.status_code == HTTPStatus.FOUND
    edit_page = client.get(path("edit", circular.pk))
    assert edit_page.status_code == HTTPStatus.OK
    assert edit_page.context["link_warnings"] == ["Fehlendes Ziel"]
    html = edit_page.content.decode()
    assert "Fehlendes Ziel" in html
    assert re.search(
        r'<aside class="notice link-warnings" data-link-warnings role="status" aria-live="polite">',
        html,
    )
    check = client.post(path("editor_link_check", circular.pk), {"rich": json.dumps(rich)})
    assert check.status_code == HTTPStatus.OK
    assert check.json() == {"warnings": ["Fehlendes Ziel"]}
    preview = preview_page(client, circular)
    assert preview.status_code == HTTPStatus.OK
    preview_html = preview.content.decode()
    plain = preview.context["body_plain"]
    assert "Zum Konto (https://testserver/konto/)" in plain
    assert "Textfassung (Plain-Text-Alternative)" in preview_html
    assert 'class="plain-text-preview"' in preview_html
    assert "Zum Konto (https://testserver/konto/)" in preview_html


def test_repeated_club_links_are_resolved_once_per_render(local_cms):
    actor, client = account("circ-club-links", *ALL_CODES)
    make_member(actor, "links-member")

    def link_doc(count):
        return rich_document({"type": "paragraph", "content": [
            {"type": "clubLink", "attrs": {
                "target": "page:history", "label": "Zum Ziel", "button": False,
            }}
            for _ in range(count)
        ]})

    one, _ = create_draft(client, subject="Ein ClubLink", rich=link_doc(1))
    many, _ = create_draft(client, subject="Viele ClubLinks", rich=link_doc(32))
    one_document = rendering.validate_content(link_doc(1))
    many_document = rendering.validate_content(link_doc(32))
    with CaptureQueriesContext(connection) as one_render:
        rendering.render_bodies(one_document, origin="https://testserver")
    with CaptureQueriesContext(connection) as many_render:
        rendering.render_bodies(many_document, origin="https://testserver")
    assert len(one_render) >= 1
    assert len(many_render) == len(one_render)
    with CaptureQueriesContext(connection) as small:
        page = preview_page(client, one)
    assert page.status_code == HTTPStatus.OK
    with CaptureQueriesContext(connection) as large:
        page = preview_page(client, many)
    assert page.status_code == HTTPStatus.OK
    assert len(large) == len(small)
    assert len(large) <= PREVIEW_QUERY_BUDGET


def test_preview_token_binds_rendered_club_link_output(local_cms):
    actor, client = account("circ-render-bind", *ALL_CODES)
    make_member(actor, "render-bind-member")
    target_key, target_draft = create_news(
        client, title="Neues Linkziel", audience="public",
    )
    rich = rich_document({"type": "paragraph", "content": [
        {"type": "clubLink", "attrs": {
            "target": f"news:{target_key}", "label": "Zum Linkziel", "button": False,
        }},
    ]})
    circular, _ = create_draft(client, subject="Linkbindung", rich=rich)
    page = preview_page(client, circular)
    assert page.status_code == HTTPStatus.OK
    old_token = page.context["preview_token"]
    old_plain = page.context["body_plain"]
    assert "Linkziel" in old_plain
    assert cms_publish(client, target_key, target_draft).status_code == HTTPStatus.FOUND
    stale = client.post(path("send", circular.pk), {
        "expected": circular.revision, "preview_token": old_token, "confirm": "on",
    })
    assert stale.status_code == HTTPStatus.CONFLICT
    assert "nicht mehr aktuell" in stale.content.decode()
    assert not CircularDispatch.objects.filter(circular=circular).exists()
    fresh = preview_page(client, circular)
    assert fresh.status_code == HTTPStatus.OK
    assert fresh.context["preview_token"] != old_token
    assert fresh.context["body_plain"] != old_plain
    expected_html = str(fresh.context["preview_html"])
    expected_plain = fresh.context["body_plain"]
    assert "https://testserver/nachrichten/" in expected_html
    sent = client.post(path("send", circular.pk), {
        "expected": circular.revision, "preview_token": fresh.context["preview_token"],
        "confirm": "on",
    })
    assert sent.status_code == HTTPStatus.FOUND
    dispatch = CircularDispatch.objects.get(circular=circular)
    assert dispatch.body_html == expected_html
    assert dispatch.body_plain == expected_plain


def test_tampered_html_snapshot_fails_closed_in_detail_and_worker(local_cms):
    actor, client = account("circ-tamper-html", *ALL_CODES)
    make_member(actor, "tamper-html-member")
    circular, _ = create_draft(client, subject="HTML-Manipulation", body="Inhalt")
    with patch("notifications.outbox.MAX_QUEUE", 0):
        assert send_confirmed(client, circular).status_code == HTTPStatus.FOUND
    dispatch = CircularDispatch.objects.get(circular=circular)
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE circulars_circulardispatch SET body_html = %s WHERE id = %s",
            ["<p>Manipuliert</p>", dispatch.pk],
        )
    dispatch.refresh_from_db()
    assert len(dispatch.body_html) < rendering.MAX_HTML_LENGTH
    with pytest.raises(ValidationError):
        circular_notifications.validate_dispatch_snapshot(dispatch)
    with pytest.raises(ValidationError):
        circular_notifications.mail_content(circular_notifications.context_for(dispatch))
    detail = client.get(path("detail", circular.pk))
    assert detail.status_code == HTTPStatus.OK
    content = detail.content.decode()
    assert detail.context["preview_html"] == ""
    assert "Manipuliert" not in content
    assert "nicht sicher dargestellt" in content
    result = circular_notifications.materialize_due()
    assert result == {"queued": 0, "skipped": 0, "failed": 1}
    recipient = CircularRecipient.objects.get(dispatch=dispatch)
    assert recipient.mail_state == "dead" and recipient.mail_error == "invalid_snapshot"


def test_tampered_plain_snapshot_digest_fails_closed(local_cms):
    actor, client = account("circ-tamper-plain", *ALL_CODES)
    make_member(actor, "tamper-plain-member")
    circular, _ = create_draft(client, subject="Text-Manipulation", body="Inhalt")
    with patch("notifications.outbox.MAX_QUEUE", 0):
        assert send_confirmed(client, circular).status_code == HTTPStatus.FOUND
    dispatch = CircularDispatch.objects.get(circular=circular)
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE circulars_circulardispatch SET body_plain = %s WHERE id = %s",
            ["Manipulierter Text", dispatch.pk],
        )
    dispatch.refresh_from_db()
    assert len(dispatch.body_plain) < rendering.MAX_TEXT_LENGTH
    with pytest.raises(ValidationError):
        circular_notifications.validate_dispatch_snapshot(dispatch)
    with pytest.raises(ValidationError):
        circular_notifications.mail_content(circular_notifications.context_for(dispatch))
    detail = client.get(path("detail", circular.pk))
    assert detail.status_code == HTTPStatus.OK
    assert detail.context["preview_html"] == ""
    assert "nicht sicher dargestellt" in detail.content.decode()


def test_role_revocation_archive_and_interval_block_role_materialization(local_cms):
    actor, client = account("circ-role-stop", *ALL_CODES)

    def revoke(_role, assignment):
        RoleAssignment.objects.filter(pk=assignment.pk).update(revoked_at=timezone.now())

    def archive(role, _assignment):
        Role.objects.filter(pk=role.pk).update(is_active=False, archived_at=timezone.now())

    def expire(_role, assignment):
        now = timezone.now()
        RoleAssignment.objects.filter(pk=assignment.pk).update(
            valid_from=now - timedelta(hours=2), valid_until=now - timedelta(hours=1),
        )

    for label, mutate in (
        ("Widerruf", revoke), ("Archiv", archive), ("Intervall", expire),
    ):
        role = Role.objects.create(name=f"Rolle {label} {uuid4().hex[:6]}")
        user = User.objects.create_user(f"role-stop-{label}-{uuid4().hex[:6]}@example.invalid")
        member = make_member(
            actor, f"role-stop-{label}-{uuid4().hex[:6]}", user=user,
            email=f"role-stop-{label}-{uuid4().hex[:6]}@example.invalid",
        )
        assignment = RoleAssignment.objects.create(user=user, role=role)
        circular, _ = create_draft(
            client, subject=f"Rolle {label}", mode="roles", roles=(role,),
        )
        with patch("notifications.outbox.MAX_QUEUE", 0):
            assert send_confirmed(client, circular).status_code == HTTPStatus.FOUND
        dispatch = CircularDispatch.objects.get(circular=circular)
        mutate(role, assignment)
        result = circular_notifications.materialize_due()
        assert result["queued"] == 0 and result["skipped"] == 1
        row = CircularRecipient.objects.get(dispatch=dispatch)
        assert row.member_id == member.pk
        assert row.mail_state == "cancelled"
        assert row.mail_error == "role_unavailable"
        assert dispatch.recipient_count == 1
        assert not OutboxMessage.objects.filter(kind="circular").exists()


def test_role_smtp_recheck_keeps_other_selected_role_and_blocks_revoked(local_cms, mailoutbox):
    actor, client = account("circ-role-smtp", *ALL_CODES)
    role_a = Role.objects.create(name="Rolle A")
    role_b = Role.objects.create(name="Rolle B")
    login = User.objects.create_user("role-smtp-login@example.invalid")
    make_member(actor, "role-smtp", user=login, email="role-smtp@example.invalid")
    assignment_a = RoleAssignment.objects.create(user=login, role=role_a)
    RoleAssignment.objects.create(user=login, role=role_b)
    circular, _ = create_draft(
        client, subject="Rollen-SMTP", mode="roles", roles=(role_a, role_b),
    )
    assert send_confirmed(client, circular).status_code == HTTPStatus.FOUND
    RoleAssignment.objects.filter(pk=assignment_a.pk).update(revoked_at=timezone.now())
    assert outbox.run_batch() == {"sent": 1}
    assert len(mailoutbox) == 1
    single_role = Role.objects.create(name="Rolle Solo")
    single_user = User.objects.create_user("role-smtp-solo@example.invalid")
    make_member(actor, "role-smtp-solo", user=single_user, email="role-solo@example.invalid")
    assignment = RoleAssignment.objects.create(user=single_user, role=single_role)
    second, _ = create_draft(
        client, subject="Rollen-SMTP Widerruf", mode="roles", roles=(single_role,),
    )
    assert send_confirmed(client, second).status_code == HTTPStatus.FOUND
    RoleAssignment.objects.filter(pk=assignment.pk).update(revoked_at=timezone.now())
    assert outbox.run_batch() == {"cancelled": 1}
    assert len(mailoutbox) == 1
    job = OutboxMessage.objects.filter(kind="circular").order_by("-created_at").first()
    assert job.state == "cancelled" and job.error_code == "circular_unavailable"


def test_recipient_snapshot_is_sealed_against_late_rows_and_worker_checks_set(local_cms):
    actor, client = account("circ-seal", *ALL_CODES)
    make_member(actor, "seal-one")
    circular, _ = create_draft(client, subject="Versiegelt", body="Inhalt")
    with patch("notifications.outbox.MAX_QUEUE", 0):
        assert send_confirmed(client, circular).status_code == HTTPStatus.FOUND
    dispatch = CircularDispatch.objects.get(circular=circular)
    assert dispatch.sealed_at is not None and dispatch.recipient_digest
    other = make_member(actor, "seal-other")
    late = CircularRecipient(
        dispatch=dispatch, member=other, email_digest="e" * 64, position=1,
    )
    with pytest.raises(ValueError):
        late.save()
    with pytest.raises(ValueError):
        CircularRecipient.objects.create(
            dispatch=dispatch, member=other, email_digest="f" * 64, position=2,
        )
    with pytest.raises(ValueError):
        CircularRecipient.objects.bulk_create([CircularRecipient(
            dispatch=dispatch, member=other, email_digest="g" * 64, position=3,
        )])
    with pytest.raises(ValueError):
        CircularRecipient.objects.bulk_create(
            [CircularRecipient(dispatch=dispatch, member=other, email_digest="h" * 64, position=4)],
            ignore_conflicts=True,
        )
    assert CircularRecipient.objects.filter(dispatch=dispatch).count() == 1
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO circulars_circularrecipient "
            "(dispatch_id, event_id, member_id, email_digest, position, queued_at, "
            "mail_event_id, mail_state, mail_error, skipped_reason, created_at, updated_at) "
            "VALUES (%s, %s, %s, %s, %s, NULL, NULL, '', '', '', now(), now())",
            [dispatch.pk, uuid4(), other.pk, "i" * 64, 1],
        )
    result = circular_notifications.materialize_due()
    assert result == {"queued": 0, "skipped": 0, "failed": TWO_RECIPIENTS}
    assert CircularRecipient.objects.filter(
        dispatch=dispatch, mail_state="dead", mail_error="invalid_snapshot",
    ).count() == TWO_RECIPIENTS
    assert not OutboxMessage.objects.filter(kind="circular").exists()


def _clear_circular_delivery_state():
    with connection.cursor() as cursor:
        cursor.execute("DELETE FROM notifications_outboxmessage WHERE kind = 'circular'")
        cursor.execute("DELETE FROM circulars_circularrecipient")
        cursor.execute("DELETE FROM circulars_circulardispatch")


def test_restore_recreates_generation_and_invalidates_tokens_across_cycles(local_cms, mailoutbox):
    actor, client = account("circ-restore-token", *ALL_CODES)
    make_member(actor, "restore-token-member")
    circular, _ = create_draft(client, subject="Restore-Token", body="Inhalt")
    with patch("accounts.role_admin.local_enabled", return_value=True):
        outbox.quarantine_restored()
    previous_token = str(RestoreQuarantine.objects.get(pk=1).generation_token)
    assert RestoreQuarantine.objects.get(pk=1).generation == 1
    for _cycle in range(2):
        gate = RestoreQuarantine.objects.get(pk=1)
        if gate.active:
            with patch("accounts.role_admin.local_enabled", return_value=True):
                outbox.clear_restore_quarantine(reviewed_at=gate.set_at.isoformat())
        page = preview_page(client, circular)
        assert page.status_code == HTTPStatus.OK
        old_token = page.context["preview_token"]
        sent = client.post(path("send", circular.pk), {
            "expected": circular.revision, "preview_token": old_token, "confirm": "on",
        })
        assert sent.status_code == HTTPStatus.FOUND
        assert outbox.run_batch() == {"sent": 1}
        _clear_circular_delivery_state()
        RestoreQuarantine.objects.all().delete()
        with patch("accounts.role_admin.local_enabled", return_value=True):
            outbox.quarantine_restored()
        new_gate = RestoreQuarantine.objects.get(pk=1)
        assert new_gate.generation == 1
        assert str(new_gate.generation_token) != previous_token
        previous_token = str(new_gate.generation_token)
        with patch("accounts.role_admin.local_enabled", return_value=True):
            outbox.clear_restore_quarantine(reviewed_at=new_gate.set_at.isoformat())
        stale = client.post(path("send", circular.pk), {
            "expected": circular.revision, "preview_token": old_token, "confirm": "on",
        })
        assert stale.status_code == HTTPStatus.CONFLICT
        assert "nicht mehr aktuell" in stale.content.decode()
        assert not CircularDispatch.objects.filter(circular=circular).exists()
        fresh = preview_page(client, circular)
        assert fresh.status_code == HTTPStatus.OK
        assert fresh.context["preview_token"] != old_token
        accepted = client.post(path("send", circular.pk), {
            "expected": circular.revision, "preview_token": fresh.context["preview_token"],
            "confirm": "on",
        })
        assert accepted.status_code == HTTPStatus.FOUND
        assert CircularDispatch.objects.filter(circular=circular).exists()
        _clear_circular_delivery_state()


def test_large_rich_draft_can_be_edited_without_fallback_limit_error(local_cms):
    actor, client = account("circ-large-rich", *ALL_CODES)
    make_member(actor, "large-rich-member")
    circular, response = create_draft(
        client, subject="Großer formatiert", rich=large_plain_rich_document(),
    )
    assert response.status_code == HTTPStatus.FOUND
    assert len(circular.body) > rendering.MAX_BODY_LENGTH
    revision = circular.revision
    edited = client.post(path("edit", circular.pk), {
        "expected": revision, "subject": "Betreff geändert", "body": circular.body,
        "recipient_mode": "all_active", "rich": json.dumps(circular.rich),
    })
    assert edited.status_code == HTTPStatus.FOUND
    circular.refresh_from_db()
    assert circular.subject == "Betreff geändert" and circular.revision == revision + 1
    plain, _ = create_draft(client, subject="Textgrenze", body="Inhalt")
    rejected = client.post(path("edit", plain.pk), {
        "expected": plain.revision, "subject": "Textgrenze",
        "body": "x" * (rendering.MAX_BODY_LENGTH + 1), "recipient_mode": "all_active",
    })
    assert rejected.status_code == HTTPStatus.OK
    assert rejected.context["form"].errors["body"]
    plain.refresh_from_db()
    assert plain.revision == 1


def test_full_queue_still_detects_late_invalid_dispatch_behind_window(local_cms):
    actor, client = account("circ-late-bad", *ALL_CODES)
    kind = MembershipType.objects.get(key="ORDINARY")
    day = timezone.localdate() - timedelta(days=1)
    members = Member.objects.bulk_create([
        Member(
            member_number=f"WINDOW-{index:04d}", given_names=f"Demo {index:04d}",
            family_name="Biene", contact_email=f"window-{index:04d}@example.invalid",
        )
        for index in range(MATERIALIZE_BATCH)
    ])
    Membership.objects.bulk_create([
        Membership(member=member, membership_type=kind, valid_from=day, recorded_by=actor)
        for member in members
    ])
    MembershipStatusPeriod.objects.bulk_create([
        MembershipStatusPeriod(member=member, status="active", valid_from=day, recorded_by=actor)
        for member in members
    ])
    good, _ = create_draft(client, subject="Fenster gut", body="Inhalt")
    bad, _ = create_draft(client, subject="Fenster später kaputt", body="Inhalt")
    with patch("notifications.outbox.MAX_QUEUE", 0):
        assert send_confirmed(client, good).status_code == HTTPStatus.FOUND
        assert send_confirmed(client, bad).status_code == HTTPStatus.FOUND
    bad_dispatch = CircularDispatch.objects.get(circular=bad)
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE circulars_circulardispatch SET body_html = %s WHERE id = %s",
            ["<p>kaputt</p>", bad_dispatch.pk],
        )
    with patch("notifications.outbox.MAX_QUEUE", 0):
        result = circular_notifications.materialize_due()
    assert result == {"queued": 0, "skipped": 0, "failed": MATERIALIZE_BATCH}
    assert CircularRecipient.objects.filter(
        dispatch=bad_dispatch, mail_state="dead", mail_error="invalid_snapshot",
    ).count() == MATERIALIZE_BATCH
    good_dispatch = CircularDispatch.objects.get(circular=good)
    assert CircularRecipient.objects.filter(
        dispatch=good_dispatch, queued_at__isnull=True, mail_state="", skipped_reason="",
    ).count() == MATERIALIZE_BATCH
    assert not OutboxMessage.objects.filter(kind="circular").exists()


def test_materialize_item_failure_marks_only_affected_recipient(local_cms):
    actor, client = account("circ-item-only", *ALL_CODES)
    make_member(actor, "item-one")
    make_member(actor, "item-two")
    circular, _ = create_draft(client, subject="Einzelzeile", body="Inhalt")
    with patch("notifications.outbox.MAX_QUEUE", 0):
        assert send_confirmed(client, circular).status_code == HTTPStatus.FOUND
    dispatch = CircularDispatch.objects.get(circular=circular)
    rows = list(CircularRecipient.objects.filter(dispatch=dispatch).order_by("position"))
    failed_id = rows[0].pk
    real_materialize = circular_notifications._materialize_item

    def flaky(item, *args, **kwargs):
        if item.pk == failed_id:
            raise RuntimeError("synthetic single item failure")
        return real_materialize(item, *args, **kwargs)

    with patch("circulars.notifications._materialize_item", side_effect=flaky):
        result = circular_notifications.materialize_due()
    assert result == {"queued": 1, "skipped": 0, "failed": 1}
    failed = CircularRecipient.objects.get(pk=failed_id)
    assert failed.mail_state == "dead" and failed.mail_error == "materialization_error"
    valid = CircularRecipient.objects.exclude(pk=failed_id).get(dispatch=dispatch)
    assert valid.queued_at is not None and valid.mail_event_id is not None
    assert OutboxMessage.objects.filter(kind="circular").count() == 1


def test_distinct_page_club_links_resolve_in_one_batch(local_cms):
    _, client = account("circ-batch-pages", *ALL_CODES)
    keys = ("about", "history", "goals", "join", "downloads")
    publish_pages(client, keys)
    small = rendering.validate_content(club_link_targets(keys[:2]))
    many = rendering.validate_content(club_link_targets(keys))
    with CaptureQueriesContext(connection) as small_queries:
        rendering.render_bodies(small, origin="https://testserver")
    with CaptureQueriesContext(connection) as many_queries:
        html, _plain = rendering.render_bodies(many, origin="https://testserver")
    assert len(small_queries) == len(many_queries) == 1
    for key in keys:
        assert reverse("website:page", kwargs={"key": key}) in str(html)


def test_distinct_event_club_links_resolve_in_one_batch(local_cms):
    _, client = account("circ-batch-events", *ALL_CODES)
    events = [make_public_event(f"Termin {index}", offset=index) for index in range(LINK_TARGET_COUNT)]
    targets = [f"event:{event.pk}" for event in events]
    small = rendering.validate_content(rich_document({"type": "paragraph", "content": [
        {"type": "clubLink", "attrs": {"target": target, "label": "Termin", "button": False}}
        for target in targets[:2]
    ]}))
    many = rendering.validate_content(rich_document({"type": "paragraph", "content": [
        {"type": "clubLink", "attrs": {"target": target, "label": "Termin", "button": False}}
        for target in targets
    ]}))
    with CaptureQueriesContext(connection) as small_queries:
        rendering.render_bodies(small, origin="https://testserver")
    with CaptureQueriesContext(connection) as many_queries:
        rendering.render_bodies(many, origin="https://testserver")
    assert len(small_queries) == len(many_queries) == 1


def test_circular_list_projection_excludes_large_dispatch_bodies(local_cms):
    actor, client = account("circ-list-projection", *ALL_CODES)
    make_member(actor, "list-projection-member")
    circular, _ = create_draft(client, subject="Große Liste", body="A" * 15000)
    assert send_confirmed(client, circular).status_code == HTTPStatus.FOUND
    with CaptureQueriesContext(connection) as queries:
        listing = client.get(reverse("circulars_admin:index"))
    assert listing.status_code == HTTPStatus.OK
    sql = "\n".join(query["sql"] for query in queries.captured_queries)
    assert "body_html" not in sql and "body_plain" not in sql and '"rich"' not in sql
    circular_queries = [query for query in queries.captured_queries if "circulars_" in query["sql"]]
    assert len(circular_queries) <= LIST_CIRCULAR_QUERY_BUDGET


def test_worker_loads_large_dispatch_once_not_per_recipient(local_cms):
    actor, client = account("circ-worker-large", *ALL_CODES)
    for index in range(8):
        make_member(actor, f"worker-large-{index}")
    circular, _ = create_draft(client, subject="Großer Worker", body="A" * 15000)
    with patch("notifications.outbox.MAX_QUEUE", 0):
        assert send_confirmed(client, circular).status_code == HTTPStatus.FOUND
    with CaptureQueriesContext(connection) as queries:
        result = circular_notifications.materialize_due()
    assert result == {"queued": 8, "skipped": 0}
    dispatch_queries = [
        query["sql"] for query in queries.captured_queries
        if "circulars_circulardispatch" in query["sql"] and "body_html" in query["sql"]
    ]
    assert len(dispatch_queries) == 1
    recipient_queries = [
        query["sql"] for query in queries.captured_queries
        if 'FROM "circulars_circularrecipient"' in query["sql"] and "body_html" in query["sql"]
    ]
    assert not recipient_queries


def test_csrf_with_mfa_and_send_revocation_after_preview(local_cms):
    actor, client = account("circ-csrf-mfa", *ALL_CODES)
    make_member(actor, "csrf-mfa-member")
    circular, _ = create_draft(client, subject="CSRF MFA", body="Inhalt")
    strict = Client(enforce_csrf_checks=True)
    strict.force_login(actor)
    session = strict.session
    session[mfa.MARKER] = dict(client.session[mfa.MARKER])
    session.save()
    preview = strict.get(path("preview", circular.pk))
    assert preview.status_code == HTTPStatus.OK
    data = {
        "expected": circular.revision,
        "preview_token": preview.context["preview_token"],
        "confirm": "on",
    }
    missing = strict.post(path("send", circular.pk), data)
    assert missing.status_code == HTTPStatus.FORBIDDEN
    assert not CircularDispatch.objects.filter(circular=circular).exists()
    csrf_token = re.search(
        r'name="csrfmiddlewaretoken" value="([^"]+)"', preview.content.decode(),
    ).group(1)
    accepted = strict.post(path("send", circular.pk), {
        **data, "csrfmiddlewaretoken": csrf_token,
    })
    assert accepted.status_code == HTTPStatus.FOUND
    assert CircularDispatch.objects.filter(circular=circular).exists()
    second, _ = create_draft(client, subject="Widerruf nach Vorschau", body="Inhalt")
    second_page = preview_page(client, second)
    DirectPermissionGrant.objects.filter(user=actor, permission=SEND).update(
        revoked_at=timezone.now(),
    )
    revoked = client.post(path("send", second.pk), {
        "expected": second.revision,
        "preview_token": second_page.context["preview_token"],
        "confirm": "on",
    })
    assert revoked.status_code == HTTPStatus.FORBIDDEN
    assert not CircularDispatch.objects.filter(circular=second).exists()


def test_tampered_recipient_mode_and_roles_fail_closed(local_cms, mailoutbox):
    actor, client = account("circ-scope-tamper", *ALL_CODES)
    role = Role.objects.create(name="Geschützte Rolle")
    login = User.objects.create_user("scope-tamper-login@example.invalid")
    make_member(actor, "scope-tamper", user=login, email="scope-tamper@example.invalid")
    RoleAssignment.objects.create(user=login, role=role)
    circular, _ = create_draft(
        client, subject="Rollenbindung", mode="roles", roles=(role,),
    )
    assert send_confirmed(client, circular).status_code == HTTPStatus.FOUND
    dispatch = CircularDispatch.objects.get(circular=circular)
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE circulars_circulardispatch "
            "SET recipient_mode = 'all_active', roles_snapshot = '[]'::jsonb WHERE id = %s",
            [dispatch.pk],
        )
    dispatch.refresh_from_db()
    with pytest.raises(ValidationError):
        circular_notifications.validate_dispatch_snapshot(dispatch)
    job = OutboxMessage.objects.get(kind="circular")
    payload = outbox.decode(job)
    assert circular_notifications.delivery_allowed(payload) is False
    with pytest.raises(ValidationError):
        circular_notifications.mail_content(circular_notifications.context_for(dispatch))
    detail = client.get(path("detail", circular.pk))
    assert detail.status_code == HTTPStatus.OK
    assert detail.context["preview_html"] == ""
    assert "nicht sicher dargestellt" in detail.content.decode()
    assert outbox.run_batch() == {"cancelled": 1}
    assert not mailoutbox


def test_bounded_fair_dispatch_validation_with_limit_one(local_cms):
    actor, client = account("circ-fair-validation", *ALL_CODES)
    make_member(actor, "fair-validation-member")
    circulars = []
    for index in range(6):
        circular, _ = create_draft(
            client, subject=f"Fair {index}", body="Inhalt",
        )
        with patch("notifications.outbox.MAX_QUEUE", 0):
            assert send_confirmed(client, circular).status_code == HTTPStatus.FOUND
        circulars.append(circular)
    bad_circular = circulars[-1]
    bad_dispatch = CircularDispatch.objects.get(circular=bad_circular)
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE circulars_circulardispatch SET body_html = %s WHERE id = %s",
            ["<p>fair kaputt</p>", bad_dispatch.pk],
        )
    for _run in range(6):
        with (
            patch("notifications.outbox.MAX_QUEUE", 0),
            CaptureQueriesContext(connection) as queries,
        ):
            circular_notifications.materialize_due(limit=1)
        loaded = [
            query["sql"] for query in queries.captured_queries
            if "circulars_circulardispatch" in query["sql"] and "body_html" in query["sql"]
        ]
        assert len(loaded) <= 1
        if CircularRecipient.objects.filter(
            dispatch=bad_dispatch, mail_state="dead", mail_error="invalid_snapshot",
        ).exists():
            break
    assert CircularRecipient.objects.filter(
        dispatch=bad_dispatch, mail_state="dead", mail_error="invalid_snapshot",
    ).count() == 1
    for circular in circulars[:-1]:
        dispatch = CircularDispatch.objects.get(circular=circular)
        assert CircularRecipient.objects.filter(
            dispatch=dispatch, mail_state="", queued_at__isnull=True,
        ).count() == 1
    assert not OutboxMessage.objects.filter(kind="circular").exists()


def test_outbox_delivery_reads_recipient_set_and_dispatch_content_once(local_cms, mailoutbox):
    actor, client = account("circ-delivery-once", *ALL_CODES)
    make_member(actor, "delivery-once-member")
    circular, _ = create_draft(client, subject="Einmal laden", body="Inhalt")
    assert send_confirmed(client, circular).status_code == HTTPStatus.FOUND
    with CaptureQueriesContext(connection) as queries:
        assert outbox.run_batch() == {"sent": 1}
    assert len(mailoutbox) == 1
    sql = [query["sql"] for query in queries.captured_queries]
    full_set = [
        query for query in sql
        if 'FROM "circulars_circularrecipient"' in query
        and "ORDER BY 3 ASC" in query
    ]
    dispatch_content = [
        query for query in sql
        if "circulars_circulardispatch" in query and "body_html" in query
    ]
    assert len(full_set) == 1
    assert len(dispatch_content) == 1


def _event_link_document(events):
    return rich_document({"type": "paragraph", "content": [
        {"type": "clubLink", "attrs": {
            "target": f"event:{event.pk}", "label": f"Ziel {index}", "button": False,
        }}
        for index, event in enumerate(events)
    ]})


def test_editor_link_warnings_batch_distinct_event_targets(local_cms):
    _, client = account("circ-warning-batch", *ALL_CODES)
    events = [make_public_event(f"Warnziel {index}", offset=index) for index in range(32)]
    small_doc = _event_link_document(events[:1])
    large_doc = _event_link_document(events)
    small, _ = create_draft(client, subject="Warnung klein", rich=small_doc)
    large, _ = create_draft(client, subject="Warnung groß", rich=large_doc)
    with CaptureQueriesContext(connection) as small_check:
        small_response = client.post(
            path("editor_link_check", small.pk), {"rich": json.dumps(small_doc)},
        )
    with CaptureQueriesContext(connection) as large_check:
        large_response = client.post(
            path("editor_link_check", large.pk), {"rich": json.dumps(large_doc)},
        )
    assert small_response.status_code == HTTPStatus.OK
    assert large_response.status_code == HTTPStatus.OK
    assert large_response.json() == {"warnings": []}
    assert len(large_check) == len(small_check)
    with CaptureQueriesContext(connection) as small_edit:
        small_page = client.get(path("edit", small.pk))
    with CaptureQueriesContext(connection) as large_edit:
        large_page = client.get(path("edit", large.pk))
    assert small_page.status_code == HTTPStatus.OK
    assert large_page.status_code == HTTPStatus.OK
    assert small_page.context["link_warnings"] == []
    assert large_page.context["link_warnings"] == []
    assert len(large_edit) == len(small_edit)


def test_released_capacity_materializes_with_limit_one_after_full_queue(local_cms):
    actor, client = account("circ-release-capacity", *ALL_CODES)
    make_member(actor, "release-capacity-member")
    first, _ = create_draft(client, subject="Kapazität eins", body="Inhalt")
    second, _ = create_draft(client, subject="Kapazität zwei", body="Inhalt")
    with patch("notifications.outbox.MAX_QUEUE", 0):
        assert send_confirmed(client, first).status_code == HTTPStatus.FOUND
        assert send_confirmed(client, second).status_code == HTTPStatus.FOUND
        full = circular_notifications.materialize_due(limit=1)
    assert full == {"queued": 0, "skipped": 0}
    with patch("notifications.outbox.MAX_QUEUE", 10):
        released = circular_notifications.materialize_due(limit=1)
    assert released == {"queued": 1, "skipped": 0}
    assert OutboxMessage.objects.filter(kind="circular").count() == 1


def test_corrupt_roles_snapshot_keeps_detail_and_delivery_fail_closed(local_cms, mailoutbox):
    actor, client = account("circ-corrupt-roles", *ALL_CODES)
    make_member(actor, "corrupt-roles-member")
    circular, _ = create_draft(client, subject="Rollen-Korrupt", body="Inhalt")
    assert send_confirmed(client, circular).status_code == HTTPStatus.FOUND
    dispatch = CircularDispatch.objects.get(circular=circular)
    job = OutboxMessage.objects.get(kind="circular")
    for corrupt in ('"kaputt"', "null", '["kaputt"]'):
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE circulars_circulardispatch SET roles_snapshot = %s::jsonb WHERE id = %s",
                [corrupt, dispatch.pk],
            )
        detail = client.get(path("detail", circular.pk))
        assert detail.status_code == HTTPStatus.OK
        assert detail.context["preview_html"] == ""
        assert detail.context["role_rows"] == []
        assert detail.context["status"]["key"] == "issues"
        content = detail.content.decode()
        assert "nicht sicher dargestellt" in content
        assert "kaputt" not in content
        listing = client.get(reverse("circulars_admin:index"))
        assert listing.status_code == HTTPStatus.OK
        assert "kaputt" not in listing.content.decode()
    assert circular_notifications.materialize_due(limit=1) == {"queued": 0, "skipped": 0}
    issues = client.get(reverse("circulars_admin:index"), {"status": "issues"})
    assert issues.status_code == HTTPStatus.OK
    assert circular.pk in [item.pk for item in issues.context["page"]]
    dispatch.refresh_from_db()
    assert dispatch.validation_error == "invalid_snapshot"
    payload = outbox.decode(job)
    assert circular_notifications.delivery_allowed(payload) is False
    with pytest.raises(ValidationError):
        circular_notifications.mail_content(circular_notifications.context_for(dispatch))
    assert outbox.run_batch() == {"cancelled": 1}
    assert not mailoutbox


def test_manipulated_role_name_fails_closed_in_list_detail_and_filter(local_cms, mailoutbox):
    actor, client = account("circ-role-name-tamper", *ALL_CODES)
    role = Role.objects.create(name="Originalrolle")
    login = User.objects.create_user("role-name-tamper@example.invalid")
    make_member(actor, "role-name-tamper", user=login, email="role-name-tamper@example.invalid")
    RoleAssignment.objects.create(user=login, role=role)
    circular, _ = create_draft(
        client, subject="Rollenname", mode="roles", roles=(role,),
    )
    assert send_confirmed(client, circular).status_code == HTTPStatus.FOUND
    dispatch = CircularDispatch.objects.get(circular=circular)
    tampered = [dict(row) for row in dispatch.roles_snapshot]
    tampered[0]["name"] = "Manipulierte Rolle"
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE circulars_circulardispatch SET roles_snapshot = %s::jsonb WHERE id = %s",
            [json.dumps(tampered), dispatch.pk],
        )
    detail = client.get(path("detail", circular.pk))
    assert detail.status_code == HTTPStatus.OK
    assert detail.context["preview_html"] == ""
    assert detail.context["role_rows"] == []
    assert detail.context["status"]["key"] == "issues"
    detail_html = detail.content.decode()
    assert "Manipulierte Rolle" not in detail_html
    assert "nicht sicher dargestellt" in detail_html
    before_list = client.get(reverse("circulars_admin:index"))
    assert before_list.status_code == HTTPStatus.OK
    before_entry = next(
        item for item in before_list.context["entries"] if item["circular"].pk == circular.pk
    )
    assert before_entry["role_names"] == ""
    assert before_entry["status"]["key"] in {"sending", "sent"}
    assert "Manipulierte Rolle" not in before_list.content.decode()
    assert circular_notifications.materialize_due(limit=1) == {"queued": 0, "skipped": 0}
    dispatch.refresh_from_db()
    assert dispatch.validation_error == "invalid_snapshot"
    listing = client.get(reverse("circulars_admin:index"))
    assert listing.status_code == HTTPStatus.OK
    entry = next(item for item in listing.context["entries"] if item["circular"].pk == circular.pk)
    assert entry["status"]["key"] == "issues"
    assert entry["role_names"] == ""
    listing_html = listing.content.decode()
    assert "Manipulierte Rolle" not in listing_html
    issues = client.get(reverse("circulars_admin:index"), {"status": "issues"})
    assert issues.status_code == HTTPStatus.OK
    assert circular.pk in [item.pk for item in issues.context["page"]]
    dispatch.refresh_from_db()
    job = OutboxMessage.objects.get(kind="circular")
    payload = outbox.decode(job)
    assert circular_notifications.delivery_allowed(payload) is False
    with pytest.raises(ValidationError):
        circular_notifications.mail_content(circular_notifications.context_for(dispatch))
    assert outbox.run_batch() == {"cancelled": 1}
    assert not mailoutbox


def test_worker_fairly_persists_dispatch_validation_for_issue_filter(local_cms):
    actor, client = account("circ-fair-persist", *ALL_CODES)
    make_member(actor, "fair-persist-member")
    circulars = []
    for index in range(4):
        circular, _ = create_draft(client, subject=f"Prüfstand {index}", body="Inhalt")
        assert send_confirmed(client, circular).status_code == HTTPStatus.FOUND
        circulars.append(circular)
    bad_circular = circulars[-1]
    bad_dispatch = CircularDispatch.objects.get(circular=bad_circular)
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE circulars_circulardispatch SET body_html = %s WHERE id = %s",
            ["<p>fair manipuliert</p>", bad_dispatch.pk],
        )
    before = client.get(reverse("circulars_admin:index"), {"status": "issues"})
    assert before.status_code == HTTPStatus.OK
    assert bad_circular.pk not in [item.pk for item in before.context["page"]]
    real_validate = circular_notifications.validate_dispatch_snapshot
    for _run in range(4):
        with patch(
            "circulars.notifications.validate_dispatch_snapshot", wraps=real_validate,
        ) as validate:
            assert circular_notifications.materialize_due(limit=1) == {"queued": 0, "skipped": 0}
        assert validate.call_count <= 1
    bad_dispatch.refresh_from_db()
    assert bad_dispatch.validation_error == "invalid_snapshot"
    after = client.get(reverse("circulars_admin:index"), {"status": "issues"})
    assert after.status_code == HTTPStatus.OK
    assert bad_circular.pk in [item.pk for item in after.context["page"]]
    listing = client.get(reverse("circulars_admin:index"))
    entry = next(item for item in listing.context["entries"] if item["circular"].pk == bad_circular.pk)
    assert entry["status"]["key"] == "issues"


def _confirmed_snapshot_fixture(actor, subject):
    circular = Circular.objects.create(subject=subject, body="Inhalt", created_by=actor)
    context = services.preview_context(circular)
    services._create_dispatch(circular, actor, context)
    return circular


def test_issue_filter_query_and_validation_count_constant_with_growing_history(local_cms):
    actor, client = account("circ-issue-growth", *ALL_CODES)
    make_member(actor, "issue-growth-member")
    _confirmed_snapshot_fixture(actor, "Bestand 01")
    real_snapshot = circular_notifications.validate_dispatch_snapshot
    real_scope = circular_notifications.validate_dispatch_scope

    def measure(params):
        with (
            patch(
                "circulars.notifications.validate_dispatch_snapshot", wraps=real_snapshot,
            ) as snapshot,
            patch(
                "circulars.notifications.validate_dispatch_scope", wraps=real_scope,
            ) as scope,
            CaptureQueriesContext(connection) as queries,
        ):
            response = client.get(reverse("circulars_admin:index"), params)
        assert response.status_code == HTTPStatus.OK
        return len(queries), snapshot.call_count + scope.call_count

    normal_one, checks_one = measure({})
    issues_one, issue_checks_one = measure({"status": "issues"})
    for index in range(2, 33):
        _confirmed_snapshot_fixture(actor, f"Bestand {index:02d}")
    normal_many, checks_many = measure({})
    issues_many, issue_checks_many = measure({"status": "issues"})
    assert checks_one == checks_many == 0
    assert issue_checks_one == issue_checks_many == 0
    assert normal_one == normal_many
    assert issues_one == issues_many


def test_list_shows_role_names_for_drafts_not_confirmed_dispatches(local_cms):
    actor, client = account("circ-list-role-names", *ALL_CODES)
    draft_role = Role.objects.create(name="Entwurfsrolle")
    confirmed_role = Role.objects.create(name="Bestaetigungsrolle")
    login = User.objects.create_user("list-role-names@example.invalid")
    make_member(actor, "list-role-names", user=login, email="list-role-names@example.invalid")
    RoleAssignment.objects.create(user=login, role=draft_role)
    RoleAssignment.objects.create(user=login, role=confirmed_role)
    draft, _ = create_draft(
        client, subject="Rollenentwurf", mode="roles", roles=(draft_role,),
    )
    confirmed, _ = create_draft(
        client, subject="Rollenbestaetigt", mode="roles", roles=(confirmed_role,),
    )
    assert send_confirmed(client, confirmed).status_code == HTTPStatus.FOUND
    listing = client.get(reverse("circulars_admin:index"))
    assert listing.status_code == HTTPStatus.OK
    entries = {item["circular"].pk: item for item in listing.context["entries"]}
    assert entries[draft.pk]["role_names"] == "Entwurfsrolle"
    assert entries[confirmed.pk]["role_names"] == ""
    content = listing.content.decode()
    assert "Entwurfsrolle" in content
    assert "Bestaetigungsrolle" not in content
    assert circular_notifications.materialize_due(limit=1) == {"queued": 0, "skipped": 0}
    after_listing = client.get(reverse("circulars_admin:index"))
    after_entries = {item["circular"].pk: item for item in after_listing.context["entries"]}
    assert after_entries[confirmed.pk]["role_names"] == ""
    assert "Bestaetigungsrolle" not in after_listing.content.decode()
    detail = client.get(path("detail", confirmed.pk))
    assert detail.status_code == HTTPStatus.OK
    assert detail.context["role_rows"] == [{
        "name": "Bestaetigungsrolle", "recipient_count": 1,
    }]
