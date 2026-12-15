import json
import re

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from accounts import mfa
from accounts.permissions import PermissionCode
from website.models import Document

from .helpers import (
    EDIT_CONTENT,
    PUBLISH_CONTENT,
    account,
    create_news,
    page_data,
    paragraph,
    path,
    publish,
    rich_document,
)

pytestmark = pytest.mark.django_db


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
    check_url = reverse("website:editor_link_check", kwargs={"key": public_key})
    result = editor.post(check_url, {"rich": json.dumps(value), "audience": "public"})
    assert result.json() == {"warnings": ["Vertraulicher Link"]}
    assert b"Internes Linkziel" not in result.content
    assert target_key.encode() not in result.content
    internal_check = reverse("website:editor_link_check", kwargs={"key": key})
    assert editor.post(internal_check, {"rich": json.dumps(value), "audience": "internal"}).json() == {"warnings": []}
    _, public_editor = account("link-check-no-private", EDIT_CONTENT)
    assert public_editor.post(internal_check, {"rich": json.dumps(value), "audience": "internal"}).status_code == 403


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
        button = rf'<button\b[^>]*\bdata-command="{command}"[^>]*>'
        assert len(re.findall(button, html)) == 1
        assert len(re.findall(button, toolbar)) == 1
    assert 'data-command="row" disabled' in toolbar
    assert 'Links und Tabelle' not in html
    # Link and image tools now live in separate native dropdowns in the toolbar.
    for marker, label, icon in (
        ("data-link-menu", "Links einfügen", "link"),
        ("data-image-upload", "Bild einfügen", "image"),
    ):
        pattern = rf"<details\b[^>]*\b{marker}(?=[\s>])[^>]*>\s*<summary[^>]*>"
        matches = re.findall(pattern, toolbar)
        assert len(matches) == len(re.findall(pattern, html)) == 1
        assert f'aria-label="{label}"' in matches[0]
        assert f'data-portal-icon="{icon}"' in toolbar
    for command in ("link", "unlink", "internal", "upload"):
        button = rf'<button\b[^>]*\bdata-command="{command}"[^>]*>'
        assert len(re.findall(button, html)) == len(re.findall(button, toolbar)) == 1
    assert 'data-command="upload" disabled' in toolbar
    assert 'data-target-filter="news"' in toolbar
    assert 'id="editor-image"' in toolbar
    assert 'data-upload-cover' in toolbar
    assert re.search(r'</div>\s*</div>\s*<div class="editor-surface" 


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


def test_about_and_page_withdrawal(local_cms):
    _, editor = account("about-editor", EDIT_CONTENT)
    _, publisher = account("about-publisher", PUBLISH_CONTENT)
    home = reverse("website:home")
    assert path("edit", "about").encode() in editor.get(home).content
    data = page_data(body="Vereinsgeschichte Test")
    data["title"] = "Unser Testverein"
    assert editor.post(path("edit", "about"), data).status_code == 302
    doc = Document.objects.get(pk="about")
    draft = doc.draft
    assert b"Vereinsgeschichte Test" not in Client().get(home).content
    assert publish(publisher, "about", draft).status_code == 302
    assert b"Vereinsgeschichte Test" in Client().get(home).content
    doc.refresh_from_db()
    withdraw = reverse("website:cms_page_unpublish", kwargs={"key": "about"})
    data = {"expected": draft.pk, "publication_version": doc.publication_version, "confirm": "on"}
    assert editor.post(withdraw, data).status_code == 403
    assert publisher.post(withdraw, {**data, "publication_version": 0}).status_code == 409
    assert publisher.post(withdraw, data).status_code == 302
    assert b"Vereinsgeschichte Test" not in Client().get(home).content
    doc.refresh_from_db()
    assert doc.published_id is None and doc.draft_id == draft.pk
    assert publish(publisher, "about", draft).status_code == 302
    assert b"Vereinsgeschichte Test" in Client().get(home).content


def test_custom_page_creation_publication_and_withdrawal(local_cms):
    _, editor = account("custom-editor", EDIT_CONTENT)
    _, publisher = account("custom-publisher", PUBLISH_CONTENT)
    _, scoped = account("custom-scoped", EDIT_CONTENT, scope=("content", "history"))
    create = reverse("website:cms_page_create")
    data = {"title": "Bienenkunde", "slug": "bienenkunde"}
    assert Client().post(create, data).status_code == 403
    assert scoped.post(create, data).status_code == 403
    assert publisher.post(create, data).status_code == 403
    assert editor.post(create, data).status_code == 302
    key = "page-bienenkunde"
    doc = Document.objects.get(pk=key)
    assert editor.post(create, data).context["form"].errors
    url = reverse("website:page", kwargs={"key": key})
    home = reverse("website:home")
    assert Client().get(url).status_code == 404
    assert url.encode() not in Client().get(home).content
    data = page_data(doc.draft_id, body="Inhalt der eigenen Seite")
    data.update(title="Bienenkunde", show_in_menu="on")
    assert editor.post(path("edit", key), data).status_code == 302
    doc.refresh_from_db()
    draft = doc.draft
    assert publish(editor, key, draft).status_code == 403
    assert publish(publisher, key, draft).status_code == 302
    assert Client().get(url).status_code == 200
    assert url.encode() in Client().get(home).content
    assert path("edit", key).encode() in editor.get(url).content
    assert ["page:" + key, "Bienenkunde"] in editor.get(reverse("website:editor_targets", kwargs={"key": key})).json()["targets"]
    doc.refresh_from_db()
    withdraw = reverse("website:cms_page_unpublish", kwargs={"key": key})
    data = {"expected": draft.pk, "publication_version": doc.publication_version, "confirm": "on"}
    assert editor.post(withdraw, data).status_code == 403
    assert publisher.post(withdraw, {**data, "publication_version": 0}).status_code == 409
    assert publisher.post(withdraw, data).status_code == 302
    assert Client().get(url).status_code == 404
    assert url.encode() not in Client().get(home).content
    assert doc.revisions.filter(pk=draft.pk).exists()
    assert publish(publisher, key, draft).status_code == 302
    assert Client().get(url).status_code == 200


def test_page_archive_restore_and_active_first_order(local_cms):
    from unittest.mock import patch

    from website import cms

    _, editor = account("page-archive-editor", EDIT_CONTENT)
    _, publisher = account("page-archive-publisher", PUBLISH_CONTENT)
    create = reverse("website:cms_page_create")
    overview = reverse("website:cms")
    assert cms.CUSTOM_PAGE_LIMIT > 50
    assert editor.post(create, {"title": "Archiv Test", "slug": "aaa"}).status_code == 302
    key = "page-aaa"
    doc = Document.objects.get(pk=key)
    draft = doc.draft
    archive = reverse("website:cms_page_archive", kwargs={"key": key})
    restore = reverse("website:cms_page_reactivate", kwargs={"key": key})
    public = reverse("website:page", kwargs={"key": key})
    data = {"expected": draft.pk, "publication_version": doc.publication_version, "confirm": "on"}
    assert editor.post(archive, data).status_code == 403
    assert publisher.post(reverse("website:cms_page_archive", kwargs={"key": "home"}), data).status_code == 403
    assert publisher.post(reverse("website:cms_page_archive", kwargs={"key": "privacy"}), data).status_code == 403
    assert publish(publisher, key, draft).status_code == 302
    doc.refresh_from_db()
    data["publication_version"] = doc.publication_version
    assert publisher.post(archive, data).status_code == 409
    withdraw = reverse("website:cms_page_unpublish", kwargs={"key": key})
    assert publisher.post(withdraw, data).status_code == 302
    doc.refresh_from_db()
    data["publication_version"] = doc.publication_version
    assert publisher.post(archive, data).status_code == 302
    doc.refresh_from_db()
    assert doc.archived_at is not None and doc.published_id is None and doc.draft_id == draft.pk
    assert Client().get(public).status_code == 404
    assert publish(publisher, key, draft).status_code == 409
    assert doc.revisions.count() == 1
    data["publication_version"] = doc.publication_version
    with patch.object(cms, "CUSTOM_PAGE_LIMIT", 1):
        assert editor.post(create, {"title": "Aktiv Test", "slug": "zzz"}).status_code == 302
        assert publisher.post(restore, data).status_code == 409
    entries = publisher.get(overview).context["entries"]
    keys = [entry["key"] for entry in entries]
    assert keys[-1] == key
    assert keys.index("page-zzz") < keys.index(key)
    assert [entry["key"] for entry in publisher.get(overview + "?archived=1").context["entries"]] == [key]
    assert publisher.post(restore, data).status_code == 302
    doc.refresh_from_db()
    assert doc.archived_at is None and doc.published_id is None and doc.draft_id == draft.pk
    assert publish(publisher, key, draft).status_code == 302
    assert Client().get(public).status_code == 200


def test_archived_pages_sort_after_active_across_pagination(local_cms):
    _, publisher = account("archive-list-publisher", PUBLISH_CONTENT)
    for i in range(30):
        Document.objects.create(key=f"page-aaa-{i:02}", archived_at=timezone.now())
        Document.objects.create(key=f"page-zzz-{i:02}")
    overview = reverse("website:cms")
    first = publisher.get(overview).context
    assert len(first["entries"]) == 25
    assert all(not entry["document"] or not entry["document"].archived_at for entry in first["entries"])
    all_entries = []
    for n in range(1, first["paging"].paginator.num_pages + 1):
        all_entries.extend(publisher.get(overview + f"?page={n}").context["entries"])
    archived = [bool(entry["document"] and entry["document"].archived_at) for entry in all_entries]
    assert archived == sorted(archived)
    assert sum(archived) == 30


def test_editor_link_targets_grouped_and_prefixed(local_cms):
    _, editor = account("typed-link-picker", EDIT_CONTENT, PUBLISH_CONTENT)
    assert editor.post(path("edit", "history"), page_data()).status_code == 302
    draft = Document.objects.get(pk="history").draft
    assert publish(editor, "history", draft).status_code == 302
    key, draft = create_news(editor, title="Bienenkunde News", audience="public")
    assert publish(editor, key, draft).status_code == 302
    response = editor.get(path("edit", "goals"))
    groups = response.context["editor_target_groups"]
    assert [group["kind"] for group in groups] == ["page", "news", "action"]
    assert ("page:history", "Geschichte") in groups[0]["targets"]
    assert ("news:" + key, "Bienenkunde News") in groups[1]["targets"]
    assert ("action:account", "Mitgliederbereich") in groups[2]["targets"]
    html = response.content.decode()
    assert "Seite: Geschichte" in html
    assert "News: Bienenkunde News" in html
    assert "Funktion: Mitgliederbereich" in html
    assert 'data-target-filter="news"' in html
    assert 'data-portal-icon="news"' in html
    assert '<optgroup label="Seiten">' in html
    search = reverse("website:editor_targets", kwargs={"key": "goals"})
    assert ["news:" + key, "Bienenkunde News"] in editor.get(search, {"q": "Bienenkunde"}).json()["targets"]
    assert Client().get(search).status_code == 403
, toolbar)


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


