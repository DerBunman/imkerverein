from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.test import Client, override_settings
from django.urls import reverse

from website import cms
from website.models import Document, MediaAsset, Publication, Revision

from .helpers import (
    EDIT_CONTENT,
    EDIT_THEME,
    PUBLISH_THEME,
    account,
    draft_theme,
    identity_data,
    image_upload,
    media_url,
    path,
    publish,
    upload_image,
)

pytestmark = pytest.mark.django_db


def test_login_uses_published_club_identity_instead_of_request_host(local_cms):
    login_url = reverse("accounts:login")
    browser = Client(HTTP_HOST="localhost:8000")
    response = browser.get(login_url)
    assert response.status_code == 200
    assert response.context["site_name"] == cms.DEFAULT_IDENTITY["name"]
    assert b"<span>Imkerverein Brohltal<small>" in response.content

    _, editor = account("login-identity", EDIT_THEME, PUBLISH_THEME)
    assert editor.post(reverse("website:identity"), identity_data(
        name="Aktueller Verein", tagline="Aktueller Untertitel",
    )).status_code == 302

    for response in (browser.get(login_url), browser.post(login_url, {})):
        assert response.status_code == 200
        assert response.context["site_name"] == "Aktueller Verein"
        assert b"<span>Aktueller Verein<small>Aktueller Untertitel</small></span>" in response.content
        assert b"<span>localhost:8000" not in response.content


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
        assert b"".join(response.streaming_content).startswith(b"\x89PNG\r\n\x1a\n")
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
            assert cms.theme_revision_payload(doc.draft)["media"] == assigned == cms.theme_revision_payload(doc.published)["media"]
            assert cms.theme_revision_payload(doc.draft)["name"] == "Unveränderter Vereinsname"
            assert set(doc.draft.payload) == set(doc.published.payload) == {"preset", "overrides"}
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
        with patch("website.club_identity.save", side_effect=ValueError("test rollback")), pytest.raises(ValueError):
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
        **cms.theme_revision_payload(pending), "name": "Alter Entwurf",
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
    assert cms.theme_revision_payload(doc.published)["name"] == cms.theme_revision_payload(doc.draft)["name"] == "Aktueller Verein"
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
            **cms.theme_revision_payload(revision), "media": {"hero": str(old_draft_asset.pk)},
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
        assert cms.theme_revision_payload(Revision.objects.get(pk=revision.pk))["media"]["logo"] == str(used.pk)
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
        assert cms.theme_revision_payload(restored)["media"]["logo"] == str(active.pk)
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
            **cms.theme_revision_payload(pending), "name": "Alter Vereinsname", "media": {"logo": str(obsolete.pk)},
        })
        Document.objects.filter(pk="theme").update(draft=legacy)
        with django_capture_on_commit_callbacks(execute=True):
            assert editor.post(reverse("website:theme_asset_delete", args=[obsolete.pk]), {"confirm": "on"}).status_code == 302
        doc.refresh_from_db()
        assert doc.published_id == live_id
        assert doc.draft_id != legacy.pk
        assert doc.draft.payload["preset"] == "b"
        assert cms.theme_revision_payload(doc.draft)["name"] == "Alter Vereinsname"
        assert cms.theme_revision_payload(doc.draft)["media"]["logo"] == str(active.pk)
        assert Revision.objects.get(pk=legacy.pk).payload["media"]["logo"] == str(obsolete.pk)
        assert editor.post(reverse("website:identity"), identity_data(expected=legacy.pk)).context["form"].errors
        call_command("audit_cms_media", check=True)


def test_identity_service_reads_empty_and_legacy_state(local_cms):
    from website import club_identity

    state = club_identity.read_state()
    assert state.live == state.selected == cms.identity_values(cms.DEFAULT_THEME)
    assert state.expected == state.publication_version == 0
    assert not state.has_legacy_selection
    _, editor = account("identity-service-state", EDIT_THEME, PUBLISH_THEME)
    original = draft_theme(editor, "b")
    legacy = Revision.objects.create(document=original.document, author=original.author, payload={
        **cms.theme_revision_payload(original), "name": "Alter Vereinsname",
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
