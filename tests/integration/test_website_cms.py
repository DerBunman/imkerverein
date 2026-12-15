import json
from datetime import timedelta
from io import BytesIO
from unittest.mock import patch

import pyotp
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image, PngImagePlugin

from accounts import mfa
from accounts.models import DirectPermissionGrant, MFADevice, RoleAdministration, RoleControl, User
from accounts.permissions import PermissionCode
from website import cms
from website.models import Document, MediaAsset, Publication, Revision
from website.theme import MENU_LABELS, SECTIONS

pytestmark = pytest.mark.django_db
EDIT_THEME = PermissionCode.WEBSITE_MANAGE_THEME
PUBLISH_THEME = PermissionCode.WEBSITE_PUBLISH_THEME
EDIT_CONTENT = PermissionCode.CONTENT_EDIT
PUBLISH_CONTENT = PermissionCode.CONTENT_PUBLISH


def path(action, key="theme", **kwargs):
    return reverse("website:cms_" + action, kwargs={"key": key, **kwargs})


@pytest.fixture
def local_cms():
    RoleControl.objects.get_or_create(pk=1)
    with (
        patch("accounts.role_admin.local_enabled", return_value=True),
        patch("website.context.local_preview_enabled", return_value=True),
        patch("website.views.local_preview_enabled", return_value=True),
    ):
        yield


def account(name, *codes, verified=True, scope=None):
    user = User.objects.create_user(f"{name}@example.invalid", password="Synthetic cms test passphrase 39!")
    for code in codes:
        DirectPermissionGrant.objects.create(
            user=user, permission=code,
            **({"scope_resource": scope[0], "scope_id": scope[1]} if scope else {}),
        )
    MFADevice.objects.create(user=user, encrypted_seed=mfa.encrypt_seed(user, pyotp.random_base32()))
    client = Client()
    client.force_login(user)
    if verified:
        session = client.session
        session[mfa.MARKER] = {
            "user": user.pk, "epoch": user.mfa_epoch, "at": int(timezone.now().timestamp()),
        }
        session.save()
    return user, client


def theme_data(preset="a", expected=0, **changes):
    return {
        "expected": expected, "preset": preset,
        **{f"section_{index}": value for index, value in enumerate(SECTIONS)},
        **{f"menu_{index}": value for index, value in enumerate(MENU_LABELS)},
        **changes,
    }


def draft_theme(client, preset="a", expected=0, **changes):
    response = client.post(path("edit"), theme_data(preset, expected, **changes))
    assert response.status_code == 302, response.context["form"].errors if response.context else ""
    return Document.objects.get(pk="theme").draft


def identity_data(**changes):
    doc = Document.objects.filter(pk="theme").select_related("draft", "published").first()
    revision = (doc.draft or doc.published) if doc else None
    payload = revision.payload if revision else cms.DEFAULT_THEME
    return {
        "expected": (doc.draft_id or 0) if doc else 0,
        "publication_version": doc.publication_version if doc else 0,
        "name": payload["name"], "tagline": payload["tagline"],
        **{f"media_{slot}": payload.get("media", {}).get(slot, "") for slot in ("logo", "favicon", "hero")},
        **changes,
    }


def publish(client, key, revision):
    return client.post(path("publish", key), {"expected": revision.pk, "confirm": "on",
                                               "publication_version": Document.objects.get(pk=key).publication_version})


def page_data(expected=0, body="Synthetischer Seiteninhalt"):
    return {"title": "Testseite", "description": "Testbeschreibung", "body": body, "expected": expected}


def test_theme_permissions_separate_from_content_and_password_only(local_cms):
    _, editor = account("editor", EDIT_THEME)
    _, publisher = account("publisher", PUBLISH_THEME)
    _, news = account("news", EDIT_CONTENT, PUBLISH_CONTENT)
    _, password = account("password", EDIT_THEME, verified=False)
    for client in (Client(), news, password):
        assert client.get(path("edit")).status_code == 403
        assert client.post(path("edit"), theme_data()).status_code == 403
    assert publisher.post(path("edit"), theme_data()).status_code == 403
    draft = draft_theme(editor, "b")
    assert publish(editor, "theme", draft).status_code == 403
    assert editor.get(path("edit", "history")).status_code == 403
    assert publisher.get(path("preview", revision_id=draft.pk, layout="portal")).status_code == 200
    assert publish(publisher, "theme", draft).status_code == 302
    assert Publication.objects.filter(revision=draft).count() == 1


def test_theme_draft_preview_publish_restore_and_session_switch(local_cms):
    user, editor = account("theme-owner", EDIT_THEME, PUBLISH_THEME)
    public = Client()
    original = draft_theme(editor, "b", name="Synthetischer Verein")  # injected identity must be ignored
    assert public.get("/").context["site_theme"].preset == "a"
    assert b"Synthetischer Verein" not in public.get("/").content
    preview = path("preview", revision_id=original.pk, layout="public")
    assert public.get(preview).status_code == 403
    response = editor.get(preview)
    assert response.context["site_theme"].preset == "b"
    assert "no-store" in response["Cache-Control"]
    assert publish(editor, "theme", original).status_code == 302
    assert public.get("/").context["site_theme"].preset == "b"
    assert b"Synthetischer Verein" not in public.get("/").content
    second = draft_theme(editor, "c", original.pk, radius="compact")
    assert public.get("/").context["site_theme"].preset == "b"
    assert publish(editor, "theme", second).status_code == 302
    assert public.get("/").context["site_theme"].portal_nav == "top"
    assert public.get("/").context["site_theme"].radius == "compact"
    assert editor.post(path("restore"), {"expected": second.pk, "revision": original.pk}).status_code == 302
    restored = Document.objects.get(pk="theme").draft
    assert restored.pk not in (original.pk, second.pk)
    assert restored.restored_from_id == original.pk and restored.author_id == user.pk
    assert publish(editor, "theme", restored).status_code == 302
    assert public.get("/").context["site_theme"].preset == "b"
    reset = draft_theme(editor, "a", restored.pk, reset="on")
    assert publish(editor, "theme", reset).status_code == 302
    assert public.get("/").context["site_theme"].preset == "a"
    assert Revision.objects.filter(document_id="theme").count() == 4
    assert Publication.objects.filter(revision__document_id="theme").count() == 4
    public.post(reverse("website:preview"), {"preset": "c", "return_to": "public"})
    assert public.get("/").context["site_theme"].preset == "c"
    public.post(reverse("website:preview"), {"preset": "published", "return_to": "public"})
    assert public.get("/").context["site_theme"].preset == "a"


def test_invalid_theme_stale_editor_and_cross_document_restore(local_cms):
    _, client = account("editor", EDIT_THEME, PUBLISH_THEME, EDIT_CONTENT)
    first = draft_theme(client)
    for change in (
        {"primary": "</style>"}, {"ink": "#ffffff"}, {"section_1": "hero"},
        {"logo": "https://evil.invalid"}, {"radius": "evil"},
    ):
        response = client.post(path("edit"), theme_data(expected=first.pk, **change))
        assert response.status_code == 200 and response.context["form"].errors
    response = client.post(path("edit"), theme_data(expected=0))
    assert response.status_code == 200 and response.context["form"].errors
    assert Document.objects.get(pk="theme").draft_id == first.pk
    assert client.post(path("edit", "history"), page_data()).status_code == 302
    other = Document.objects.get(pk="history").draft
    assert client.post(path("restore"), {"expected": first.pk, "revision": other.pk}).status_code == 403
    assert client.get(path("preview", revision_id=other.pk, layout="public")).status_code == 404
    assert client.post(path("publish"), {"expected": 0, "confirm": "on"}).status_code == 409
    assert Publication.objects.count() == 0


def test_plain_text_cms_drafts_and_publication_do_not_leak(local_cms):
    _, editor = account("page-editor", EDIT_CONTENT)
    _, publisher = account("page-publisher", PUBLISH_CONTENT)
    text = '<script>alert(1)</script> & "draft"'
    assert editor.post(path("edit", "history"), page_data(body=text)).status_code == 302
    draft = Document.objects.get(pk="history").draft
    public_url = reverse("website:page", kwargs={"key": "history"})
    preview = path("preview", "history", revision_id=draft.pk, layout="public")
    assert Client().get(public_url).status_code == 404
    assert Client().get(preview).status_code == 403
    assert b"&lt;script&gt;" in editor.get(preview).content
    assert publish(editor, "history", draft).status_code == 403
    assert publish(publisher, "history", draft).status_code == 302
    public = Client().get(public_url)
    assert public.status_code == 200
    assert b"<script>" not in public.content and b"&lt;script&gt;" in public.content
    assert b'Testbeschreibung' in public.content
    assert editor.post(path("edit", "history"), page_data(draft.pk, body="Private draft")).status_code == 302
    assert b"Private draft" not in Client().get(public_url).content
    for key in ("board", "imprint", "privacy"):
        assert editor.post(path("edit", key), page_data()).status_code == 302
        revision = Document.objects.get(pk=key).draft
        assert publish(publisher, key, revision).status_code == 409
        assert Client().get(reverse("website:page", kwargs={"key": key})).status_code == 404


def test_scopes_and_revocation_and_production_guard(local_cms):
    user, client = account("scoped", EDIT_CONTENT, scope=("content", "history"))
    assert client.get(path("edit", "history")).status_code == 200
    assert client.get(path("edit", "goals")).status_code == 403
    assert client.get(path("edit")).status_code == 403
    grant = DirectPermissionGrant.objects.get(user=user)
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    assert client.get(path("edit", "history")).status_code == 403
    _, admin = account("guard", EDIT_THEME, PUBLISH_THEME)
    draft = draft_theme(admin, "c")
    assert publish(admin, "theme", draft).status_code == 302
    with patch("accounts.role_admin.local_enabled", return_value=False):
        assert admin.get(path("edit")).status_code == 403
        assert Client().get("/").context["site_theme"].preset == "a"


