import json
from uuid import uuid4

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, override_settings
from django.urls import reverse

from accounts import mfa
from accounts.models import DirectPermissionGrant, MFADevice, User
from accounts.permissions import PermissionCode
from website import media
from website.models import Document, MediaAsset

from .helpers import (
    EDIT_CONTENT,
    PUBLISH_CONTENT,
    account,
    create_news,
    image_node,
    media_url,
    page_data,
    path,
    publish,
    rich_document,
    upload_image,
)

pytestmark = pytest.mark.django_db


def pdf_bytes(*, catalog_extra=b"", page_extra=b"", extra_objects=()):
    """Tiny synthetic PDF with a real xref table; no fixture or dependency."""
    stream = b"q\nQ\n"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R " + catalog_extra + b" >>",
        b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] /Resources << >> "
        b"/Contents 4 0 R " + page_extra + b" >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"endstream",
    ]
    objects.extend(extra_objects)
    content = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(content))
        content.extend(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = len(content)
    content.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        content.extend(f"{offset:010d} 00000 n \n".encode())
    content.extend(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return bytes(content)


def upload_pdf(client, key, *, audience="public", data=None, mime="application/pdf", label="Vereinsprotokoll"):
    return client.post(reverse("website:attachment_upload", kwargs={"key": key}), {
        "file": SimpleUploadedFile("test.pdf", pdf_bytes() if data is None else data, content_type=mime),
        "audience": audience, "label": label,
    }, HTTP_ACCEPT="application/json")


def uploaded(client, key, **kwargs):
    response = upload_pdf(client, key, **kwargs)
    assert response.status_code == 201, response.content
    return MediaAsset.objects.get(pk=response.json()["id"])


def test_pdf_attachment_revision_access_and_audit(local_cms, tmp_path):
    with override_settings(MEDIA_ROOT=tmp_path):
        _, editor = account("pdf-page", EDIT_CONTENT, PUBLISH_CONTENT)
        asset = uploaded(editor, "history", label="Protokoll Sitzung")
        public_url = media_url("public", "history", asset)
        assert asset.suffix == "pdf" and asset.width == asset.height == 0
        assert Client().get(public_url).status_code == 404
        assert Client().get(media_url("editor", "history", asset)).status_code == 404
        form = page_data()
        form.update(attachments_present="1", attachments=[str(asset.pk)])
        assert editor.post(path("edit", "history"), form).status_code == 302
        doc = Document.objects.get(pk="history")
        draft = doc.draft
        assert draft.payload["attachments"] == [str(asset.pk)]
        preview_url = media_url("preview", "history", asset, revision_id=draft.pk)
        assert Client().get(preview_url).status_code == 404
        preview_page = editor.get(path("preview", "history", revision_id=draft.pk, layout="public"))
        assert preview_url.encode() in preview_page.content
        response = editor.get(preview_url)
        assert response.status_code == 200 and "no-store" in response["Cache-Control"]
        assert response["Content-Disposition"] == 'attachment; filename="protokoll-sitzung.pdf"'
        assert response["Content-Type"] == "application/pdf"
        assert response["X-Content-Type-Options"] == "nosniff"
        assert b"".join(response.streaming_content) == pdf_bytes()
        assert publish(editor, "history", draft).status_code == 302
        assert public_url.encode() in Client().get(reverse("website:page", kwargs={"key": "history"})).content
        response = Client().get(public_url)
        assert response.status_code == 200 and b"".join(response.streaming_content) == pdf_bytes()
        form = page_data(draft.pk)
        form["attachments_present"] = "1"
        assert editor.post(path("edit", "history"), form).status_code == 302
        doc.refresh_from_db()
        assert not doc.draft.payload.get("attachments")
        assert publish(editor, "history", doc.draft).status_code == 302
        assert Client().get(public_url).status_code == 404
        assert editor.post(path("restore", "history"), {"expected": doc.draft_id, "revision": draft.pk}).status_code == 302
        doc.refresh_from_db()
        assert doc.draft.payload["attachments"] == [str(asset.pk)]
        call_command("audit_cms_media", check=True)
        media.storage().delete(media.storage_name(asset))
        with pytest.raises(CommandError):
            call_command("audit_cms_media", check=True)
        assert publish(editor, "history", doc.draft).status_code == 409


def test_pdf_upload_rejects_forged_active_or_oversized_content(local_cms, tmp_path):
    with override_settings(MEDIA_ROOT=tmp_path):
        _, editor = account("pdf-invalid", EDIT_CONTENT, PUBLISH_CONTENT)
        assert upload_pdf(Client(), "history").status_code == 403
        assert upload_pdf(editor, "history", mime="text/html").status_code == 400
        assert upload_pdf(editor, "history", data=b"%PDF-1.4\n<html>fake</html>\n%%EOF").status_code == 400
        active = pdf_bytes(catalog_extra=b"/OpenAction << /S /JavaScript /JS (app.alert) >>")
        assert upload_pdf(editor, "history", data=active).status_code == 400
        assert upload_pdf(editor, "history", data=b"x" * (4 * 1024 * 1024 + 65537)).status_code == 413
        strict = Client(enforce_csrf_checks=True)
        strict.cookies = editor.cookies
        assert upload_pdf(strict, "history").status_code == 403
        assert upload_pdf(editor, "history", audience="internal").status_code == 400
        assert upload_pdf(editor, "theme").status_code == 403
        assert not MediaAsset.objects.exists()


def test_pdf_attachment_type_document_and_audience_boundaries(local_cms, tmp_path):
    with override_settings(MEDIA_ROOT=tmp_path):
        _, editor = account("pdf-internal", EDIT_CONTENT, PUBLISH_CONTENT, PermissionCode.CONTENT_READ_INTERNAL)
        key, original = create_news(editor, title="Internes PDF", audience="internal")
        asset = uploaded(editor, key, audience="internal")
        foreign = uploaded(editor, "history")
        result = upload_image(editor, key, audience="internal")
        assert result.status_code == 201
        image = MediaAsset.objects.get(pk=result.json()["id"])
        form = {"expected": original.pk, "title": "PDF", "body": "Text", "description": "",
                "audience": "internal", "attachments": [str(asset.pk)], "attachments_present": "1"}
        for ids in ([str(foreign.pk)], [str(image.pk)], [str(asset.pk)] * 2, [str(uuid4())]):
            assert editor.post(path("edit", key), {**form, "attachments": ids}).context["form"].errors
        assert editor.post(path("edit", key), {**form, "cover_image": str(asset.pk)}).context["form"].errors
        assert editor.post(path("edit", key), {**form, "rich": json.dumps(rich_document(image_node(asset)))}).context["form"].errors
        assert editor.post(path("edit", key), {**form, "audience": "public"}).context["form"].errors
        assert editor.post(path("edit", key), form).status_code == 302
        doc = Document.objects.get(pk=key)
        assert publish(editor, key, doc.draft).status_code == 302
        assert Client().get(media_url("public", key, asset)).status_code == 404
        assert Client().get(media_url("internal", key, asset)).status_code == 404
        _, reader = account("pdf-reader", PermissionCode.CONTENT_READ_INTERNAL)
        assert reader.get(reverse("website:news_internal_detail", kwargs={"key": key})).status_code == 200
        response = reader.get(media_url("internal", key, asset))
        assert response.status_code == 200 and b"".join(response.streaming_content) == pdf_bytes()
        form.update(expected=doc.draft_id, audience="public", rebind_media="on")
        assert editor.post(path("edit", key), form).status_code == 302
        doc.refresh_from_db()
        copy = MediaAsset.objects.get(pk=doc.draft.payload["attachments"][0])
        assert copy.pk != asset.pk and copy.audience == "public"
        assert Client().get(media_url("public", key, copy)).status_code == 404
        assert publish(editor, key, doc.draft).status_code == 302
        assert Client().get(media_url("public", key, asset)).status_code == 404
        assert reader.get(media_url("internal", key, asset)).status_code == 404
        response = Client().get(media_url("public", key, copy))
        assert response.status_code == 200 and b"".join(response.streaming_content) == pdf_bytes()


def test_pdf_upload_accepts_tagged_layout_and_content_credentials(local_cms, tmp_path):
    with override_settings(MEDIA_ROOT=tmp_path):
        _, editor = account("pdf-metadata", EDIT_CONTENT, PUBLISH_CONTENT)
        tagged = pdf_bytes(
            catalog_extra=b"/StructTreeRoot 5 0 R /MarkInfo << /Marked true >>",
            extra_objects=(
                b"<< /Type /StructTreeRoot /K [6 0 R] >>",
                b"<< /Type /StructElem /S /Figure /P 5 0 R /Pg 3 0 R /K [] /A << /O /Layout /Placement /Block /BBox [0 0 100 100] >> >>",
            ),
        )
        assert upload_pdf(editor, "history", data=tagged).status_code == 201
        # Synthetic provenance shape only; never commit personal uploaded PDFs.
        manifest = b"synthetic test metadata"
        credentials = pdf_bytes(
            catalog_extra=b"/AF [5 0 R] /Names << /EmbeddedFiles << /Names [(Content Credentials) 5 0 R] >> >>",
            extra_objects=(
                b"<< /Type /Filespec /Subtype (application/c2pa) /AFRelationship /C2PA_Manifest /F (Content Credentials) /UF (Content Credentials) /EF << /F 6 0 R >> >>",
                b"<< /Type /EmbeddedFile /Subtype /application#2fc2pa /Length "
                + str(len(manifest)).encode() + b" >>\nstream\n" + manifest + b"\nendstream",
            ),
        )
        assert upload_pdf(editor, "history", data=credentials).status_code == 201



def test_public_downloads_page_uses_cms_publication_and_attachment_permissions(local_cms, tmp_path):
    with override_settings(MEDIA_ROOT=tmp_path):
        _, editor = account("downloads-editor", EDIT_CONTENT)
        _, publisher = account("downloads-publisher", PUBLISH_CONTENT)
        visitor = Client()
        downloads_url = reverse("website:page", kwargs={"key": "downloads"})
        home_url = reverse("website:home")
        assert visitor.get(downloads_url).status_code == 404
        assert downloads_url.encode() not in visitor.get(home_url).content
        assert editor.get(path("edit", "downloads")).status_code == 200
        assert visitor.get(path("edit", "downloads")).status_code == 403
        assert upload_pdf(publisher, "downloads").status_code == 403
        assert upload_pdf(editor, "downloads", audience="internal").status_code == 400
        asset = uploaded(editor, "downloads", label="Synthetischer Mitgliedsantrag")
        url = media_url("public", "downloads", asset)
        form = page_data()
        form.update(title="Downloads", attachments_present="1", attachments=[str(asset.pk)])
        assert editor.post(path("edit", "downloads"), form).status_code == 302
        doc = Document.objects.get(pk="downloads")
        draft = doc.draft
        assert visitor.get(url).status_code == 404
        assert visitor.get(downloads_url).status_code == 404
        assert downloads_url.encode() not in visitor.get(home_url).content
        assert publish(editor, "downloads", draft).status_code == 403
        assert publish(publisher, "downloads", draft).status_code == 302
        response = visitor.get(downloads_url)
        assert response.status_code == 200 and url.encode() in response.content
        assert b"Synthetischer Mitgliedsantrag" in response.content
        home_html = visitor.get(home_url).content
        navigation = home_html.split(b'<nav class="nav" aria-label="')[1].split(b"</nav>")[0]
        assert downloads_url.encode() in navigation
        assert downloads_url.encode() not in home_html.split(b'<footer class="footer">')[1]
        assert b'aria-current="page">Downloads</a>' in response.content
        assert path("edit", "downloads").encode() not in response.content
        assert path("edit", "downloads").encode() in editor.get(downloads_url).content
        target_url = reverse("website:editor_targets", kwargs={"key": "history"})
        assert ["page:downloads", "Downloads"] in editor.get(target_url).json()["targets"]
        response = visitor.get(url)
        assert response.status_code == 200
        assert b"".join(response.streaming_content) == pdf_bytes()
        doc.refresh_from_db()
        withdraw = reverse("website:cms_page_unpublish", kwargs={"key": "downloads"})
        assert publisher.post(withdraw, {"expected": draft.pk, "publication_version": doc.publication_version,
                                         "confirm": "on"}).status_code == 302
        assert visitor.get(downloads_url).status_code == 404
        assert visitor.get(url).status_code == 404
        assert downloads_url.encode() not in visitor.get(home_url).content
        assert publish(publisher, "downloads", draft).status_code == 302
        assert visitor.get(url).status_code == 200
        form = page_data(draft.pk)
        form.update(title="Downloads", attachments_present="1")
        assert editor.post(path("edit", "downloads"), form).status_code == 302
        doc.refresh_from_db()
        assert publish(publisher, "downloads", doc.draft).status_code == 302
        assert visitor.get(url).status_code == 404


def test_internal_downloads_are_never_public(local_cms, tmp_path):
    with override_settings(MEDIA_ROOT=tmp_path):
        key = "internal-downloads"
        read = PermissionCode.DOWNLOADS_READ_INTERNAL
        _, editor = account("internal-download-editor", EDIT_CONTENT, PUBLISH_CONTENT, read)
        _, reader = account("internal-download-reader", read, scope=("content", key))
        _, unrelated = account("internal-download-unrelated", read, scope=("content", "history"))
        _, public_editor = account("public-download-editor", EDIT_CONTENT, PUBLISH_CONTENT)
        _, unverified = account("internal-download-unverified", read, verified=False)
        ordinary = User.objects.create_user("ordinary-download@example.invalid", password="Synthetic download test only 123!")
        grant = DirectPermissionGrant.objects.create(user=ordinary, permission=read)
        password_only = Client()
        password_only.force_login(ordinary)
        assert not MFADevice.objects.filter(user=ordinary).exists()
        assert not mfa.requires_mfa(ordinary)
        page = reverse("website:internal_downloads")
        public_page = reverse("website:page", kwargs={"key": key})
        assert Client().get(page).status_code == 404
        assert unrelated.get(page).status_code == 404
        assert unverified.get(page).status_code in (302, 404)
        assert public_editor.get(path("edit", key)).status_code == 403
        assert upload_pdf(public_editor, key, audience="internal").status_code == 403
        assert upload_pdf(editor, key, audience="public").status_code == 400
        assert upload_pdf(editor, key, audience="board").status_code == 400
        asset = uploaded(editor, key, audience="internal", label="Internes Testprotokoll")
        private = media_url("internal", key, asset)
        public = media_url("public", key, asset)
        assert reader.get(private).status_code == 404
        form = page_data()
        form.update(title="Interne Downloads", attachments_present="1", attachments=[str(asset.pk)])
        assert editor.post(path("edit", key), form).status_code == 302
        doc = Document.objects.get(pk=key)
        draft = doc.draft
        assert draft.payload["audience"] == "internal"
        assert publish(editor, key, draft).status_code == 302
        assert reader.get(page).status_code == 200
        assert private.encode() in reader.get(page).content
        assert password_only.get(reverse("accounts:home")).status_code == 200
        assert page.encode() in password_only.get(reverse("accounts:home")).content
        assert private.encode() in password_only.get(page).content
        result = password_only.get(private)
        assert result.status_code == 200 and b"".join(result.streaming_content) == pdf_bytes()
        assert password_only.get(path("edit", key)).status_code == 403
        assert upload_pdf(password_only, key, audience="internal").status_code == 403
        assert publish(password_only, key, draft).status_code == 403
        grant.delete()
        assert password_only.get(page).status_code == 404
        assert password_only.get(private).status_code == 404
        assert page.encode() in reader.get(reverse("accounts:home")).content
        assert page.encode() not in unrelated.get(reverse("accounts:home")).content
        assert Client().get(page).status_code == 404
        assert reader.get(public_page).status_code == 404
        assert reader.get(public).status_code == 404
        assert unrelated.get(private).status_code == 404
        assert unverified.get(private).status_code == 404
        assert Client().get(private).status_code == 404
        response = reader.get(private)
        assert response.status_code == 200 and b"".join(response.streaming_content) == pdf_bytes()
        assert public_editor.get(media_url("editor", key, asset)).status_code == 404
        targets = reverse("website:editor_targets", kwargs={"key": key})
        assert ["page:internal-downloads", "Interne Downloads"] in editor.get(targets).json()["targets"]
        targets = reverse("website:editor_targets", kwargs={"key": "history"})
        assert ["page:internal-downloads", "Interne Downloads"] not in editor.get(targets).json()["targets"]
        form = page_data(draft.pk)
        form["attachments_present"] = "1"
        assert editor.post(path("edit", key), form).status_code == 302
        doc.refresh_from_db()
        assert publish(editor, key, doc.draft).status_code == 302
        assert reader.get(private).status_code == 404


def test_member_resignation_denies_direct_download_before_cleanup(local_cms, tmp_path):
    from datetime import date, timedelta
    from unittest.mock import patch

    from django.utils import timezone

    from members import lifecycle
    from members.models import Member, Membership, MembershipStatusPeriod, MembershipType

    with override_settings(MEDIA_ROOT=tmp_path):
        key = "internal-downloads"
        read = PermissionCode.DOWNLOADS_READ_INTERNAL
        actor, manager = account("exit-download-manager", EDIT_CONTENT, PUBLISH_CONTENT, read,
                                 PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBER_LIFECYCLE_MANAGE)
        asset = uploaded(manager, key, audience="internal", label="Internes Testprotokoll")
        form = page_data()
        form.update(title="Interne Downloads", attachments_present="1", attachments=[str(asset.pk)])
        assert manager.post(path("edit", key), form).status_code == 302
        assert publish(manager, key, Document.objects.get(pk=key).draft).status_code == 302
        private = media_url("internal", key, asset)
        page = reverse("website:internal_downloads")
        user = User.objects.create_user("exit-download-reader@example.invalid",
                                        password="Synthetic lifecycle download test 42!")
        member = Member.objects.create(member_number="IV-exit-download", given_names="Demo",
                                       family_name="Biene", user=user, contact_email=user.email)
        today = timezone.localdate()
        start = today - timedelta(days=30)
        Membership.objects.create(member=member, membership_type=MembershipType.objects.get(key="ORDINARY"),
                                  valid_from=start, recorded_by=actor)
        MembershipStatusPeriod.objects.create(member=member, status="active", valid_from=start, recorded_by=actor)
        grant = DirectPermissionGrant.objects.create(user=user, permission=read)
        reader = Client()
        reader.force_login(user)
        assert not mfa.requires_mfa(user)
        response = reader.get(private)
        assert response.status_code == 200 and b"".join(response.streaming_content) == pdf_bytes()
        notice = date(today.year, 9, 30) if today.month >= 10 else today
        boundary = lifecycle.resignation_boundary(notice)
        change = reverse("member_admin:lifecycle", kwargs={"key": member.pk})
        assert manager.post(change, {"kind": "resign", "notice_date": notice.isoformat(),
                                     "expected": lifecycle.revision(member), "reference": "Synthetische Kündigung",
                                     "confirm": "on"}).status_code == 302
        assert reader.get(page).status_code == 200
        assert member.lifecycle_events.get(kind="resign").processed_at is None
        with patch("django.utils.timezone.localdate", return_value=boundary):
            # Effective-date denial must not depend on the periodic worker.
            grant.refresh_from_db()
            assert grant.revoked_at is None
            assert reader.get(page).status_code == 404
            assert reader.get(private).status_code == 404
            assert lifecycle.process_due() == 1
            grant.refresh_from_db()
            user.refresh_from_db()
            assert grant.revoked_at is not None and user.mfa_epoch == 1
            assert reader.get(reverse("accounts:home")).status_code == 302
            assert lifecycle.process_due() == 0
            reader.force_login(user)
            assert reader.get(private).status_code == 404


@pytest.mark.parametrize("uri", ["mailto:verein@example.invalid", "https://example.invalid/info", "http://example.invalid/"])
def test_pdf_accepts_ordinary_clickable_links(local_cms, tmp_path, uri):
    with override_settings(MEDIA_ROOT=tmp_path):
        _, editor = account("pdf-link", EDIT_CONTENT, PUBLISH_CONTENT)
        link = (b"<< /Subtype /Link /Rect [10 10 30 30] /BS << /W 0 >> "
                b"/A << /Type /Action /S /URI /URI (" + uri.encode() + b") >> >>")
        data = pdf_bytes(page_extra=b"/Annots [5 0 R]", extra_objects=(link,))
        assert upload_pdf(editor, "history", data=data).status_code == 201


@pytest.mark.parametrize("action", [
    b"/S /URI /URI (javascript:alert)", b"/S /URI /URI (file:///etc/passwd)",
    b"/S /URI /URI (https://example.invalid/) /Next << /S /Launch /F (program) >>",
    b"/S /Launch /F (program)", b"/S /JavaScript /JS (app.alert)",
])
def test_pdf_rejects_unsafe_link_actions(local_cms, tmp_path, action):
    with override_settings(MEDIA_ROOT=tmp_path):
        _, editor = account("pdf-unsafe-link", EDIT_CONTENT, PUBLISH_CONTENT)
        link = b"<< /Subtype /Link /Rect [10 10 30 30] /A << " + action + b" >> >>"
        data = pdf_bytes(page_extra=b"/Annots [5 0 R]", extra_objects=(link,))
        assert upload_pdf(editor, "history", data=data).status_code == 400