def test_about_and_page_withdrawal(local_cms):
    _, editor = account("about-editor", EDIT_CONTENT)
    _, publisher = account("about-publisher", PUBLISH_CONTENT)
    home = reverse("website:home")
    assert path("edit", "about").encode() in editor.get(home).content
    data = page_data(body="Vereinsgeschichte Test")
    data["title"] = "Unser Testverein"
    assert editor.post(path("edit", "about"), data).status_code == 302
    doc = Document.objects.get(pk="about")
    draft = doc.draft
    assert b"Vereinsgeschichte Test" not in Client().get(home).content
    assert publish(publisher, "about", draft).status_code == 302
    assert b"Vereinsgeschichte Test" in Client().get(home).content
    doc.refresh_from_db()
    withdraw = reverse("website:cms_page_unpublish", kwargs={"key": "about"})
    data = {"expected": draft.pk, "publication_version": doc.publication_version, "confirm": "on"}
    assert editor.post(withdraw, data).status_code == 403
    assert publisher.post(withdraw, {**data, "publication_version": 0}).status_code == 409
    assert publisher.post(withdraw, data).status_code == 302
    assert b"Vereinsgeschichte Test" not in Client().get(home).content
    doc.refresh_from_db()
    assert doc.published_id is None and doc.draft_id == draft.pk
    assert publish(publisher, "about", draft).status_code == 302
    assert b"Vereinsgeschichte Test" in Client().get(home).content


