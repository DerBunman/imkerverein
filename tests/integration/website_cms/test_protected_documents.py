from datetime import date, timedelta
from hashlib import sha256
from unittest.mock import patch

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts import mfa
from accounts.models import DirectPermissionGrant, User
from accounts.permissions import PermissionCode
from members import lifecycle
from members.models import (
    Member,
    Membership,
    MembershipStatusPeriod,
    MembershipType,
    ProtectedDocument,
    ProtectedDocumentEvent,
    ProtectedDocumentRevision,
)

from .helpers import account
from .test_attachments import pdf_bytes

# Fixture accounts use force_login; real authentication tests retain Argon2.
pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]

OWN = PermissionCode.DOCUMENTS_READ_OWN
SHARED = PermissionCode.DOCUMENTS_READ_SHARED
MANAGE = PermissionCode.DOCUMENTS_MANAGE
APPROVE = PermissionCode.DOCUMENTS_APPROVE


def reader(name, *codes):
    user, client = account(name, *codes)
    member = Member.objects.create(member_number=f"IV-{name}", given_names="Demo", family_name=name, user=user)
    day = timezone.localdate()
    Membership.objects.create(member=member, membership_type=MembershipType.objects.get(key="ORDINARY"),
                              valid_from=day, recorded_by=user)
    MembershipStatusPeriod.objects.create(member=member, status="active", valid_from=day, recorded_by=user)
    return user, member, client


def route(name, doc=None, **kwargs):
    if doc is not None:
        kwargs["key"] = doc.pk
    return reverse("protected_docs:" + name, kwargs=kwargs)


def upload(data=None, mime="application/pdf"):
    return SimpleUploadedFile("test.pdf", pdf_bytes() if data is None else data, content_type=mime)


def create(client, title, member=None):
    target = route("create_personal", member_key=member.pk) if member else route("create")
    response = client.post(target, {"title": title, "upload": upload()})
    assert response.status_code == 302
    return ProtectedDocument.objects.get(title=title)


def approval(doc, **changes):
    return {"action": "publish", "expected": doc.generation, "reason": "Synthetische Freigabe",
            "confirm": "on", **changes}


def publish(client, doc):
    assert client.post(route("detail", doc), approval(doc)).status_code == 302
    doc.refresh_from_db()


def test_personal_acl_version_history_and_revocation(local_cms):
    actor, editor = account("doc-editor", MANAGE, PermissionCode.MEMBERS_READ)
    _, reviewer = account("doc-approver", APPROVE)
    user, member, client = reader("doc-owner", OWN)
    _, other, stranger = reader("doc-other", OWN, SHARED)
    doc = create(editor, "Persönlicher Bescheid", member)
    assert doc.owner == member and doc.published_id == doc.draft_id
    old = doc.draft_id
    url = route("download", doc)
    assert client.get(url).status_code == 200
    assert stranger.get(url).status_code == 404
    assert reviewer.post(route("detail", doc), approval(doc)).status_code == 403
    assert client.get(route("preview", doc, revision=old)).status_code == 404
    assert reviewer.get(route("preview", doc, revision=old)).status_code == 200
    response = client.get(url)
    assert response.status_code == 200 and response.content == pdf_bytes()
    assert "no-store" in response["Cache-Control"]
    assert response["Content-Disposition"].startswith("attachment;")
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response["Content-Security-Policy"] == "sandbox; default-src 'none'"
    assert stranger.get(url).status_code == 404
    assert "Persönlicher Bescheid" not in stranger.get(route("index")).content.decode()
    assert "Persönlicher Bescheid" in client.get(route("own")).content.decode()
    assert client.get(route("shared")).status_code == 403
    assert "Persönlicher Bescheid" not in stranger.get(route("shared")).content.decode()
    assert Client().get(url).status_code == 404
    assert client.get(route("preview", doc, revision=old)).status_code == 404
    second = pdf_bytes(page_extra=b"/Rotate 90")
    assert editor.post(route("detail", doc), {
        "action": "revision", "expected": doc.generation, "upload": upload(second), "reason": "Korrektur",
    }).status_code == 302
    doc.refresh_from_db()
    assert doc.published_id == doc.draft_id and doc.draft_id != old
    assert client.get(url).content == second
    assert editor.post(route("detail", doc), approval(doc, expected=0)).status_code == 400
    assert reviewer.get(route("preview", doc, revision=old)).content == pdf_bytes()
    assert doc.revisions.count() == 2
    event = ProtectedDocumentEvent.objects.get(document=doc, action="personal_update")
    assert event.actor_id == actor.pk and event.reason == "Korrektur"
    assert event.before["draft"] == 1 and event.after["draft"] == 2
    assert event.before["published"] == 1 and event.after["published"] == 2
    assert ProtectedDocumentEvent.objects.filter(document=doc, action="create_personal", actor=actor).count() == 1
    assert editor.post(route("detail", doc), {
        "action": "withdraw", "withdraw-expected": doc.generation,
        "withdraw-reason": "Korrektur notwendig", "withdraw-confirm": "on",
    }).status_code == 302
    assert client.get(url).status_code == 404
    doc.refresh_from_db()
    publish(editor, doc)
    grant = DirectPermissionGrant.objects.get(user=user, permission=OWN)
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    assert client.get(url).status_code == 404
    assert other.pk != member.pk