def test_csrf_session_mfa_and_explicit_confirmation(local_cms):
    _, client = account("admin", EDIT_THEME, PUBLISH_THEME)
    draft = draft_theme(client)
    strict = Client(enforce_csrf_checks=True)
    strict.cookies = client.cookies
    assert strict.post(path("publish"), {"expected": draft.pk, "confirm": "on"}).status_code == 403
    assert client.get(path("publish")).status_code == 405
    assert client.post(path("publish"), {"expected": draft.pk}).status_code == 409
    session = client.session
    marker = session[mfa.MARKER]
    marker["at"] -= int(timedelta(minutes=31).total_seconds())
    session[mfa.MARKER] = marker
    session.save()
    assert client.get(path("edit")).status_code == 200
    assert publish(client, "theme", draft).status_code == 302
    assert Publication.objects.count() == 1
    session = client.session
    marker = session[mfa.MARKER]
    marker["at"] -= 8 * 60 * 60
    session[mfa.MARKER] = marker
    session.save()
    assert publish(client, "theme", draft).status_code == 403
    assert Publication.objects.count() == 1


def test_seed_keeps_existing_revisions_and_publish_rolls_back(local_cms):
    _, client = account("admin", EDIT_THEME, PUBLISH_THEME)
    draft = draft_theme(client)
    request = client.get(path("edit")).wsgi_request
    with patch("website.cms.Publication.objects.create", side_effect=RuntimeError("test failure")):
        with pytest.raises(RuntimeError):
            cms.publish_revision(request, "theme", draft.pk, publication_version=0)
    assert Document.objects.get(pk="theme").published_id is None
    assert Document.objects.get(pk="theme").draft_id == draft.pk


def create_news(client, *, title, audience, rich=None):
    response = client.post(reverse("website:news_create"))
    assert response.status_code == 302
    key = response.url.rstrip("/").split("/")[-1]
    data = {"expected": 0, "title": title, "description": "Zusammenfassung", "body": "Nachricht", "audience": audience}
    if rich is not None:
        data["rich"] = json.dumps(rich)
    assert client.post(path("edit", key), data).status_code == 302
    return key, Document.objects.get(pk=key).draft


def rich_document(*nodes):
    return {"type": "doc", "content": list(nodes)}


def paragraph(text):
    return {"type": "paragraph", "content": [{"type": "text", "text": text}]}


def test_rich_content_pages_preserve_legacy_revisions_and_reject_invalid_json(local_cms):
    _, client = account("rich-editor", EDIT_CONTENT, PUBLISH_CONTENT)
    assert client.post(path("edit", "history"), page_data(body="Legacy\nText")).status_code == 302
    old = Document.objects.get(pk="history").draft
    data = page_data(old.pk)
    data["rich"] = json.dumps(rich_document({"type": "heading", "attrs": {"level": 2}, "content": [{"type": "text", "text": "<script>"}]}))
    assert client.post(path("edit", "history"), data).status_code == 302
    draft = Document.objects.get(pk="history").draft
    assert draft.payload["rich"]["content"][0]["type"] == "heading"
    assert draft.payload["body"] == "<script>"
    old.refresh_from_db()
    assert old.payload["body"] == "Legacy\nText" and "rich" not in old.payload
    assert publish(client, "history", draft).status_code == 302
    html = Client().get(reverse("website:page", kwargs={"key": "history"})).content
    assert b"<h2>&lt;script&gt;</h2>" in html and b"<script>" not in html
    data = page_data(draft.pk)
    data["rich"] = json.dumps(rich_document({"type": "script"}))
    response = client.post(path("edit", "history"), data)
    assert response.status_code == 200 and response.context["form"].errors
    assert response.context["editor_initial"] == draft.payload["rich"]
    assert client.post(path("edit", "history"), page_data(draft.pk)).context["form"].errors
    assert Document.objects.get(pk="history").draft_id == draft.pk


def test_news_audiences_no_title_leak_scoped_read_and_archive(local_cms):
    _, editor = account("news-editor", EDIT_CONTENT, PermissionCode.CONTENT_READ_INTERNAL)
    _, public_editor = account("public-editor", EDIT_CONTENT)
    _, board_editor = account("board-editor", EDIT_CONTENT, PermissionCode.CONTENT_READ_BOARD)
    _, board_publisher = account("board-publisher", PUBLISH_CONTENT, PermissionCode.CONTENT_READ_BOARD)
    _, publisher = account("news-publisher", PUBLISH_CONTENT, PermissionCode.CONTENT_READ_INTERNAL)
    _, member = account("news-member", PermissionCode.CONTENT_READ_INTERNAL, EDIT_CONTENT)
    _, board = account("news-board", PermissionCode.CONTENT_READ_BOARD)
    _, ordinary = account("news-ordinary")
    public_key, public = create_news(editor, title="Öffentliche Nachricht", audience="public")
    private_key, private = create_news(editor, title="Internes Geheimnis", audience="internal")
    board_key, board_draft = create_news(board_editor, title="Vorstand vertraulich", audience="board")
    assert publish(board_editor, board_key, board_draft).status_code == 403
    assert publish(publisher, board_key, board_draft).status_code == 403
    assert publish(board_publisher, board_key, board_draft).status_code == 302
    assert editor.get(path("edit", board_key)).status_code == 403
    assert public_editor.get(path("edit", private_key)).status_code == 403
    assert b"Vorstand vertraulich" not in editor.get(reverse("website:news_admin")).content
    for key, draft in ((public_key, public), (private_key, private)):
        assert publish(editor, key, draft).status_code == 403
        assert publish(publisher, key, draft).status_code == 302
    public_list = Client().get(reverse("website:news_list"))
    assert "Öffentliche Nachricht" in public_list.content.decode()
    assert b"Internes Geheimnis" not in public_list.content and b"Vorstand vertraulich" not in public_list.content
    assert b"Internes Geheimnis" not in Client().get("/").content
    for key in (private_key, board_key):
        assert Client().get(reverse("website:news_detail", kwargs={"key": key})).status_code == 404
    assert Client().get(reverse("website:news_internal")).status_code == 404
    assert ordinary.get(reverse("website:news_internal")).status_code == 404
    internal_url = reverse("website:news_internal").encode()
    assert internal_url in member.get(reverse("accounts:home")).content
    assert internal_url in member.get(reverse("website:cms")).content
    assert internal_url in member.get(path("edit", private_key)).content
    assert internal_url not in ordinary.get(reverse("accounts:home")).content
    assert internal_url not in public_editor.get(reverse("website:cms")).content
    assert b"Internes Geheimnis" in member.get(reverse("accounts:home")).content
    assert b"Internes Geheimnis" not in ordinary.get(reverse("accounts:home")).content
    assert b"Vorstand vertraulich" not in member.get(reverse("accounts:home")).content
    assert b"Vorstand vertraulich" in board.get(reverse("accounts:home")).content
    assert b"Internes Geheimnis" in member.get(reverse("website:news_internal")).content
    assert b"Vorstand vertraulich" not in member.get(reverse("website:news_internal")).content
    assert b"Vorstand vertraulich" in board.get(reverse("website:news_internal")).content
    assert member.get(reverse("website:news_internal_detail", kwargs={"key": board_key})).status_code == 404
    assert board.get(reverse("website:news_internal_detail", kwargs={"key": private_key})).status_code == 404
    _, scoped = account("news-scoped", PermissionCode.CONTENT_READ_INTERNAL, scope=("content", private_key))
    assert scoped.get(reverse("website:news_internal_detail", kwargs={"key": private_key})).status_code == 200
    assert internal_url in scoped.get(reverse("accounts:home")).content
    assert b"Internes Geheimnis" in scoped.get(reverse("website:news_internal")).content
    assert scoped.get(reverse("website:news_internal_detail", kwargs={"key": board_key})).status_code == 404
    archive = reverse("website:news_archive", kwargs={"key": private_key})
    assert editor.post(archive, {"expected": private.pk, "confirm": "on", "publication_version": 1}).status_code == 403
    assert publisher.post(archive, {"expected": private.pk, "confirm": "on", "publication_version": 1}).status_code == 302
    assert member.get(reverse("website:news_internal_detail", kwargs={"key": private_key})).status_code == 404
    assert Publication.objects.filter(revision=private, action="archive").count() == 1


def test_scheduled_news_keeps_previous_publication_until_due(local_cms):
    _, client = account("news-scheduler", EDIT_CONTENT, PUBLISH_CONTENT, PermissionCode.CONTENT_READ_INTERNAL)
    key, old = create_news(client, title="Alter öffentlicher Stand", audience="public")
    assert publish(client, key, old).status_code == 302
    data = {"expected": old.pk, "title": "Geheimer Folgestand", "description": "", "body": "Text", "audience": "internal"}
    assert client.post(path("edit", key), data).status_code == 302
    new = Document.objects.get(pk=key).draft
    now = timezone.now()
    future = now + timedelta(hours=2)
    future_text = timezone.localtime(future).strftime("%Y-%m-%dT%H:%M")
    assert client.post(path("publish", key), {"expected": new.pk, "confirm": "on", "publish_at": future_text, "publication_version": 1}).status_code == 302
    doc = Document.objects.get(pk=key)
    assert doc.published_id == old.pk and doc.scheduled_id == new.pk
    url = reverse("website:news_detail", kwargs={"key": key})
    internal = reverse("website:news_internal_detail", kwargs={"key": key})
    assert "Alter öffentlicher Stand" in Client().get(url).content.decode()
    assert client.get(internal).status_code == 404
    with patch("website.news.timezone.now", return_value=future + timedelta(minutes=1)):
        assert Client().get(url).status_code == 404
        assert b"Geheimer Folgestand" in client.get(internal).content
    doc.refresh_from_db()
    assert doc.published_id == old.pk  # GET did not write state