def test_custom_page_creation_publication_and_withdrawal(local_cms):
    _, editor = account("custom-editor", EDIT_CONTENT)
    _, publisher = account("custom-publisher", PUBLISH_CONTENT)
    _, scoped = account("custom-scoped", EDIT_CONTENT, scope=("content", "history"))
    create = reverse("website:cms_page_create")
    data = {"title": "Bienenkunde", "slug": "bienenkunde"}
    assert Client().post(create, data).status_code == 403
    assert scoped.post(create, data).status_code == 403
    assert publisher.post(create, data).status_code == 403
    assert editor.post(create, data).status_code == 302
    key = "page-bienenkunde"
    doc = Document.objects.get(pk=key)
    assert editor.post(create, data).context["form"].errors
    url = reverse("website:page", kwargs={"key": key})
    home = reverse("website:home")
    assert Client().get(url).status_code == 404
    assert url.encode() not in Client().get(home).content
    data = page_data(doc.draft_id, body="Inhalt der eigenen Seite")
    data.update(title="Bienenkunde", show_in_menu="on")
    assert editor.post(path("edit", key), data).status_code == 302
    doc.refresh_from_db()
    draft = doc.draft
    assert publish(editor, key, draft).status_code == 403
    assert publish(publisher, key, draft).status_code == 302
    assert Client().get(url).status_code == 200
    assert url.encode() in Client().get(home).content
    assert path("edit", key).encode() in editor.get(url).content
    assert ["page:" + key, "Bienenkunde"] in editor.get(reverse("website:editor_targets", kwargs={"key": key})).json()["targets"]
    doc.refresh_from_db()
    withdraw = reverse("website:cms_page_unpublish", kwargs={"key": key})
    data = {"expected": draft.pk, "publication_version": doc.publication_version, "confirm": "on"}
    assert editor.post(withdraw, data).status_code == 403
    assert publisher.post(withdraw, {**data, "publication_version": 0}).status_code == 409
    assert publisher.post(withdraw, data).status_code == 302
    assert Client().get(url).status_code == 404
    assert url.encode() not in Client().get(home).content
    assert doc.revisions.filter(pk=draft.pk).exists()
    assert publish(publisher, key, draft).status_code == 302
    assert Client().get(url).status_code == 200