def test_shared_acl_scope_mfa_and_validation(local_cms):
    _, manager = account("doc-shared-manager", MANAGE, APPROVE)
    user, _, client = reader("doc-shared-reader", SHARED)
    _, _, general = reader("doc-general", PermissionCode.CONTENT_READ_INTERNAL)
    _, no_mfa = account("doc-unverified", MANAGE, verified=False)
    assert no_mfa.post(route("create"), {"title": "Verboten", "upload": upload()}).status_code == 403
    active = pdf_bytes(catalog_extra=b"/OpenAction << /S /JavaScript /JS (app.alert) >>")
    assert manager.post(route("create"), {"title": "Ungültig", "upload": upload(active)}).status_code == 400
    assert manager.post(route("create"), {"title": "Zu groß", "upload": upload(b"x" * (4 * 1024 * 1024 + 65537))}).status_code == 413
    assert not ProtectedDocument.objects.exists()
    doc = create(manager, "Vereinsprotokoll")
    other = create(manager, "Weiteres Protokoll")
    publish(manager, doc)
    publish(manager, other)
    assert general.get(route("download", doc)).status_code == 404
    assert client.get(route("download", doc)).status_code == 200
    grant = DirectPermissionGrant.objects.get(user=user, permission=SHARED)
    grant.scope_resource = "documents"
    grant.scope_id = str(doc.pk)
    grant.save(update_fields=["scope_resource", "scope_id"])
    assert client.get(route("download", doc)).status_code == 200
    assert client.get(route("download", other)).status_code == 404
    page = client.get(route("shared"))
    assert [item.pk for item in page.context["page_obj"]] == [doc.pk]
    assert client.get(route("own")).status_code == 403
    assert manager.get(route("preview", doc, revision=other.draft_id)).status_code == 404
    strict = Client(enforce_csrf_checks=True)
    strict.cookies = manager.cookies
    assert strict.post(route("detail", doc), approval(doc)).status_code == 403


def test_document_readers_do_not_require_mfa(local_cms):
    _, manager = account("doc-no-mfa-manager", MANAGE, APPROVE)
    doc = create(manager, "Vereinsprotokoll ohne MFA")
    publish(manager, doc)
    user = User.objects.create_user("doc-reader-no-mfa@example.invalid",
                                    password="Synthetic document reader passphrase 39!")
    member = Member.objects.create(member_number="IV-doc-no-mfa", given_names="Demo",
                                   family_name="Leser", user=user)
    day = timezone.localdate()
    Membership.objects.create(member=member, membership_type=MembershipType.objects.get(key="ORDINARY"),
                              valid_from=day, recorded_by=user)
    MembershipStatusPeriod.objects.create(member=member, status="active", valid_from=day, recorded_by=user)
    DirectPermissionGrant.objects.create(user=user, permission=SHARED)
    DirectPermissionGrant.objects.create(user=user, permission=OWN)
    assert not mfa.requires_mfa(user)
    client = Client()
    client.force_login(user)
    assert client.get(route("shared")).status_code == 200
    assert client.get(route("download", doc)).status_code == 200
    assert client.get(route("own")).status_code == 200


def test_shared_document_denied_at_resignation_before_cleanup(local_cms):
    actor, manager = account("doc-exit-manager", MANAGE, APPROVE, PermissionCode.MEMBERS_MANAGE,
                             PermissionCode.MEMBER_LIFECYCLE_MANAGE)
    user, member, client = reader("doc-exit-reader", SHARED)
    today = timezone.localdate()
    notice = date(today.year, 9, 30) if today.month >= 10 else today
    start = notice - timedelta(days=30)
    member.memberships.update(valid_from=start, recorded_by=actor)
    member.status_periods.update(valid_from=start, recorded_by=actor)
    doc = create(manager, "Vereinsprotokoll bei Austritt")
    publish(manager, doc)
    url = route("download", doc)
    assert client.get(url).content == pdf_bytes()
    grant = DirectPermissionGrant.objects.get(user=user, permission=SHARED)
    change = reverse("member_admin:lifecycle", kwargs={"key": member.pk})
    assert manager.post(change, {
        "kind": "resign", "notice_date": notice.isoformat(),
        "expected": lifecycle.revision(member), "reference": "Synthetische Kündigung", "confirm": "on",
    }).status_code == 302
    assert client.get(url).status_code == 200
    assert member.lifecycle_events.get(kind="resign").processed_at is None
    with patch("django.utils.timezone.localdate", return_value=lifecycle.resignation_boundary(notice)):
        grant.refresh_from_db()
        assert grant.revoked_at is None
        assert client.get(url).status_code == 404
        assert lifecycle.process_due() == 1
        grant.refresh_from_db()
        assert grant.revoked_at is not None
        assert client.get(url).status_code == 404