def test_typed_news_link_disappears_when_target_is_archived(local_cms):
    _, client = account("links", EDIT_CONTENT, PUBLISH_CONTENT)
    key, target = create_news(client, title="Ziel", audience="public")
    value = rich_document({"type": "paragraph", "content": [
        {"type": "clubLink", "attrs": {"target": f"news:{key}", "label": "Weiterlesen", "button": True}},
    ]})
    data = page_data()
    data["rich"] = json.dumps(value)
    assert client.post(path("edit", "history"), data).status_code == 302
    draft = Document.objects.get(pk="history").draft
    assert publish(client, "history", draft).status_code == 302
    page = reverse("website:page", kwargs={"key": "history"})
    assert b"Link nicht verf" in Client().get(page).content
    assert publish(client, key, target).status_code == 302
    assert reverse("website:news_detail", kwargs={"key": key}).encode() in Client().get(page).content
    assert client.post(reverse("website:news_archive", kwargs={"key": key}), {"expected": target.pk, "confirm": "on", "publication_version": 1}).status_code == 302
    html = Client().get(page).content
    assert b"Link nicht verf" in html and b"Weiterlesen" not in html


def image_upload(*, mime="image/png", data=None):
    if data is None:
        buffer = BytesIO()
        metadata = PngImagePlugin.PngInfo()
        metadata.add_text("secret", "private synthetic metadata")
        with Image.new("RGBA", (30, 20), (100, 120, 40, 200)) as image:
            image.save(buffer, format="PNG", pnginfo=metadata)
        data = buffer.getvalue()
    return SimpleUploadedFile("untrusted-name.png", data, content_type=mime)


def upload_image(client, key, audience="public", image=None):
    return client.post(reverse("website:media_upload", kwargs={"key": key}), {
        "image": image or image_upload(), "alt": "Testbild", "caption": "Bildunterschrift", "audience": audience,
    }, HTTP_ACCEPT="application/json")


def media_url(name, key, asset, **kwargs):
    return reverse("website:media_" + name, kwargs={"key": key, "asset_id": asset.pk, **kwargs})


def image_node(asset):
    return {"type": "mediaImage", "attrs": {"id": str(asset.pk), "alt": "Testbild", "caption": "Bildunterschrift"}}


def test_media_private_until_revision_published_and_metadata_removed(local_cms, tmp_path):
    with override_settings(MEDIA_ROOT=tmp_path):
        _, client = account("media-editor", EDIT_CONTENT, PUBLISH_CONTENT)
        upload = upload_image(client, "history")
        assert upload.status_code == 201
        asset = MediaAsset.objects.get(pk=upload.json()["id"])
        assert asset.document_id == "history" and asset.audience == "public"
        assert not list(tmp_path.glob("**/untrusted-name.png"))
        public_url = media_url("public", "history", asset)
        assert Client().get(public_url).status_code == 404
        assert Client().get(media_url("editor", "history", asset)).status_code == 404
        editor_response = client.get(media_url("editor", "history", asset))
        assert editor_response.status_code == 200
        data = b"".join(editor_response.streaming_content)
        assert b"private synthetic metadata" not in data
        with Image.open(BytesIO(data)) as decoded:
            assert decoded.size == (30, 20)
            assert "secret" not in decoded.info
        form = page_data()
        form["rich"] = json.dumps(rich_document(image_node(asset)))
        assert client.post(path("edit", "history"), form).status_code == 302
        draft = Document.objects.get(pk="history").draft
        assert Client().get(public_url).status_code == 404
        preview_url = media_url("preview", "history", asset, revision_id=draft.pk)
        assert Client().get(preview_url).status_code == 404
        preview = client.get(preview_url)
        assert preview.status_code == 200 and "no-store" in preview["Cache-Control"]
        # Consume the test client's streaming wrapper so request_finished does not
        # close the database connection inside pytest's transaction.
        assert b"".join(preview.streaming_content).startswith(b"\x89PNG\r\n\x1a\n")
        assert publish(client, "history", draft).status_code == 302
        response = Client().get(public_url)
        assert response.status_code == 200 and response["Content-Type"] == "image/png"
        assert response["X-Content-Type-Options"] == "nosniff"
        assert b"".join(response.streaming_content).startswith(b"\x89PNG\r\n\x1a\n")
        assert client.post(path("edit", "goals"), form).context["form"].errors
        assert Client().get(media_url("public", "goals", asset)).status_code == 404
        replacement = page_data(draft.pk)
        replacement["rich"] = json.dumps(rich_document(paragraph("Ohne Bild")))
        assert client.post(path("edit", "history"), replacement).status_code == 302
        assert publish(client, "history", Document.objects.get(pk="history").draft).status_code == 302
        assert Client().get(public_url).status_code == 404


def test_media_mime_forgery_csrf_and_size_and_audience(local_cms, tmp_path):
    with override_settings(MEDIA_ROOT=tmp_path):
        _, client = account("upload-editor", EDIT_CONTENT, PUBLISH_CONTENT, PermissionCode.CONTENT_READ_INTERNAL)
        assert upload_image(Client(), "history").status_code == 403
        assert upload_image(client, "history", image=image_upload(data=b"<svg onload='x'/>")).status_code == 400
        assert upload_image(client, "history", image=image_upload(mime="image/jpeg")).status_code == 400
        assert upload_image(client, "history", audience="internal").status_code == 400
        strict = Client(enforce_csrf_checks=True)
        strict.cookies = client.cookies
        assert upload_image(strict, "history").status_code == 403
        assert upload_image(client, "history", image=image_upload(data=b"x" * (4 * 1024 * 1024 + 65537))).status_code == 413
        assert MediaAsset.objects.count() == 0
        key, draft = create_news(client, title="Internes Bild", audience="internal")
        result = upload_image(client, key, audience="internal")
        assert result.status_code == 201
        asset = MediaAsset.objects.get(pk=result.json()["id"])
        form = {"expected": draft.pk, "title": "Internes Bild", "body": "", "description": "", "audience": "public", "rich": json.dumps(rich_document(image_node(asset)))}
        assert client.post(path("edit", key), form).context["form"].errors
        form["audience"] = "internal"
        assert client.post(path("edit", key), form).status_code == 302
        assert publish(client, key, Document.objects.get(pk=key).draft).status_code == 302
        assert Client().get(media_url("public", key, asset)).status_code == 404
        assert Client().get(media_url("internal", key, asset)).status_code == 404
        _, reader = account("internal-image-reader", PermissionCode.CONTENT_READ_INTERNAL)
        response = reader.get(media_url("internal", key, asset))
        assert response.status_code == 200
        assert b"".join(response.streaming_content).startswith(b"\x89PNG\r\n\x1a\n")


def test_image_upload_without_optional_metadata(local_cms, tmp_path):
    with override_settings(MEDIA_ROOT=tmp_path):
        _, client = account("optional-image", EDIT_CONTENT, PUBLISH_CONTENT, PermissionCode.CONTENT_READ_INTERNAL)
        key, draft = create_news(client, title="Bildnachricht", audience="internal")
        response = client.post(reverse("website:media_upload", kwargs={"key": key}), {
            "image": image_upload(), "audience": "internal",
        }, HTTP_ACCEPT="application/json")
        assert response.status_code == 201
        asset = MediaAsset.objects.get(pk=response.json()["id"])
        assert asset.alt == asset.caption == ""
        node = {"type": "mediaImage", "attrs": response.json()}
        form = {"expected": draft.pk, "title": "Bildnachricht", "body": "", "description": "",
                "audience": "internal", "rich": json.dumps(rich_document(node))}
        assert client.post(path("edit", key), form).status_code == 302
        assert publish(client, key, Document.objects.get(pk=key).draft).status_code == 302
        _, reader = account("optional-reader", PermissionCode.CONTENT_READ_INTERNAL)
        detail = reader.get(reverse("website:news_internal_detail", kwargs={"key": key}))
        assert detail.status_code == 200 and b'alt=""' in detail.content
        assert Client().get(reverse("website:news_detail", kwargs={"key": key})).status_code == 404


def test_theme_image_selection_applies_directly_and_reset_preserves_identity(local_cms, tmp_path):
    with override_settings(MEDIA_ROOT=tmp_path):
        _, client = account("design-media", EDIT_THEME, PUBLISH_THEME)
        result = upload_image(client, "theme")
        assert result.status_code == 201
        asset = MediaAsset.objects.get(pk=result.json()["id"])
        url = media_url("public", "theme", asset)
        assert Client().get(url).status_code == 404
        assert client.post(reverse("website:identity"), identity_data(
            media_logo=str(asset.pk), media_favicon=str(asset.pk), media_hero=str(asset.pk),
        )).status_code == 302
        html = Client().get("/").content
        assert url.encode() in html and b"brand-logo" in html
        response = Client().get(url)
        assert response.status_code == 200
        assert b"".join(response.streaming_content).startswith(b"\\x89PNG\\r\\n\\x1a\\n")
        reset = draft_theme(client, "b", expected=Document.objects.get(pk="theme").draft_id, reset="on")
        assert publish(client, "theme", reset).status_code == 302
        preserved = Client().get(url)
        assert preserved.status_code == 200
        assert b"".join(preserved.streaming_content)
        assert client.post(reverse("website:identity"), identity_data(
            media_logo="", media_favicon="", media_hero="",
        )).status_code == 302
        assert Client().get(url).status_code == 404
        assert MediaAsset.objects.filter(pk=asset.pk).exists()


def test_valid_rich_text_survives_invalid_title_and_session_mfa(local_cms):
    user, client = account("unsaved-editor", EDIT_CONTENT)
    value = rich_document(paragraph("Ungespeicherte Änderung"))
    data = page_data()
    data.update(title="", rich=json.dumps(value))
    response = client.post(path("edit", "history"), data)
    assert response.context["form"].errors
    assert response.context["editor_initial"] == value
    data["title"] = "Korrigierter Titel"
    session = client.session
    session[mfa.MARKER] = {"user": user.pk, "epoch": user.mfa_epoch,
                           "at": int(timezone.now().timestamp()) - mfa.RECENT_SECONDS - 1}
    session.save()
    response = client.post(path("edit", "history"), data)
    assert response.status_code == 302
    assert Document.objects.get(pk="history").draft.payload["rich"] == value
    session = client.session
    marker = session[mfa.MARKER]
    marker["at"] -= 8 * 60 * 60
    session[mfa.MARKER] = marker
    session.save()
    assert client.post(path("edit", "history"), data).status_code == 403
    assert Document.objects.get(pk="history").draft.payload["rich"] == value


