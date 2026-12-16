import json

import pytest
from django.test import Client, override_settings
from django.urls import reverse

from accounts.permissions import PermissionCode
from website import news
from website.models import Document, MediaAsset

from .helpers import (
    EDIT_CONTENT,
    EDIT_THEME,
    PUBLISH_CONTENT,
    PUBLISH_THEME,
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

# Fixture accounts use force_login; real authentication tests retain Argon2.
pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]


def uploaded(client, key, audience="public"):
    response = upload_image(client, key, audience=audience)
    assert response.status_code == 201
    return MediaAsset.objects.get(pk=response.json()["id"])


def test_news_cover_thumbnail_and_revision_lifecycle(local_cms, tmp_path):
    with override_settings(MEDIA_ROOT=tmp_path):
        _, editor = account("cover-news", EDIT_CONTENT, PUBLISH_CONTENT)
        key, original = create_news(editor, title="Titelbildtest", audience="public")
        inline = uploaded(editor, key)
        cover = uploaded(editor, key)
        public_cover = media_url("public", key, cover)
        editor_cover = media_url("editor", key, cover)
        assert Client().get(public_cover).status_code == 404
        assert Client().get(editor_cover).status_code == 404
        form = {
            "expected": original.pk, "title": "Titelbildtest", "description": "",
            "body": "", "audience": "public", "cover_image": str(cover.pk),
            "rich": json.dumps(rich_document(image_node(inline))),
        }
        assert editor.post(path("edit", key), form).status_code == 302
        doc = Document.objects.get(pk=key)
        draft = doc.draft
        assert draft.payload["cover_image"] == str(cover.pk)
        edit = editor.get(path("edit", key)).content.decode()
        assert 'data-image-picker="true"' in edit
        assert f'data-image-url="{editor_cover}"' in edit
        assert "image-picker.js" in edit
        preview = editor.get(path("preview", key, revision_id=draft.pk, layout="public")).content.decode()
        assert 'class="news-header news-header-with-image"' in preview
        assert media_url("preview", key, cover, revision_id=draft.pk) in preview
        assert Client().get(public_cover).status_code == 404
        assert publish(editor, key, draft).status_code == 302
        assert public_cover.encode() in Client().get(reverse("website:news_list")).content
        assert public_cover.encode() in Client().get("/").content
        detail = Client().get(reverse("website:news_detail", kwargs={"key": key})).content
        assert public_cover.encode() in detail
        assert detail.count(public_cover.encode()) == 1
        assert b'class="news-header news-header-with-image"' in detail
        assert media_url("public", key, inline).encode() in detail
        assert detail.index(public_cover.encode()) < detail.index(b"<h1>") < detail.index(b'class="rich-content news-body"')
        form.update(expected=draft.pk, cover_image="none")
        assert editor.post(path("edit", key), form).status_code == 302
        doc.refresh_from_db()
        assert doc.draft.payload["cover_image"] is None
        assert news.teaser(doc.draft.payload)[1] is None
        assert public_cover.encode() in Client().get(reverse("website:news_list")).content
        assert publish(editor, key, doc.draft).status_code == 302
        assert Client().get(public_cover).status_code == 404
        assert editor.post(path("restore", key), {"expected": doc.draft_id, "revision": draft.pk}).status_code == 302
        doc.refresh_from_db()
        assert doc.draft.payload["cover_image"] == str(cover.pk)
        form.update(expected=doc.draft_id, cover_image="auto")
        assert editor.post(path("edit", key), form).status_code == 302
        doc.refresh_from_db()
        assert "cover_image" not in doc.draft.payload
        assert news.teaser(doc.draft.payload)[1]["id"] == str(inline.pk)


def test_cover_rejects_foreign_document_and_private_audience(local_cms, tmp_path):
    with override_settings(MEDIA_ROOT=tmp_path):
        _, editor = account("cover-scope", EDIT_CONTENT, PUBLISH_CONTENT, PermissionCode.CONTENT_READ_INTERNAL)
        key, original = create_news(editor, title="Internes Titelbild", audience="internal")
        cover = uploaded(editor, key, "internal")
        foreign = uploaded(editor, "history")
        form = {"expected": original.pk, "title": "Titelbild", "description": "",
                "body": "Text", "audience": "internal", "cover_image": str(foreign.pk)}
        assert editor.post(path("edit", key), form).context["form"].errors
        form.update(audience="public", cover_image=str(cover.pk))
        assert editor.post(path("edit", key), form).context["form"].errors
        form["audience"] = "internal"
        assert editor.post(path("edit", key), form).status_code == 302
        draft = Document.objects.get(pk=key).draft
        assert publish(editor, key, draft).status_code == 302
        assert Client().get(media_url("public", key, cover)).status_code == 404
        assert Client().get(media_url("internal", key, cover)).status_code == 404
        _, reader = account("cover-reader", PermissionCode.CONTENT_READ_INTERNAL)
        assert media_url("internal", key, cover).encode() in reader.get(reverse("website:news_internal")).content
        form.update(expected=draft.pk, audience="public", rebind_media="on")
        assert editor.post(path("edit", key), form).status_code == 302
        copied = Document.objects.get(pk=key).draft
        assert copied.payload["cover_image"] != str(cover.pk)
        assert MediaAsset.objects.get(pk=copied.payload["cover_image"]).audience == "public"


def test_shared_picker_for_pages_identity_and_design_placeholders(local_cms, tmp_path):
    with override_settings(MEDIA_ROOT=tmp_path):
        _, editor = account("cover-page", EDIT_CONTENT, PUBLISH_CONTENT, EDIT_THEME, PUBLISH_THEME)
        cover = uploaded(editor, "history")
        form = page_data()
        form["cover_image"] = str(cover.pk)
        assert editor.post(path("edit", "history"), form).status_code == 302
        assert publish(editor, "history", Document.objects.get(pk="history").draft).status_code == 302
        assert media_url("public", "history", cover).encode() in Client().get(reverse("website:page", kwargs={"key": "history"})).content
        image = uploaded(editor, "theme")
        identity = editor.get(reverse("website:identity")).content.decode()
        assert identity.count('data-image-picker="true"') == 3
        assert identity.count(f'data-image-url="{media_url("editor", "theme", image)}"') == 3
        design = editor.get(path("edit")).content.decode()
        assert design.count('data-image-picker="true"') == 3
        assert "landscape.svg" in design
