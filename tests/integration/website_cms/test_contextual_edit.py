import pytest
from django.test import Client
from django.urls import reverse

from accounts.permissions import PermissionCode
from website.models import Document

from .helpers import (
    EDIT_CONTENT,
    EDIT_THEME,
    PUBLISH_CONTENT,
    PUBLISH_THEME,
    account,
    create_news,
    page_data,
    path,
    publish,
)

# Fixture accounts use force_login; real authentication tests retain Argon2.
pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]


def shortcut(url):
    return f'class="content-edit-link" href="{url}"'.encode()


def test_public_shortcuts_only_for_authorized_editors(local_cms):
    _, editor = account("shortcut-editor", EDIT_CONTENT, PUBLISH_CONTENT, EDIT_THEME, PUBLISH_THEME)
    for key in ("home", "history", "goals", "contact", "join"):
        assert editor.post(path("edit", key), page_data()).status_code == 302
        assert publish(editor, key, Document.objects.get(pk=key).draft).status_code == 302
    key, draft = create_news(editor, title="Öffentliche Nachricht", audience="public")
    assert publish(editor, key, draft).status_code == 302
    home = editor.get("/")
    assert home.status_code == 200 and "no-store" in home["Cache-Control"]
    for document in ("home", "history", "goals", "contact", "join", key, "theme"):
        assert shortcut(path("edit", document)) in home.content
    assert shortcut(reverse("website:identity")) in home.content
    news_list = reverse("website:news_list")
    news_detail = reverse("website:news_detail", kwargs={"key": key})
    history = reverse("website:page", kwargs={"key": "history"})
    for url, document in ((news_list, key), (news_detail, key), (history, "history")):
        assert shortcut(path("edit", document)) in editor.get(url).content
    _, reader = account("shortcut-reader", PermissionCode.CONTENT_READ_INTERNAL)
    _, publisher = account("shortcut-publisher", PUBLISH_CONTENT, PUBLISH_THEME)
    _, unverified = account("shortcut-no-mfa", EDIT_CONTENT, EDIT_THEME, PUBLISH_THEME, verified=False)
    for visitor in (Client(), reader, publisher, unverified):
        for url in ("/", news_list, news_detail, history):
            response = visitor.get(url)
            assert response.status_code == 200
            assert b'class="content-edit-link"' not in response.content
    assert Client().get(path("edit", key)).status_code == 403
    assert reader.get(path("edit", "history")).status_code == 403


def test_shortcuts_respect_object_scope_and_historical_audiences(local_cms):
    _, owner = account("shortcut-owner", EDIT_CONTENT, PUBLISH_CONTENT, PermissionCode.CONTENT_READ_INTERNAL)
    key, draft = create_news(owner, title="Früher intern", audience="internal")
    data = {"expected": draft.pk, "title": "Jetzt öffentlich", "description": "",
            "body": "Öffentlicher Inhalt", "audience": "public"}
    assert owner.post(path("edit", key), data).status_code == 302
    assert publish(owner, key, Document.objects.get(pk=key).draft).status_code == 302
    other, other_draft = create_news(owner, title="Andere Nachricht", audience="public")
    assert publish(owner, other, other_draft).status_code == 302
    _, scoped = account("shortcut-scoped", EDIT_CONTENT, scope=("content", other))
    _, public_editor = account("shortcut-public", EDIT_CONTENT)
    assert shortcut(path("edit", other)) in scoped.get("/").content
    assert shortcut(path("edit", key)) not in scoped.get("/").content
    assert shortcut(path("edit", key)) not in public_editor.get("/").content
    assert public_editor.get(path("edit", key)).status_code == 403
    assert shortcut(path("edit", key)) in owner.get("/").content
    preview = owner.get(path("preview", key, revision_id=Document.objects.get(pk=key).draft_id, layout="public"))
    assert b'class="content-edit-link"' not in preview.content


def test_identity_shortcut_requires_both_theme_permissions(local_cms):
    _, editor = account("shortcut-theme-only", EDIT_THEME)
    content = editor.get("/").content
    assert shortcut(path("edit")) in content
    assert shortcut(reverse("website:identity")) not in content
