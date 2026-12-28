import json
from datetime import timedelta
from http import HTTPStatus
from unittest.mock import patch

import pytest
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts import mfa
from accounts.models import DirectPermissionGrant, User
from accounts.permissions import PermissionCode
from website.models import Document, MediaAsset, Publication, Revision

from .helpers import (
    EDIT_CONTENT,
    PUBLISH_CONTENT,
    account,
    create_news,
    image_node,
    media_url,
    page_data,
    paragraph,
    path,
    publish,
    rich_document,
    upload_image,
)

pytestmark = pytest.mark.django_db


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
    assert b"Interne Links nicht verf" not in html
    edit = client.get(path("edit", "history"))
    assert edit.context["link_warnings"] == ["Weiterlesen"]
    preview = client.get(path("preview", "history", revision_id=draft.pk, layout="public"))
    assert preview.context["link_warnings"] == ["Weiterlesen"]
    assert b"Interne Links nicht verf" in preview.content
    check_url = reverse("website:editor_link_check", kwargs={"key": "history"})
    check = client.post(check_url, {"rich": json.dumps(value), "audience": "public"})
    assert check.json() == {"warnings": ["Weiterlesen"]}
    assert Client().post(check_url, {"rich": json.dumps(value)}).status_code == 403
    assert client.get(check_url).status_code == 405
    assert client.post(check_url, {"rich": "invalid"}).status_code == 400
    assert client.post(check_url, {"rich": json.dumps(value), "audience": "internal"}).status_code == 400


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