def test_stale_publication_cannot_reactivate_archived_news(local_cms):
    _, client = account("stale-publisher", EDIT_CONTENT, PUBLISH_CONTENT)
    key, draft = create_news(client, title="Öffentlich", audience="public")
    old_action = {"expected": draft.pk, "confirm": "on", "publication_version": 0}
    assert client.post(path("publish", key), old_action).status_code == 302
    archive = reverse("website:news_archive", kwargs={"key": key})
    assert client.post(archive, {**old_action, "publication_version": 1}).status_code == 302
    assert client.post(path("publish", key), old_action).status_code == 409
    assert Document.objects.get(pk=key).archived_at is not None


def test_editor_cannot_create_protected_news_without_read_grant(local_cms):
    _, client = account("public-only-editor", EDIT_CONTENT, PUBLISH_CONTENT)
    response = client.post(reverse("website:news_create"))
    key = response.url.rstrip("/").split("/")[-1]
    form = client.get(path("edit", key)).context["form"]
    assert dict(form.fields["audience"].choices) == {"": "Bitte Sichtbarkeit wählen", "public": "Öffentlich"}
    assert form.initial["audience"] == ""
    assert "Interne Nachrichten lesen" in form.fields["audience"].help_text
    assert "Vorstandsnachrichten lesen" in form.fields["audience"].help_text
    data = {"expected": 0, "title": "Vertraulich", "description": "", "body": "Text", "audience": "board"}
    assert client.post(path("edit", key), data).status_code == 403
    assert Document.objects.get(pk=key).draft_id is None


def test_empty_news_discard_never_deletes_saved_revision(local_cms):
    _, client = account("discard-editor", EDIT_CONTENT)
    response = client.post(reverse("website:news_create"))
    key = response.url.rstrip("/").split("/")[-1]
    assert client.post(reverse("website:news_discard", kwargs={"key": key}), {"confirm": "on"}).status_code == 302
    assert not Document.objects.filter(pk=key).exists()
    key, draft = create_news(client, title="Gespeichert", audience="public")
    assert client.post(reverse("website:news_discard", kwargs={"key": key}), {"confirm": "on"}).status_code == 409
    assert Revision.objects.filter(pk=draft.pk).exists()


def test_news_pagination_search_and_scoped_editor(local_cms):
    user, editor = account("pagination-editor", EDIT_CONTENT, PUBLISH_CONTENT)
    now = timezone.now()
    # Insert synthetic fixtures directly; do not make 26 expensive login/write sequences.
    keys = []
    for index in range(26):
        key = f"news-{index:024x}"
        document = Document.objects.create(key=key)
        revision = Revision.objects.create(document=document, author=user, payload={
            "title": f"Nachricht {index:02}", "description": "", "body": "Text", "audience": "public",
        })
        document.draft = document.published = revision
        document.save(update_fields=["draft", "published"])
        Publication.objects.create(revision=revision, actor=user, effective_at=now + timedelta(seconds=index))
        keys.append(key)
    url = reverse("website:news_list")
    first = Client().get(url)
    assert len(first.context["entries"]) == 10
    assert first.context["total_count"] == 26
    assert first.context["page_count"] == 3
    assert len(Client().get(url, {"page": 2}).context["entries"]) == 10
    last = Client().get(url, {"page": 3})
    assert len(last.context["entries"]) == 6
    assert last.context["first_result"] == 21
    assert last.context["last_result"] == 26
    assert last.context["next_url"] is None
    assert Client().get(url, {"page": 9}).status_code == 302
    assert Client().get(url, {"q": "Nachricht 00"}).context["entries"][0]["key"] == keys[0]
    admin = reverse("website:news_admin")
    assert len(editor.get(admin).context["entries"]) == 25
    assert len(editor.get(admin, {"page": 2}).context["entries"]) == 1
    _, scoped = account("pagination-scoped", EDIT_CONTENT, scope=("content", keys[0]))
    scoped_response = scoped.get(admin)
    assert [entry["document"].pk for entry in scoped_response.context["entries"]] == [keys[0]]
    assert scoped_response.context["total_count"] == 1
    assert Client().get(url, {"q": "Nachricht 00"}).context["total_count"] == 1


def test_protected_typed_link_never_resolves_publicly(local_cms):
    _, editor = account("protected-link-editor", EDIT_CONTENT, PUBLISH_CONTENT, PermissionCode.CONTENT_READ_INTERNAL)
    target_key, target = create_news(editor, title="Internes Linkziel", audience="internal")
    assert publish(editor, target_key, target).status_code == 302
    value = rich_document({"type": "paragraph", "content": [
        {"type": "clubLink", "attrs": {"target": f"news:{target_key}", "label": "Vertraulicher Link", "button": True}},
    ]})
    key, draft = create_news(editor, title="Interne Quelle", audience="internal", rich=value)
    assert publish(editor, key, draft).status_code == 302
    detail = editor.get(reverse("website:news_internal_detail", kwargs={"key": key}))
    assert reverse("website:news_internal_detail", kwargs={"key": target_key}).encode() in detail.content
    public_key, public = create_news(editor, title="Öffentliche Quelle", audience="public", rich=value)
    assert publish(editor, public_key, public).status_code == 302
    html = Client().get(reverse("website:news_detail", kwargs={"key": public_key})).content
    assert b"Vertraulicher Link" not in html and b"Link nicht verf" in html
    assert b"Internes Linkziel" not in Client().get(reverse("website:news_list")).content


def test_audience_change_copies_media_only_after_explicit_confirmation(local_cms, tmp_path):
    with override_settings(MEDIA_ROOT=tmp_path):
        _, client = account("audience-copy", EDIT_CONTENT, PUBLISH_CONTENT, PermissionCode.CONTENT_READ_INTERNAL)
        key, draft = create_news(client, title="Internes Bild", audience="internal")
        result = upload_image(client, key, audience="internal")
        assert result.status_code == 201
        asset = MediaAsset.objects.get(pk=result.json()["id"])
        form = {"expected": draft.pk, "title": "Bild", "description": "", "body": "",
                "audience": "internal", "rich": json.dumps(rich_document(image_node(asset)))}
        assert client.post(path("edit", key), form).status_code == 302
        original = Document.objects.get(pk=key).draft
        assert publish(client, key, original).status_code == 302
        form.update(expected=original.pk, audience="public")
        assert client.post(path("edit", key), form).context["form"].errors
        form["rebind_media"] = "on"
        assert client.post(path("edit", key), form).status_code == 302
        copied = Document.objects.get(pk=key).draft
        copied_id = copied.payload["rich"]["content"][0]["attrs"]["id"]
        assert copied_id != str(asset.pk)
        clone = MediaAsset.objects.get(pk=copied_id)
        assert clone.audience == "public"
        assert original.payload["rich"]["content"][0]["attrs"]["id"] == str(asset.pk)
        assert Client().get(media_url("public", key, clone)).status_code == 404
        assert publish(client, key, copied).status_code == 302
        response = Client().get(media_url("public", key, clone))
        assert response.status_code == 200
        assert b"".join(response.streaming_content).startswith(b"\x89PNG\r\n\x1a\n")
        assert Client().get(media_url("public", key, asset)).status_code == 404


def test_archive_releases_active_news_capacity_without_deleting_history(local_cms):
    _, client = account("capacity-editor", EDIT_CONTENT, PUBLISH_CONTENT)
    key, draft = create_news(client, title="Öffentlich", audience="public")
    assert publish(client, key, draft).status_code == 302
    with patch("website.cms.NEWS_LIMIT", 1):
        assert client.post(reverse("website:news_create")).status_code == 409
        archive = reverse("website:news_archive", kwargs={"key": key})
        assert client.post(archive, {"expected": draft.pk, "publication_version": 1, "confirm": "on"}).status_code == 302
        assert client.post(reverse("website:news_create")).status_code == 302
        assert Revision.objects.filter(pk=draft.pk).exists()
        assert publish(client, key, draft).status_code == 409


def test_media_audit_and_publication_reject_missing_file(local_cms, tmp_path, capsys):
    with override_settings(MEDIA_ROOT=tmp_path):
        _, client = account("audit-media", EDIT_CONTENT, PUBLISH_CONTENT)
        upload = upload_image(client, "history")
        assert upload.status_code == 201
        asset = MediaAsset.objects.get(pk=upload.json()["id"])
        form = page_data()
        form["rich"] = json.dumps(rich_document(image_node(asset)))
        assert client.post(path("edit", "history"), form).status_code == 302
        call_command("audit_cms_media", check=True)
        assert "missing: 0" in capsys.readouterr().out
        (tmp_path / "cms" / f"{asset.pk.hex}.{asset.suffix}").unlink()
        with pytest.raises(CommandError):
            call_command("audit_cms_media", check=True)
        assert MediaAsset.objects.filter(pk=asset.pk).exists()
        assert publish(client, "history", Document.objects.get(pk="history").draft).status_code == 409


def test_portal_navigation_consistent_and_permission_filtered(local_cms):
    user, both = account("both-navigation", EDIT_THEME)
    authority = RoleAdministration.objects.create(user=user, can_manage=True)
    _, cms_only = account("cms-navigation", EDIT_THEME)
    roles_user, roles_only = account("role-navigation")
    RoleAdministration.objects.create(user=roles_user, can_assign=True)
    _, ordinary = account("ordinary-navigation")
    role_url = reverse("accounts:role_admin")
    cms_url = reverse("website:cms")
    theme_url = path("edit")
    home_url = reverse("accounts:home")

    def assert_navigation(client, urls, *, roles, website):
        for url in urls:
            response = client.get(url)
            assert response.status_code == 200
            nav = response.content.decode().split('<nav class="nav" aria-label="Kontonavigation">', 1)[1].split("</nav>", 1)[0]
            assert (f'href="{role_url}"' in nav) == roles
            assert (f'href="{theme_url}"' in nav) == website
            assert f'href="{cms_url}"' not in nav
            assert nav.count('aria-current="page"') == 1

    assert_navigation(both, (home_url, role_url, theme_url), roles=True, website=True)
    assert_navigation(cms_only, (home_url, theme_url), roles=False, website=True)
    assert_navigation(roles_only, (home_url, role_url), roles=True, website=False)
    assert_navigation(ordinary, (home_url,), roles=False, website=False)
    assert cms_only.get(role_url).status_code == 403
    assert cms_only.get(cms_url).url == theme_url
    assert ordinary.get(theme_url).status_code == 403
    assert roles_only.get(cms_url).status_code == 403
    authority.revoked_at = timezone.now()
    authority.save(update_fields=["revoked_at"])
    assert_navigation(both, (home_url, theme_url), roles=False, website=True)
    assert both.get(role_url).status_code == 403


