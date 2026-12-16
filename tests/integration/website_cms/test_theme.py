from unittest.mock import patch

import pytest
from django.test import Client
from django.urls import reverse

from website import cms
from website.models import ClubIdentitySnapshot, Document, Publication, Revision
from website.theme import MENU_LABELS, SECTIONS

from .helpers import (
    EDIT_CONTENT,
    EDIT_THEME,
    PUBLISH_THEME,
    account,
    draft_theme,
    page_data,
    path,
    publish,
    theme_data,
)

# Fixture accounts use force_login; real authentication tests retain Argon2.
pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]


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
    assert all(set(revision.payload) == {"preset", "overrides"} and revision.identity_snapshot.name == cms.DEFAULT_IDENTITY["name"]
               for revision in Revision.objects.filter(document_id="theme").select_related("identity_snapshot"))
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


def test_seed_keeps_existing_revisions_and_publish_rolls_back(local_cms):
    _, client = account("admin", EDIT_THEME, PUBLISH_THEME)
    draft = draft_theme(client)
    request = client.get(path("edit")).wsgi_request
    with patch("website.cms.Publication.objects.create", side_effect=RuntimeError("test failure")), pytest.raises(RuntimeError):
        cms.publish_revision(request, "theme", draft.pk, publication_version=0)
    assert Document.objects.get(pk="theme").published_id is None
    assert Document.objects.get(pk="theme").draft_id == draft.pk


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


def test_theme_publication_rejects_identity_only_draft(local_cms):
    _, editor = account("theme-noop-publish", EDIT_THEME, PUBLISH_THEME)
    initial = draft_theme(editor, "b")
    assert publish(editor, "theme", initial).status_code == 302
    doc = Document.objects.get(pk="theme")
    doc.draft = Revision.objects.create(document=doc, author=initial.author, payload={
        **cms.theme_revision_payload(initial), "name": "Alter Identitätsentwurf",
    })
    doc.save(update_fields=["draft"])
    version = doc.publication_version
    response = publish(editor, "theme", doc.draft)
    assert response.status_code == 409
    doc.refresh_from_db()
    assert doc.published_id == initial.pk
    assert doc.publication_version == version


def test_theme_identity_snapshot_write_rolls_back_atomically(local_cms):
    _, editor = account("identity-snapshot-rollback", EDIT_THEME, PUBLISH_THEME)
    draft = draft_theme(editor, "b")
    old_count = Revision.objects.count()
    with patch("website.cms.ClubIdentitySnapshot.objects.create", side_effect=RuntimeError("test rollback")), pytest.raises(RuntimeError):
        editor.post(path("edit"), theme_data("c", draft.pk))
    assert Document.objects.get(pk="theme").draft_id == draft.pk
    assert Revision.objects.count() == old_count
    assert ClubIdentitySnapshot.objects.filter(revision=draft).count() == 1


def test_missing_identity_snapshot_is_not_published(local_cms):
    _, editor = account("missing-snapshot", EDIT_THEME, PUBLISH_THEME)
    draft = draft_theme(editor, "b")
    assert publish(editor, "theme", draft).status_code == 302
    ClubIdentitySnapshot.objects.filter(revision=draft).delete()
    assert cms.published_payload("theme") is None
    assert Client().get("/").context["site_theme"].preset == "a"