def test_news_audience_choices_and_full_width_detail(local_cms):
    _, editor = account("full-width-editor", EDIT_CONTENT, PUBLISH_CONTENT,
                        PermissionCode.CONTENT_READ_INTERNAL, PermissionCode.CONTENT_READ_BOARD)
    key, draft = create_news(editor, title="Breite Nachricht", audience="public")
    form = editor.get(path("edit", key)).context["form"]
    assert set(dict(form.fields["audience"].choices)) == {"", "public", "internal", "board"}
    assert "Fehlende Rechte" not in form.fields["audience"].help_text
    assert publish(editor, key, draft).status_code == 302
    response = Client().get(reverse("website:news_detail", kwargs={"key": key}))
    assert response.status_code == 200
    assert b'class="card content-detail news-detail"' in response.content
    assert b'class="news-header"' in response.content
    assert b'class="rich-content news-body"' in response.content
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
        featured_html = html.split('<div class="news-featured">', 1)[1].split("Weitere Nachrichten", 1)[0]
        assert featured_html.count('class="rich-content news-body"') == 2
        assert "<p>Automatischer Textauszug</p>" in featured_html
        assert "Einzelansicht" in featured_html
        older_html = html.split('<div class="news-list">', 1)[1]
        assert f'src="{media_url("public", older_key, older_asset)}"' in older_html
        assert "news-teaser-with-image" in older_html
        older_article = older_html.split("<article", 1)[1].split("</article>", 1)[0]
        assert "<h2>" in older_article
        assert "Zusammenfassung" in older_article
        assert "Älterer Text" not in older_article
        assert 'class="rich-content news-body"' not in older_article
        assert "Vertraulicher Titel" not in html
        archive = Client().get(reverse("website:news_list"))
        assert b'class="news-list"' in archive.content
        assert older_article in archive.content.decode()
        assert [entry["key"] for entry in archive.context["entries"]] == [first_key, second_key, older_key]
        protected = editor.get(reverse("website:news_internal"))
        assert b'class="news-list"' in protected.content
        assert [entry["key"] for entry in protected.context["entries"]] == [private_key]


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
    assert b'<span class="cms-badge" data-status="unpublished"' in response.content
    assert b'<span class="cms-badge" data-status="public"' in response.content
    assert publish(editor, key, old).status_code == 302
    response = editor.get(url)
    assert response.context["draft_status"] == "published"
    assert b'<span class="cms-badge" data-status="published"' in response.content
    assert editor.post(url, {
        "expected": old.pk, "title": "Interne Fassung", "description": "",
        "body": "Text", "audience": "internal",
    }).status_code == 302
    doc = Document.objects.get(pk=key)
    response = editor.get(url)
    assert response.context["draft_status"] == "changed"
    for status in ("changed", "internal", "published", "public"):
        assert f'<span class="cms-badge" data-status="{status}"'.encode() in response.content
    future = timezone.localtime(timezone.now() + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M")
    assert editor.post(path("publish", key), {
        "expected": doc.draft_id, "confirm": "on", "publish_at": future,
        "publication_version": doc.publication_version,
    }).status_code == 302
    response = editor.get(url)
    assert response.context["draft_status"] == "scheduled"
    assert response.context["planned_revision"].payload["audience"] == "internal"
    assert response.context["effective_revision"].payload["audience"] == "public"
    assert b'<span class="cms-badge" data-status="scheduled"' in response.content
    doc.refresh_from_db()
    with patch("website.cms_views.timezone.now", return_value=doc.scheduled_for + timedelta(minutes=1)):
        response = editor.get(url)
        assert response.context["draft_status"] == "published"
        assert response.context["effective_revision"].payload["audience"] == "internal"
        assert response.context["planned_revision"] is None
        assert b'<span class="cms-badge" data-status="scheduled"' not in response.content
    assert editor.post(reverse("website:news_archive", kwargs={"key": key}), {
        "expected": doc.draft_id, "confirm": "on", "publication_version": doc.publication_version,
    }).status_code == 302
    response = editor.get(url)
    assert b'<span class="cms-badge" data-status="archived"' in response.content
    assert b'<span class="cms-badge" data-status="published"' not in response.content
    assert "für keine Zielgruppe veröffentlicht" in response.content.decode()


def test_normal_internal_news_without_mfa(local_cms):
    _, editor = account("password-only-editor", EDIT_CONTENT, PUBLISH_CONTENT,
                        PermissionCode.CONTENT_READ_INTERNAL, PermissionCode.CONTENT_READ_BOARD)
    key, draft = create_news(editor, title="Allgemeine Vereinsnachricht", audience="internal")
    assert publish(editor, key, draft).status_code == 302
    board_key, board_draft = create_news(editor, title="Vertraulicher Vorstand", audience="board")
    assert publish(editor, board_key, board_draft).status_code == 302
    password = "Synthetic ordinary member password 93!"
    user = User.objects.create_user("password-only-reader@example.invalid", password=password)
    DirectPermissionGrant.objects.create(user=user, permission=PermissionCode.CONTENT_READ_INTERNAL)
    assert not mfa.requires_mfa(user)
    reader = Client()
    assert reader.post(reverse("accounts:login"), {"username": user.email, "password": password}).url == reverse("accounts:home")
    assert reader.get(reverse("website:news_internal_detail", kwargs={"key": key})).status_code == 200
    assert reader.get(reverse("website:news_internal_detail", kwargs={"key": board_key})).status_code == 404
    assert reader.get(path("edit", key)).status_code == 403
    assert reader.get(reverse("accounts:security")).status_code == 200
    DirectPermissionGrant.objects.create(user=user, permission=PermissionCode.MEMBERS_MANAGE)
    assert mfa.requires_mfa(user)


def test_editor_error_paths_preserve_audience_options_and_link_warnings(local_cms):
    _, editor = account("editor-error-context", EDIT_CONTENT, PUBLISH_CONTENT,
                        PermissionCode.CONTENT_READ_INTERNAL)
    target_key, target = create_news(editor, title="Internes Ziel", audience="internal")
    assert publish(editor, target_key, target).status_code == HTTPStatus.FOUND
    source_key, source = create_news(editor, title="Öffentliche Quelle", audience="public")
    rich = rich_document({"type": "paragraph", "content": [{
        "type": "clubLink",
        "attrs": {"target": f"news:{target_key}", "label": "Interner Link", "button": False},
    }]})
    data = {
        "expected": source.pk, "title": "", "description": "", "body": "Text",
        "audience": "internal", "rich": json.dumps(rich),
    }
    response = editor.post(path("edit", source_key), data)
    assert response.status_code == HTTPStatus.OK
    assert response.context["form"].errors
    assert response.context["editor_initial"] == rich
    assert response.context["link_warnings"] == []
    form = response.context["form"]
    assert dict(form.fields["audience"].choices) == {
        "": "Bitte Sichtbarkeit wählen", "public": "Öffentlich",
        "internal": "Mitglieder (intern)",
    }
    assert "Vorstandsnachrichten lesen" in form.fields["audience"].help_text
    failed = editor.post(path("publish", source_key), {"expected": source.pk, "confirm": ""})
    assert failed.status_code == HTTPStatus.CONFLICT
    assert failed.context["message"] == "Bitte die Veröffentlichung ausdrücklich bestätigen."
    assert failed.context["can_edit"] and failed.context["can_publish"]
    assert failed.context["expected"] == source.pk
    failed_form = failed.context["form"]
    assert dict(failed_form.fields["audience"].choices) == dict(form.fields["audience"].choices)
    assert failed_form.fields["audience"].help_text == form.fields["audience"].help_text


def test_editor_context_query_count_does_not_grow_with_history(local_cms):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    user, editor = account("editor-query-history", EDIT_CONTENT, PUBLISH_CONTENT)
    key, _ = create_news(editor, title="Historie", audience="public")
    url = path("edit", key)
    with CaptureQueriesContext(connection) as small:
        assert editor.get(url).status_code == HTTPStatus.OK
    for index in range(5):
        revision = Revision.objects.create(
            document_id=key, author=user,
            payload={"title": f"Alt {index}", "description": "", "body": "Text",
                     "audience": "public"},
        )
        Publication.objects.create(revision=revision, actor=user, effective_at=timezone.now())
    with CaptureQueriesContext(connection) as large:
        assert editor.get(url).status_code == HTTPStatus.OK
    assert len(large) == len(small)