def test_news_audience_choices_and_full_width_detail(local_cms):
    _, editor = account("full-width-editor", EDIT_CONTENT, PUBLISH_CONTENT,
                        PermissionCode.CONTENT_READ_INTERNAL, PermissionCode.CONTENT_READ_BOARD)
    key, draft = create_news(editor, title="Breite Nachricht", audience="public")
    form = editor.get(path("edit", key)).context["form"]
    assert set(dict(form.fields["audience"].choices)) == {"", "public", "internal", "board"}
    assert "Fehlende Rechte" not in form.fields["audience"].help_text
    assert publish(editor, key, draft).status_code == 302
    response = Client().get(reverse("website:news_detail", kwargs={"key": key}))
    assert b'class="card content-detail"' in response.content
    assert b'class="card readable"' not in response.content


def test_home_news_features_two_latest_and_archive_is_single_column(local_cms, tmp_path):
    with override_settings(MEDIA_ROOT=tmp_path):
        _, editor = account("news-layout", EDIT_CONTENT, PUBLISH_CONTENT,
                            PermissionCode.CONTENT_READ_INTERNAL, PermissionCode.CONTENT_READ_BOARD)
        older_key, older = create_news(editor, title="Ältere Meldung", audience="public")
        older_upload = upload_image(editor, older_key)
        assert older_upload.status_code == 201
        older_asset = MediaAsset.objects.get(pk=older_upload.json()["id"])
        older_data = {"expected": older.pk, "title": "Ältere Meldung", "description": "Zusammenfassung",
                      "body": "", "audience": "public",
                      "rich": json.dumps(rich_document(paragraph("Älterer Text"), image_node(older_asset)))}
        assert editor.post(path("edit", older_key), older_data).status_code == 302
        older = Document.objects.get(pk=older_key).draft
        assert publish(editor, older_key, older).status_code == 302
        second_key, second = create_news(editor, title="Zweite Meldung", audience="public")
        assert publish(editor, second_key, second).status_code == 302
        first_key, first = create_news(editor, title="Neueste Meldung", audience="public")
        upload = upload_image(editor, first_key)
        assert upload.status_code == 201
        asset = MediaAsset.objects.get(pk=upload.json()["id"])
        data = {"expected": first.pk, "title": "Neueste Meldung", "description": "", "body": "",
                "audience": "public", "rich": json.dumps(rich_document(paragraph("Automatischer Textauszug"), image_node(asset)))}
        assert editor.post(path("edit", first_key), data).status_code == 302
        first = Document.objects.get(pk=first_key).draft
        assert publish(editor, first_key, first).status_code == 302
        private_key, private = create_news(editor, title="Vertraulicher Titel", audience="internal")
        assert publish(editor, private_key, private).status_code == 302
        response = Client().get(reverse("website:home"))
        entries = response.context["public_news"]
        assert [entry["key"] for entry in entries] == [first_key, second_key, older_key]
        assert entries[0]["excerpt"] == "Automatischer Textauszug"
        assert entries[0]["image"]["url"] == media_url("public", first_key, asset)
        assert "image" not in entries[1]
        html = response.content.decode()
        assert html.count('<article class="card news-teaser news-teaser-featured') == 2
        assert "Weitere Nachrichten" in html
        older_html = html.split('<div class="news-list">', 1)[1]
        assert f'src="{media_url("public", older_key, older_asset)}"' in older_html
        assert "news-teaser-with-image" in older_html
        older_article = older_html.split("<article", 1)[1].split("</article>", 1)[0]
        assert "<h2>" in older_article
        assert "Vertraulicher Titel" not in html
        archive = Client().get(reverse("website:news_list"))
        assert b'class="news-list"' in archive.content
        assert older_article in archive.content.decode()
        assert [entry["key"] for entry in archive.context["entries"]] == [first_key, second_key, older_key]
        protected = editor.get(reverse("website:news_internal"))
        assert b'class="news-list"' in protected.content
        assert [entry["key"] for entry in protected.context["entries"]] == [private_key]


def test_image_upload_and_selected_image_controls_are_separate(local_cms):
    _, editor = account("image-controls", EDIT_CONTENT)
    response = editor.get(path("edit", "history"))
    assert response.status_code == 200
    html = response.content.decode()
    upload = html.split('<details class="editor-tools" data-image-upload>', 1)[1].split(
        '<section class="editor-tools editor-selected-image"', 1,
    )[0]
    assert 'data-command="upload" disabled' in upload
    assert 'data-upload-options' in upload
    assert 'data-command="imageText"' not in upload
    assert 'data-selected-image hidden' in html
    assert 'data-command="imageText"' in html


def test_home_membership_link_is_in_contact_section_only(local_cms):
    _, editor = account("join-home", EDIT_CONTENT, PUBLISH_CONTENT)
    assert editor.post(path("edit", "join"), {**page_data(body="Informationen zur Mitgliedschaft"),
                                              "title": "Mitglied werden"}).status_code == 302
    draft = Document.objects.get(pk="join").draft
    url = reverse("website:page", kwargs={"key": "join"})
    before = Client().get(reverse("website:home")).content.decode()
    assert f'href="{url}"' not in before
    assert publish(editor, "join", draft).status_code == 302
    html = Client().get(reverse("website:home")).content.decode()
    assert html.count(f'href="{url}"') == 1
    about = html.split('id="about"', 1)[1].split("</section>", 1)[0]
    contact = html.split('id="contact"', 1)[1].split("</section>", 1)[0]
    assert f'href="{url}"' not in about
    assert f'href="{url}"' in contact
    assert "Informationen zur Mitgliedschaft folgen" not in contact


def test_internal_news_creation_shortcut_and_private_counts(local_cms):
    _, editor = account("internal-shortcut", EDIT_CONTENT, PUBLISH_CONTENT,
                        PermissionCode.CONTENT_READ_INTERNAL, PermissionCode.CONTENT_READ_BOARD)
    _, reader = account("internal-shortcut-reader", PermissionCode.CONTENT_READ_INTERNAL)
    _, public_editor = account("internal-shortcut-public", EDIT_CONTENT)
    internal_url = reverse("website:news_internal")
    create_url = reverse("website:news_create")
    assert b"Interne Nachricht verfassen" in editor.get(internal_url).content
    assert b"Interne Nachricht verfassen" not in reader.get(internal_url).content
    assert reader.post(create_url, {"audience": "internal"}).status_code == 403
    assert public_editor.post(create_url, {"audience": "internal"}).status_code == 403
    response = editor.post(create_url, {"audience": "internal"})
    assert response.status_code == 302
    assert editor.get(response.url).context["form"].initial["audience"] == "internal"
    key, draft = create_news(editor, title="Intern", audience="internal")
    assert publish(editor, key, draft).status_code == 302
    key, draft = create_news(editor, title="Vorstand", audience="board")
    assert publish(editor, key, draft).status_code == 302
    assert reader.get(internal_url).context["total_count"] == 1
    assert editor.get(internal_url).context["total_count"] == 2
    assert Client().get(reverse("website:news_list")).context["total_count"] == 0
    assert Client().get(reverse("website:home")).context["public_news_total"] == 0


def test_legacy_portal_override_survives_public_theme_save_and_reset(local_cms):
    _, editor = account("legacy-portal-theme", EDIT_THEME)
    request = editor.get(path("edit")).wsgi_request
    legacy = cms.save_draft(request, "theme", {
        **cms.DEFAULT_THEME, "overrides": {"portal_nav": "top"},
    }, 0)
    changed = draft_theme(editor, "b", legacy.pk, portal_nav="sidebar")
    assert changed.payload["overrides"]["portal_nav"] == "top"
    reset = draft_theme(editor, "a", changed.pk, reset="on")
    assert reset.payload["overrides"]["portal_nav"] == "top"


def test_portal_navigation_adapter_and_dashboard_use_authorized_data(local_cms):
    from website import portal

    _, ordinary = account("adapter-ordinary")
    _, editor = account("adapter-editor", EDIT_CONTENT)

    def authorized(request):
        return cms.authorized(request, "history")

    def section(request):
        if not authorized(request):
            return None
        return portal.DashboardSection(
            "Synthetischer Handlungsbedarf",
            (portal.DashboardItem("Synthetischer Eintrag", path("edit", "history"),
                                  status="Überfällig", priority=1),),
            "Keine offenen Aufgaben", priority=1,
        )

    with patch.dict(portal.NAVIGATION), patch.dict(portal.DASHBOARD):
        portal.register_navigation(portal.NavigationAdapter(
            "test-module", "club", "website:cms_edit", "Synthetisches Modul",
            authorized, lambda match: False, (("key", "history"),),
        ))
        portal.register_dashboard("test-module", section)
        denied = ordinary.get(reverse("accounts:home")).content.decode()
        allowed = editor.get(reverse("accounts:home")).content.decode()
        assert "Vereinsverwaltung" not in denied
        assert "Synthetischer Eintrag" not in denied
        assert "Vereinsverwaltung" in allowed
        assert "Synthetisches Modul" in allowed
        assert "Synthetischer Eintrag" in allowed
        assert allowed.index("Synthetischer Handlungsbedarf") < allowed.index("Öffentliche Nachrichten")