def test_document_list_is_bounded_and_excludes_binary_columns(local_cms):
    actor, manager = account("doc-query", MANAGE, APPROVE)
    doc = create(manager, "Dokument 1")
    publish(manager, doc)
    url = route("admin_index")

    def get():
        with CaptureQueriesContext(connection) as captured:
            page = manager.get(url)
        assert page.status_code == 200
        assert not any('"members_protecteddocumentrevision"."payload"' in query["sql"] for query in captured)
        return len(captured)

    small = get()
    for i in range(20):
        item = ProtectedDocument.objects.create(title=f"Test {i}", created_by=actor)
        raw = pdf_bytes()
        revision = ProtectedDocumentRevision.objects.create(
            document=item, number=1, payload=raw, size=len(raw), sha256=sha256(raw).hexdigest(), author=actor,
        )
        item.draft = revision
        item.published = revision
        item.save(update_fields=["draft", "published"])
    assert get() <= small + 1


def test_personal_reader_list_does_not_load_owner_per_row(local_cms):
    actor, member, client = reader("doc-query-reader", OWN)
    url = route("index")
    raw = pdf_bytes()

    def add(number):
        item = ProtectedDocument.objects.create(title=f"Persönlich {number}", owner=member, created_by=actor)
        revision = ProtectedDocumentRevision.objects.create(
            document=item, number=1, payload=raw, size=len(raw), sha256=sha256(raw).hexdigest(), author=actor,
        )
        item.published = revision
        item.save(update_fields=["published"])

    def measure():
        with CaptureQueriesContext(connection) as captured:
            page = client.get(url)
        assert page.status_code == 200
        assert not any('"members_protecteddocumentrevision"."payload"' in query["sql"] for query in captured)
        return len(captured)

    add(0)
    small = measure()
    for i in range(1, 21):
        add(i)
    assert measure() <= small + 1


def test_member_detail_documents_require_both_permissions_and_are_paginated(local_cms):
    _, manager = account("doc-panel-manager", MANAGE, PermissionCode.MEMBERS_READ)
    _, member, _ = reader("doc-panel-member", OWN)
    _, other, _ = reader("doc-panel-other", OWN)
    doc = create(manager, "Persönlicher Testbescheid", member)
    other_doc = create(manager, "Fremder Testbescheid", other)
    shared = create(manager, "Gemeinschaftlicher Testbescheid")
    url = reverse("member_admin:detail", kwargs={"key": member.pk})
    page = manager.get(url)
    assert page.status_code == 200
    assert [item.pk for item in page.context["personal_documents_page"]] == [doc.pk]
    assert route("preview", doc, revision=doc.published_id).encode() in page.content
    assert route("detail", other_doc).encode() not in page.content
    assert route("detail", shared).encode() not in page.content
    assert b"Bereitgestellt" in page.content
    _, member_only = account("doc-panel-members-only", PermissionCode.MEMBERS_READ)
    hidden = member_only.get(url)
    assert hidden.status_code == 200
    assert b'id="member-documents"' not in hidden.content
    assert doc.title.encode() not in hidden.content
    viewer, scoped = account("doc-panel-scoped", PermissionCode.MEMBERS_READ)
    grant = DirectPermissionGrant.objects.create(
        user=viewer, permission=APPROVE, scope_resource="documents", scope_id=str(doc.pk),
    )
    scoped_page = scoped.get(url)
    assert [item.pk for item in scoped_page.context["personal_documents_page"]] == [doc.pk]
    assert not scoped_page.context["can_create_personal_document"]
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    assert b'id="member-documents"' not in scoped.get(url).content
    for index in range(6):
        ProtectedDocument.objects.create(title=f"Testdokument {index}", owner=member, created_by=member.user)
    first = manager.get(url).context["personal_documents_page"]
    second = manager.get(url, {"documents_page": 2}).context["personal_documents_page"]
    assert first.paginator.count == 7
    assert len(first.object_list) == 5 and len(second.object_list) == 2
    assert {item.pk for item in first}.isdisjoint(item.pk for item in second)
