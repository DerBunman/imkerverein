import json
from io import BytesIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, override_settings
from django.urls import reverse
from PIL import Image

from accounts.permissions import PermissionCode
from website.models import Document, MediaAsset

from .helpers import (
    EDIT_CONTENT,
    PUBLISH_CONTENT,
    account,
    create_news,
    image_node,
    image_upload,
    media_url,
    page_data,
    paragraph,
    path,
    publish,
    rich_document,
    upload_image,
)

# Fixture accounts use force_login; real authentication tests retain Argon2.
pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]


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
        assert "no-cache" in response["Cache-Control"]
        etag = response["ETag"]
        assert response.status_code == 200 and response["Content-Type"] == "image/png"
        assert response["X-Content-Type-Options"] == "nosniff"
        assert b"".join(response.streaming_content).startswith(b"\x89PNG\r\n\x1a\n")
        assert Client().get(public_url, HTTP_IF_NONE_MATCH=etag).status_code == 304
        assert client.post(path("edit", "goals"), form).context["form"].errors
        assert Client().get(media_url("public", "goals", asset)).status_code == 404
        replacement = page_data(draft.pk)
        replacement["rich"] = json.dumps(rich_document(paragraph("Ohne Bild")))
        assert client.post(path("edit", "history"), replacement).status_code == 302
        assert publish(client, "history", Document.objects.get(pk="history").draft).status_code == 302
        assert Client().get(public_url, HTTP_IF_NONE_MATCH=etag).status_code == 404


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


def test_image_upload_and_selected_image_controls_are_separate(local_cms):
    _, editor = account("image-controls", EDIT_CONTENT)
    response = editor.get(path("edit", "history"))
    assert response.status_code == 200
    html = response.content.decode()
    toolbar = html.split('class="editor-toolbar editor-toolbar-main editor-icon-tools"', 1)[1].split(
        'class="editor-surface"', 1,
    )[0]
    upload = toolbar.split('data-image-upload>', 1)[1].split('aria-label="Tabellenwerkzeuge"', 1)[0]
    assert 'data-link-menu' in toolbar
    assert 'aria-label="Links einfügen"' in toolbar
    assert 'aria-label="Bild einfügen"' in upload
    assert 'data-command="internal"' in toolbar
    assert 'data-command="link"' in toolbar
    assert 'data-command="unlink"' in toolbar
    assert 'data-target-search-button' in toolbar
    assert 'data-target-filter' in toolbar
    assert 'data-upload-cover' in upload
    assert html.count('data-image-upload>') == 1
    assert html.count('data-link-menu>') == 1
    assert 'data-command="upload" disabled' in upload
    assert 'data-upload-options' in upload
    assert 'data-command="imageText"' not in upload
    assert 'data-selected-image hidden' in html
    assert 'data-command="imageText"' in html


def test_responsive_media_variants_are_bounded_and_guarded(local_cms, tmp_path):
    with override_settings(MEDIA_ROOT=tmp_path):
        _, client = account("variant-editor", EDIT_CONTENT, PUBLISH_CONTENT)
        output = BytesIO()
        Image.new("RGB", (1200, 800), "green").save(output, "PNG")
        upload = upload_image(client, "history", image=image_upload(data=output.getvalue()))
        assert upload.status_code == 201
        asset = MediaAsset.objects.get(pk=upload.json()["id"])
        assert "320" in asset.variants
        assert asset.variant_size == sum(item["size"] for item in asset.variants.values())
        url = media_url("public", "history", asset) + "?w=320"
        assert Client().get(url).status_code == 404
        form = page_data()
        form["rich"] = json.dumps(rich_document(image_node(asset)))
        assert client.post(path("edit", "history"), form).status_code == 302
        assert publish(client, "history", Document.objects.get(pk="history").draft).status_code == 302
        response = Client().get(url)
        assert response.status_code == 200
        with Image.open(BytesIO(b"".join(response.streaming_content))) as decoded:
            assert decoded.width == 320
        assert Client().get(url, HTTP_IF_NONE_MATCH=response["ETag"]).status_code == 304
        assert Client().get(media_url("public", "history", asset) + "?w=999").status_code == 404
        call_command("audit_cms_media", check=True)