def test_theme_color_controls_preserve_inherited_values_and_validation(local_cms):
    from html.parser import HTMLParser

    from website.theme import COLOR_FIELDS, PRESETS

    class ColorInputs(HTMLParser):
        def __init__(self):
            super().__init__()
            self.inputs = []

        def handle_starttag(self, tag, attrs):
            if tag == "input":
                self.inputs.append(dict(attrs))

    _, editor = account("color-picker", EDIT_THEME)
    response = editor.get(path("edit"))
    assert response.status_code == 200
    assert b"/website/theme-colors.js" in response.content
    parser = ColorInputs()
    parser.feed(response.content.decode())
    fields = {attrs["name"]: attrs for attrs in parser.inputs if "data-theme-color" in attrs}
    pickers = [attrs for attrs in parser.inputs if attrs.get("type") == "color"]
    assert set(fields) == set(COLOR_FIELDS)
    assert len(pickers) == len(COLOR_FIELDS)
    assert all("name" not in picker and "aria-label" in picker for picker in pickers)
    for name, attrs in fields.items():
        assert attrs.get("value", "") == ""
        for key, preset in PRESETS.items():
            assert attrs[f"data-preset-{key}"] == getattr(preset, name)

    first = draft_theme(editor, "b", focus=PRESETS["b"].focus)
    assert first.payload["overrides"] == {"focus": PRESETS["b"].focus}
    second = draft_theme(editor, "c", first.pk, focus="")
    assert second.payload["overrides"] == {}
    invalid = editor.post(path("edit"), theme_data("c", second.pk, ink="#ffffff"))
    assert invalid.status_code == 200 and invalid.context["form"].errors
    assert Document.objects.get(pk="theme").draft_id == second.pk
    assert invalid.context["form"]["paper"].field.widget.attrs["placeholder"] == PRESETS["c"].paper


def test_theme_upload_before_first_draft_and_visible_library(local_cms, tmp_path):
    with override_settings(MEDIA_ROOT=tmp_path):
        _, editor = account("theme-upload", EDIT_THEME, PUBLISH_THEME)
        Document.objects.filter(pk="theme", draft__isnull=True, published__isnull=True).delete()
        assert not Document.objects.filter(pk="theme").exists()
        response = editor.post(reverse("website:media_upload", kwargs={"key": "theme"}), {
            "image": image_upload(), "alt": "Test Vereinslogo", "caption": "", "audience": "public",
        }, follow=True)
        assert response.status_code == 200
        assert "Bild erfolgreich hochgeladen" in response.content.decode()
        asset = MediaAsset.objects.get(document_id="theme")
        assert asset.alt == "Test Vereinslogo"
        assert not Document.objects.get(pk="theme").draft_id
        private_url = media_url("editor", "theme", asset)
        assert private_url.encode() in response.content
        assert b"Aktuell nicht verwendet" in response.content
        assert Client().get(private_url).status_code == 404
        assert Client().get(media_url("public", "theme", asset)).status_code == 404
        preview = editor.get(private_url)
        assert preview.status_code == 200
        assert b"".join(preview.streaming_content).startswith(b"\x89PNG\r\n\x1a\n")
        assert editor.post(reverse("website:identity"), identity_data(media_logo=str(asset.pk))).status_code == 302
        page = editor.get(reverse("website:identity")).content.decode()
        assert "Veröffentlicht: Logo" in page
        assert f'class="theme-selected-image" src="{private_url}"' in page
        live = Client().get(media_url("public", "theme", asset))
        assert live.status_code == 200
        assert b"".join(live.streaming_content)


def test_separate_theme_uploads_assign_only_requested_slot(local_cms, tmp_path):
    with override_settings(MEDIA_ROOT=tmp_path):
        _, editor = account("slot-editor", EDIT_THEME, PUBLISH_THEME)
        identity_url = reverse("website:identity")
        assert editor.post(identity_url, identity_data(name="Unveränderter Vereinsname")).status_code == 302
        first = Document.objects.get(pk="theme").draft
        pending = draft_theme(editor, "b", first.pk)
        url = reverse("website:media_upload", kwargs={"key": "theme"})
        assigned = {}
        for slot in ("logo", "favicon", "hero"):
            doc = Document.objects.get(pk="theme")
            response = editor.post(url, {
                "image": image_upload(), "audience": "public", "alt": slot,
                "theme_slot": slot, "expected_revision": doc.draft_id,
                "publication_version": doc.publication_version,
            }, follow=True)
            assert response.status_code == 200
            assert "direkt auf der öffentlichen Webseite übernommen" in response.content.decode()
            doc.refresh_from_db()
            assigned[slot] = str(MediaAsset.objects.get(document=doc, alt=slot).pk)
            assert doc.draft.payload["media"] == assigned == doc.published.payload["media"]
            assert doc.draft.payload["name"] == "Unveränderter Vereinsname"
            assert doc.draft.payload["preset"] == "b"
            assert doc.draft.payload["overrides"] == pending.payload["overrides"]
            assert doc.published.payload["preset"] == "a"
            live = Client().get(reverse("website:media_public", kwargs={
                "key": "theme", "asset_id": assigned[slot],
            }))
            assert live.status_code == 200
            assert b"".join(live.streaming_content)

        before = set(tmp_path.rglob("*.png"))
        doc = Document.objects.get(pk="theme")
        expected = doc.draft_id
        version = doc.publication_version
        assert editor.post(url, {
            "image": image_upload(), "audience": "public", "theme_slot": "logo",
            "expected_revision": first.pk, "publication_version": version,
        }).status_code == 400
        assert editor.post(url, {
            "image": image_upload(), "audience": "public", "theme_slot": "logo",
            "expected_revision": expected, "publication_version": version - 1,
        }).status_code == 400
        assert set(tmp_path.rglob("*.png")) == before
        with patch("website.club_identity.save", side_effect=ValueError("test rollback")):
            with pytest.raises(ValueError):
                editor.post(url, {
                    "image": image_upload(), "audience": "public", "theme_slot": "logo",
                    "expected_revision": expected, "publication_version": version,
                })
        assert set(tmp_path.rglob("*.png")) == before
        assert MediaAsset.objects.filter(document_id="theme").count() == 3
        assert Document.objects.get(pk="theme").draft_id == expected
        for client in (Client(), account("upload-edit-only", EDIT_THEME)[1]):
            assert client.post(url, {
                "image": image_upload(), "audience": "public", "theme_slot": "logo",
                "expected_revision": expected, "publication_version": version,
            }).status_code == 403
        assert editor.post(url, {
            "image": image_upload(), "audience": "public", "theme_slot": "invalid",
            "expected_revision": expected, "publication_version": version,
        }).status_code == 400
        page = editor.get(identity_url).content.decode()
        for slot in assigned:
            assert f'form="upload-{slot}" name="image"' in page
            assert f'id="upload-{slot}"' in page


def test_theme_upload_limit_and_browser_optimization_feedback(local_cms, tmp_path):
    with override_settings(MEDIA_ROOT=tmp_path):
        _, editor = account("optimized-theme", EDIT_THEME, PUBLISH_THEME)
        url = reverse("website:media_upload", kwargs={"key": "theme"})
        too_large = editor.post(url, {
            "image": image_upload(data=b"x" * (4 * 1024 * 1024 + 65537)),
            "audience": "public", "theme_slot": "logo", "expected_revision": 0, "publication_version": 0,
        })
        assert too_large.status_code == 413
        assert "Bild konnte nicht hochgeladen werden" in too_large.content.decode()
        assert reverse("website:identity").encode() in too_large.content
        assert MediaAsset.objects.count() == 0
        # The browser flag is only feedback; normal server validation still applies.
        response = editor.post(url, {
            "image": image_upload(), "audience": "public", "theme_slot": "logo",
            "expected_revision": 0, "publication_version": 0, "browser_optimized": "on",
        }, follow=True)
        assert response.status_code == 200
        assert "automatisch verkleinert bzw. komprimiert" in response.content.decode()
        assert "30 × 20 Pixel" in response.content.decode()
        assert MediaAsset.objects.count() == 1
        doc = Document.objects.get(pk="theme")
        assert doc.published_id == doc.draft_id
        invalid = editor.post(url, {
            "image": image_upload(data=b"invalid"), "audience": "public",
            "theme_slot": "logo", "expected_revision": doc.draft_id, "publication_version": doc.publication_version, "browser_optimized": "on",
        })
        assert invalid.status_code == 400
        assert MediaAsset.objects.count() == 1


def test_identity_direct_save_preserves_pending_design_and_legacy_draft(local_cms):
    _, editor = account("identity-owner", EDIT_THEME, PUBLISH_THEME)
    url = reverse("website:identity")
    for client in (Client(), account("identity-edit", EDIT_THEME)[1],
                   account("identity-publish", PUBLISH_THEME)[1],
                   account("identity-no-mfa", EDIT_THEME, PUBLISH_THEME, verified=False)[1]):
        assert client.get(url).status_code == 403
        assert client.post(url, identity_data(name="Nicht erlaubt")).status_code == 403
    pending = draft_theme(editor, "c")
    # Simulate a historic combined draft from before the UI split.
    legacy = Revision.objects.create(document=pending.document, author=pending.author, payload={
        **pending.payload, "name": "Alter Entwurf",
    })
    Document.objects.filter(pk="theme").update(draft=legacy)
    assert editor.get(url).context["pending_identity"]
    assert publish(editor, "theme", legacy).status_code == 302
    assert Client().get("/").context["site_name"] == cms.DEFAULT_IDENTITY["name"]
    assert Document.objects.get(pk="theme").draft_id == legacy.pk

    doc = Document.objects.get(pk="theme")
    draft_theme(editor, "b", doc.draft_id)
    stale = identity_data(name="Veraltet")
    assert editor.post(url, identity_data(name="Aktueller Verein", tagline="Aktuell")).status_code == 302
    doc.refresh_from_db()
    assert Client().get("/").context["site_name"] == "Aktueller Verein"
    assert Client().get("/").context["site_theme"].preset == "c"
    assert doc.draft.payload["preset"] == "b"
    assert doc.published.payload["name"] == doc.draft.payload["name"] == "Aktueller Verein"
    assert editor.post(url, stale).context["form"].errors
    assert publish(editor, "theme", doc.draft).status_code == 302
    assert Client().get("/").context["site_name"] == "Aktueller Verein"
    assert Client().get("/").context["site_theme"].preset == "b"
    doc.refresh_from_db()
    assert editor.post(path("restore"), {"expected": doc.draft_id, "revision": legacy.pk}).status_code == 302
    doc.refresh_from_db()
    assert publish(editor, "theme", doc.draft).status_code == 302
    assert Client().get("/").context["site_name"] == "Aktueller Verein"
    assert Publication.objects.filter(revision__document_id="theme").count() == 4
    identity_html = editor.get(url).content.decode()
    theme_html = editor.get(path("edit")).content.decode()
    assert "Speichern und direkt übernehmen" in identity_html
    assert 'name="preset"' not in identity_html
    assert 'name="media_logo"' not in theme_html
    assert 'name="name"' not in theme_html
    assert 'name="preset"' in theme_html
    assert 'href="' + url + '"' in theme_html
    assert 'aria-current="page"' in identity_html
    strict = Client(enforce_csrf_checks=True)
    strict.cookies = editor.cookies
    assert strict.post(url, identity_data()).status_code == 403