def test_page_archive_restore_and_active_first_order(local_cms):
    from unittest.mock import patch

    from website import cms

    _, editor = account("page-archive-editor", EDIT_CONTENT)
    _, publisher = account("page-archive-publisher", PUBLISH_CONTENT)
    create = reverse("website:cms_page_create")
    overview = reverse("website:cms")
    assert cms.CUSTOM_PAGE_LIMIT > 50
    assert editor.post(create, {"title": "Archiv Test", "slug": "aaa"}).status_code == 302
    key = "page-aaa"
    doc = Document.objects.get(pk=key)
    draft = doc.draft
    archive = reverse("website:cms_page_archive", kwargs={"key": key})
    restore = reverse("website:cms_page_reactivate", kwargs={"key": key})
    public = reverse("website:page", kwargs={"key": key})
    data = {"expected": draft.pk, "publication_version": doc.publication_version, "confirm": "on"}
    assert editor.post(archive, data).status_code == 403
    assert publisher.post(reverse("website:cms_page_archive", kwargs={"key": "home"}), data).status_code == 403
    assert publisher.post(reverse("website:cms_page_archive", kwargs={"key": "privacy"}), data).status_code == 403
    assert publish(publisher, key, draft).status_code == 302
    doc.refresh_from_db()
    data["publication_version"] = doc.publication_version
    assert publisher.post(archive, data).status_code == 409
    withdraw = reverse("website:cms_page_unpublish", kwargs={"key": key})
    assert publisher.post(withdraw, data).status_code == 302
    doc.refresh_from_db()
    data["publication_version"] = doc.publication_version
    assert publisher.post(archive, data).status_code == 302
    doc.refresh_from_db()
    assert doc.archived_at is not None and doc.published_id is None and doc.draft_id == draft.pk
    assert Client().get(public).status_code == 404
    assert publish(publisher, key, draft).status_code == 409
    assert doc.revisions.count() == 1
    data["publication_version"] = doc.publication_version
    with patch.object(cms, "CUSTOM_PAGE_LIMIT", 1):
        assert editor.post(create, {"title": "Aktiv Test", "slug": "zzz"}).status_code == 302
        assert publisher.post(restore, data).status_code == 409
    entries = publisher.get(overview).context["entries"]
    keys = [entry["key"] for entry in entries]
    assert keys[-1] == key
    assert keys.index("page-zzz") < keys.index(key)
    assert [entry["key"] for entry in publisher.get(overview + "?archived=1").context["entries"]] == [key]
    assert publisher.post(restore, data).status_code == 302
    doc.refresh_from_db()
    assert doc.archived_at is None and doc.published_id is None and doc.draft_id == draft.pk
    assert publish(publisher, key, draft).status_code == 302
    assert Client().get(public).status_code == 200