def test_theme_publication_action_is_above_editor(local_cms):
    _, editor = account("theme-publish-position", EDIT_THEME, PUBLISH_THEME)
    page = editor.get(path("edit")).content.decode()
    assert page.index('id="publication-status"') < page.index('<form class="card cms-editor"')
    assert '<button type="button" disabled>Veröffentlichen</button>' in page
    assert f'action="{path("publish")}"' not in page
    draft = draft_theme(editor, "b")
    page = editor.get(path("edit")).content.decode()
    action = f'action="{path("publish")}"'
    assert page.count(action) == 1
    status_start = page.index('id="publication-status"')
    assert status_start < page.index(action) < page.index("</section>", status_start)
    assert page.index(action) < page.index('<form class="card cms-editor"')
    assert 'name="confirm" required' in page
    assert publish(editor, "theme", draft).status_code == 302
    page = editor.get(path("edit")).content.decode()
    assert '<button type="button" disabled>Veröffentlichen</button>' in page
    assert action not in page
    _, edit_only = account("theme-edit-position", EDIT_THEME)
    assert '<button type="button" disabled>Veröffentlichen</button>' not in edit_only.get(path("edit")).content.decode()


def test_delete_inactive_theme_images_preserves_design_history(local_cms, tmp_path, django_capture_on_commit_callbacks):
    from website import media

    with override_settings(MEDIA_ROOT=tmp_path):
        _, editor = account("delete-media", EDIT_THEME, PUBLISH_THEME)
        unused = MediaAsset.objects.get(pk=upload_image(editor, "theme").json()["id"])
        used = MediaAsset.objects.get(pk=upload_image(editor, "theme").json()["id"])
        other = account("delete-other", EDIT_CONTENT)[1]
        foreign = MediaAsset.objects.get(pk=upload_image(other, "history").json()["id"])
        identity_url = reverse("website:identity")
        def delete_url(asset):
            return reverse("website:theme_asset_delete", args=[asset.pk])

        assert editor.post(identity_url, identity_data(media_logo=str(used.pk))).status_code == 302
        revision = Document.objects.get(pk="theme").published
        active = MediaAsset.objects.get(pk=upload_image(editor, "theme").json()["id"])
        assert editor.post(identity_url, identity_data(media_logo=str(active.pk), name="Aktueller Verein")).status_code == 302
        doc = Document.objects.get(pk="theme")
        draft_id, published_id, version = doc.draft_id, doc.published_id, doc.publication_version

        # A historic, never-public draft no longer protects its image.
        old_draft_asset = MediaAsset.objects.get(pk=upload_image(editor, "theme").json()["id"])
        Revision.objects.create(document=doc, author=revision.author, payload={
            **revision.payload, "media": {"hero": str(old_draft_asset.pk)},
        })
        page = editor.get(identity_url).content.decode()
        assert delete_url(unused) in page
        assert delete_url(used) in page
        assert delete_url(old_draft_asset) in page
        assert delete_url(active) not in page
        assert "Aktuell nicht verwendet" in page
        assert editor.get(delete_url(unused)).status_code == 405
        assert editor.post(delete_url(unused)).status_code == 403
        for client in (Client(), account("delete-edit-only", EDIT_THEME)[1],
                       account("delete-publish-only", PUBLISH_THEME)[1],
                       account("delete-no-mfa", EDIT_THEME, PUBLISH_THEME, verified=False)[1]):
            assert client.post(delete_url(unused), {"confirm": "on"}).status_code == 403
        strict = Client(enforce_csrf_checks=True)
        strict.cookies = editor.cookies
        assert strict.post(delete_url(unused), {"confirm": "on"}).status_code == 403
        assert editor.post(delete_url(foreign), {"confirm": "on"}).status_code == 404
        assert editor.post(delete_url(active), {"confirm": "on"}).status_code == 409
        assert media.storage().exists(media.storage_name(active))
        filename = media.storage_name(unused)
        assert media.storage().exists(filename)
        with django_capture_on_commit_callbacks(execute=True) as callbacks:
            response = editor.post(delete_url(unused), {"confirm": "on"})
        assert response.status_code == 302
        assert response.url == identity_url + "#vereinsbilder"
        assert len(callbacks) == 1
        assert not MediaAsset.objects.filter(pk=unused.pk).exists()
        assert not media.storage().exists(filename)
        assert editor.get(media_url("editor", "theme", unused)).status_code == 404
        assert editor.post(delete_url(unused), {"confirm": "on"}).status_code == 404
        doc.refresh_from_db()
        assert (doc.draft_id, doc.published_id, doc.publication_version) == (draft_id, published_id, version)
        assert Revision.objects.filter(pk=revision.pk).exists()
        for inactive in (used, old_draft_asset):
            with django_capture_on_commit_callbacks(execute=True):
                assert editor.post(delete_url(inactive), {"confirm": "on"}).status_code == 302
            assert not MediaAsset.objects.filter(pk=inactive.pk).exists()
            assert not media.storage().exists(media.storage_name(inactive))
        assert Revision.objects.get(pk=revision.pk).payload["media"]["logo"] == str(used.pk)
        preview = editor.get(path("preview", revision_id=revision.pk, layout="public"))
        assert preview.status_code == 200
        assert preview.context["site_name"] == "Aktueller Verein"
        active_url = reverse("website:media_preview", kwargs={
            "key": "theme", "revision_id": revision.pk, "asset_id": active.pk,
        })
        assert preview.context["theme_media"]["logo"]["url"] == active_url
        assert editor.get(reverse("website:media_preview", kwargs={
            "key": "theme", "revision_id": revision.pk, "asset_id": used.pk,
        })).status_code == 404
        image = editor.get(active_url)
        assert image.status_code == 200
        assert b"".join(image.streaming_content)
        call_command("audit_cms_media", check=True)
        assert editor.post(path("restore"), {"expected": draft_id, "revision": revision.pk}).status_code == 302
        restored = Document.objects.get(pk="theme").draft
        assert restored.payload["media"]["logo"] == str(active.pk)
        # Only the historical identity differed; there is no design change to publish.
        assert publish(editor, "theme", restored).status_code == 409


def test_delete_legacy_pending_identity_image_preserves_other_draft_values(local_cms, tmp_path, django_capture_on_commit_callbacks):
    with override_settings(MEDIA_ROOT=tmp_path):
        _, editor = account("legacy-delete", EDIT_THEME, PUBLISH_THEME)
        active = MediaAsset.objects.get(pk=upload_image(editor, "theme").json()["id"])
        obsolete = MediaAsset.objects.get(pk=upload_image(editor, "theme").json()["id"])
        assert editor.post(reverse("website:identity"), identity_data(media_logo=str(active.pk))).status_code == 302
        doc = Document.objects.get(pk="theme")
        live_id = doc.published_id
        pending = draft_theme(editor, "b", doc.draft_id)
        legacy = Revision.objects.create(document=doc, author=pending.author, payload={
            **pending.payload, "name": "Alter Vereinsname", "media": {"logo": str(obsolete.pk)},
        })
        Document.objects.filter(pk="theme").update(draft=legacy)
        with django_capture_on_commit_callbacks(execute=True):
            assert editor.post(reverse("website:theme_asset_delete", args=[obsolete.pk]), {"confirm": "on"}).status_code == 302
        doc.refresh_from_db()
        assert doc.published_id == live_id
        assert doc.draft_id != legacy.pk
        assert doc.draft.payload["preset"] == "b"
        assert doc.draft.payload["name"] == "Alter Vereinsname"
        assert doc.draft.payload["media"]["logo"] == str(active.pk)
        assert Revision.objects.get(pk=legacy.pk).payload["media"]["logo"] == str(obsolete.pk)
        assert editor.post(reverse("website:identity"), identity_data(expected=legacy.pk)).context["form"].errors
        call_command("audit_cms_media", check=True)



def test_news_status_badges_distinguish_live_scheduled_and_draft(local_cms):
    _, editor = account("status-editor", EDIT_CONTENT, PUBLISH_CONTENT,
                        PermissionCode.CONTENT_READ_INTERNAL, PermissionCode.CONTENT_READ_BOARD)
    key, old = create_news(editor, title="Statusbeispiel", audience="public")
    assert publish(editor, key, old).status_code == 302
    assert editor.post(path("edit", key), {
        "expected": old.pk, "title": "Geplante interne Fassung", "description": "",
        "body": "Text", "audience": "internal",
    }).status_code == 302
    doc = Document.objects.get(pk=key)
    future = timezone.localtime(timezone.now() + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M")
    assert editor.post(path("publish", key), {
        "expected": doc.draft_id, "confirm": "on", "publish_at": future,
        "publication_version": doc.publication_version,
    }).status_code == 302
    doc.refresh_from_db()
    assert editor.post(path("edit", key), {
        "expected": doc.draft_id, "title": "Neuer Vorstandsentwurf", "description": "",
        "body": "Text", "audience": "board",
    }).status_code == 302
    response = editor.get(reverse("website:news_admin"))
    assert response.status_code == 200
    entry = response.context["entries"][0]
    assert entry["live_audience"] == "public"
    assert entry["planned_audience"] == "internal"
    assert entry["draft_audience"] == "board"
    assert entry["has_new_draft"]
    for status in ("published", "public", "scheduled", "internal", "changed", "board"):
        assert f'data-status="{status}"'.encode() in response.content
    assert "Mitglieder (intern)" in response.content.decode()
    assert "Nur Vorstand" in response.content.decode()


def test_news_editor_status_badges_follow_saved_revisions(local_cms):
    _, editor = account("editor-status-detail", EDIT_CONTENT, PUBLISH_CONTENT,
                        PermissionCode.CONTENT_READ_INTERNAL, PermissionCode.CONTENT_READ_BOARD)
    key, old = create_news(editor, title="Status im Editor", audience="public")
    url = path("edit", key)
    response = editor.get(url)
    assert response.context["draft_status"] == "draft"
    assert b'data-status="unpublished"' in response.content
    assert b'data-status="public"' in response.content
    assert publish(editor, key, old).status_code == 302
    response = editor.get(url)
    assert response.context["draft_status"] == "published"
    assert b'data-status="published"' in response.content
    assert editor.post(url, {
        "expected": old.pk, "title": "Interne Fassung", "description": "",
        "body": "Text", "audience": "internal",
    }).status_code == 302
    doc = Document.objects.get(pk=key)
    response = editor.get(url)
    assert response.context["draft_status"] == "changed"
    for status in ("changed", "internal", "published", "public"):
        assert f'data-status="{status}"'.encode() in response.content
    future = timezone.localtime(timezone.now() + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M")
    assert editor.post(path("publish", key), {
        "expected": doc.draft_id, "confirm": "on", "publish_at": future,
        "publication_version": doc.publication_version,
    }).status_code == 302
    response = editor.get(url)
    assert response.context["draft_status"] == "scheduled"
    assert response.context["planned_revision"].payload["audience"] == "internal"
    assert response.context["effective_revision"].payload["audience"] == "public"
    assert b'data-status="scheduled"' in response.content
    doc.refresh_from_db()
    with patch("website.cms_views.timezone.now", return_value=doc.scheduled_for + timedelta(minutes=1)):
        response = editor.get(url)
        assert response.context["draft_status"] == "published"
        assert response.context["effective_revision"].payload["audience"] == "internal"
        assert response.context["planned_revision"] is None
        assert b'data-status="scheduled"' not in response.content
    assert editor.post(reverse("website:news_archive", kwargs={"key": key}), {
        "expected": doc.draft_id, "confirm": "on", "publication_version": doc.publication_version,
    }).status_code == 302
    response = editor.get(url)
    assert b'data-status="archived"' in response.content
    assert b'data-status="published"' not in response.content
    assert "für keine Zielgruppe veröffentlicht" in response.content.decode()


def test_editor_paragraphs_override_form_grid_layout(local_cms):
    _, editor = account("inline-format-editor", EDIT_CONTENT)
    key, _ = create_news(editor, title="Inline-Formatierung", audience="public")
    response = editor.get(path("edit", key))
    assert response.status_code == 200
    assert b"form p:not(.editor-surface p) { display:grid; gap:.4rem; }" in response.content
    assert b"data-editor-surface" in response.content


def test_editor_icon_toolbar_directly_precedes_writing_surface(local_cms):
    _, editor = account("editor-toolbar", EDIT_CONTENT)
    key, _ = create_news(editor, title="Werkzeugleiste", audience="public")
    response = editor.get(path("edit", key))
    assert response.status_code == 200
    html = response.content.decode()
    start = html.index('class="editor-toolbar editor-toolbar-main')
    end = html.index('data-editor-surface', start)
    toolbar = html[start:end]
    for command in ("paragraph", "h2", "h3", "bold", "italic", "underline",
                    "bulletList", "orderedList", "blockquote", "undo", "redo"):
        assert f'data-command="{command}"' in toolbar
    assert 'aria-label="Fett"' in toolbar
    assert 'title="Fett"' in toolbar
    assert 'data-portal-icon="bold"' in toolbar
    assert 'data-table-menu' in toolbar
    for command in ("table", "row", "column", "deleteRow", "deleteColumn", "deleteTable"):
        assert html.count(f'data-command="{command}"') == 1
        assert f'data-command="{command}"' in toolbar
    assert 'data-command="row" disabled' in toolbar
    assert 'Links und Tabelle' not in html
    assert 'data-image-upload' not in toolbar


def test_publication_action_is_above_page_and_news_editors(local_cms):
    _, editor = account("content-publish-position", EDIT_CONTENT, PUBLISH_CONTENT)
    _, edit_only = account("content-edit-position", EDIT_CONTENT)
    _, publish_only = account("content-publish-only-position", PUBLISH_CONTENT)
    assert editor.post(path("edit", "history"), page_data()).status_code == 302
    news_key, news_draft = create_news(editor, title="Veröffentlichung oben", audience="public")
    for key, draft in (("history", Document.objects.get(pk="history").draft), (news_key, news_draft)):
        url = path("edit", key)
        action = f'action="{path("publish", key)}"'
        page = editor.get(url).content.decode()
        assert page.count(action) == 1
        status_start = page.index('id="publication-status"')
        assert status_start < page.index(action) < page.index("</section>", status_start)
        assert page.index(action) < page.index('<form class="card cms-editor"')
        assert page.index(action) < page.index("<h2>Versionshistorie</h2>")
        assert 'name="confirm" required' in page
        assert ('name="publish_at"' in page) == (key == news_key)
        assert action not in edit_only.get(url).content.decode()
        assert action in publish_only.get(url).content.decode()
        assert publish(editor, key, draft).status_code == 302
        assert action not in editor.get(url).content.decode()
    for key in ("board", "imprint", "privacy"):
        assert f'action="{path("publish", key)}"' not in editor.get(path("edit", key)).content.decode()


def test_theme_fields_have_explicit_groups(local_cms):
    _, editor = account("named-theme-fields", EDIT_THEME)
    form = editor.get(path("edit")).context["form"]
    from website.theme import ASSETS, COLOR_FIELDS

    assert [field.name for field in form.color_fields] == list(COLOR_FIELDS)
    assert [field.name for field in form.typography_fields] == ["heading_font", "body_font", "radius", *ASSETS]
    assert [field.name for field in form.section_fields] == [f"section_{i}" for i in range(len(SECTIONS))]
    assert [field.name for field in form.menu_fields] == [f"menu_{i}" for i in range(len(MENU_LABELS))]
    groups = form.color_fields + form.typography_fields + form.section_fields + form.menu_fields
    assert {field.name for field in groups} == set(form.fields) - {"expected", "preset", "reset", "portal_nav"}


def test_read_only_page_projection_matches_object_policy(local_cms):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    _, scoped = account("page-projection", EDIT_CONTENT, scope=("content", "history"))
    request = scoped.get(reverse("accounts:home")).wsgi_request
    # Compare independent requests, so a warm scope cache cannot hide query costs.
    request._cms_scope_cache = {}
    with CaptureQueriesContext(connection) as projected:
        keys = cms.editable_page_keys(request)
    with CaptureQueriesContext(connection) as individual:
        expected = tuple(key for key in cms.PAGES if any(
            cms.authorized(request, key, publish=publish) for publish in (False, True)
        ))
    assert keys == expected == ("history",)
    assert len(projected) < len(individual)
    assert [entry["key"] for entry in scoped.get(reverse("website:cms")).context["entries"]] == ["history"]
    assert scoped.get(path("edit", "goals")).status_code == 403
    _, publisher = account("page-projection-publish", PUBLISH_CONTENT)
    assert cms.editable_page_keys(publisher.get(reverse("accounts:home")).wsgi_request) == tuple(cms.PAGES)
    _, unverified = account("page-projection-mfa", EDIT_CONTENT, verified=False)
    assert not cms.editable_page_keys(unverified.get(reverse("accounts:home")).wsgi_request)


def test_theme_publication_rejects_identity_only_draft(local_cms):
    _, editor = account("theme-noop-publish", EDIT_THEME, PUBLISH_THEME)
    initial = draft_theme(editor, "b")
    assert publish(editor, "theme", initial).status_code == 302
    doc = Document.objects.get(pk="theme")
    doc.draft = Revision.objects.create(document=doc, author=initial.author, payload={
        **initial.payload, "name": "Alter Identitätsentwurf",
    })
    doc.save(update_fields=["draft"])
    version = doc.publication_version
    response = publish(editor, "theme", doc.draft)
    assert response.status_code == 409
    doc.refresh_from_db()
    assert doc.published_id == initial.pk
    assert doc.publication_version == version


def test_identity_service_reads_empty_and_legacy_state(local_cms):
    from website import club_identity

    state = club_identity.read_state()
    assert state.live == state.selected == cms.identity_values(cms.DEFAULT_THEME)
    assert state.expected == state.publication_version == 0
    assert not state.has_legacy_selection
    _, editor = account("identity-service-state", EDIT_THEME, PUBLISH_THEME)
    original = draft_theme(editor, "b")
    legacy = Revision.objects.create(document=original.document, author=original.author, payload={
        **original.payload, "name": "Alter Vereinsname",
    })
    Document.objects.filter(pk="theme").update(draft=legacy)
    state = club_identity.read_state()
    assert state.has_legacy_selection
    assert state.selected["name"] == "Alter Vereinsname"
    assert state.live["name"] == cms.DEFAULT_IDENTITY["name"]
    assert state.expected == legacy.pk
    preview = club_identity.with_current_identity(legacy.payload)
    assert preview["preset"] == "b"
    assert preview["name"] == state.live["name"]
    assert editor.post(reverse("website:identity"), identity_data(name="Aktueller Verein")).status_code == 302
    state = club_identity.read_state()
    assert state.live == state.selected
    assert state.live["name"] == "Aktueller Verein"
    assert not state.has_legacy_selection