def test_archived_pages_sort_after_active_across_pagination(local_cms):
    _, publisher = account("archive-list-publisher", PUBLISH_CONTENT)
    for i in range(30):
        Document.objects.create(key=f"page-aaa-{i:02}", archived_at=timezone.now())
        Document.objects.create(key=f"page-zzz-{i:02}")
    overview = reverse("website:cms")
    first = publisher.get(overview).context
    assert len(first["entries"]) == 25
    assert all(not entry["document"] or not entry["document"].archived_at for entry in first["entries"])
    all_entries = []
    for n in range(1, first["paging"].paginator.num_pages + 1):
        all_entries.extend(publisher.get(overview + f"?page={n}").context["entries"])
    archived = [bool(entry["document"] and entry["document"].archived_at) for entry in all_entries]
    assert archived == sorted(archived)
    assert sum(archived) == 30


def test_editor_link_targets_grouped_and_prefixed(local_cms):
    _, editor = account("typed-link-picker", EDIT_CONTENT, PUBLISH_CONTENT)
    assert editor.post(path("edit", "history"), page_data()).status_code == 302
    draft = Document.objects.get(pk="history").draft
    assert publish(editor, "history", draft).status_code == 302
    key, draft = create_news(editor, title="Bienenkunde News", audience="public")
    assert publish(editor, key, draft).status_code == 302
    response = editor.get(path("edit", "goals"))
    groups = response.context["editor_target_groups"]
    assert [group["kind"] for group in groups] == ["page", "news", "action"]
    assert ("page:history", "Geschichte") in groups[0]["targets"]
    assert ("news:" + key, "Bienenkunde News") in groups[1]["targets"]
    assert ("action:account", "Mitgliederbereich") in groups[2]["targets"]
    html = response.content.decode()
    assert "Seite: Geschichte" in html
    assert "News: Bienenkunde News" in html
    assert "Funktion: Mitgliederbereich" in html
    assert 'data-target-filter="news"' in html
    assert 'data-portal-icon="news"' in html
    assert '<optgroup label="Seiten">' in html
    search = reverse("website:editor_targets", kwargs={"key": "goals"})
    assert ["news:" + key, "Bienenkunde News"] in editor.get(search, {"q": "Bienenkunde"}).json()["targets"]
    assert Client().get(search).status_code == 403
