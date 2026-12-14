from datetime import timedelta
from unittest.mock import patch

import pyotp
import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from accounts import mfa
from accounts.models import DirectPermissionGrant, MFADevice, RoleAdministration, RoleControl, User
from accounts.permissions import PermissionCode
from website import cms
from website.models import Document, Publication, Revision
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
        "expected": expected, "preset": preset, "name": "Testverein",
        "tagline": "Testuntertitel",
        **{f"section_{index}": value for index, value in enumerate(SECTIONS)},
        **{f"menu_{index}": value for index, value in enumerate(MENU_LABELS)},
        **changes,
    }


def draft_theme(client, preset="a", expected=0, **changes):
    response = client.post(path("edit"), theme_data(preset, expected, **changes))
    assert response.status_code == 302, response.context["form"].errors if response.context else ""
    return Document.objects.get(pk="theme").draft


def publish(client, key, revision):
    return client.post(path("publish", key), {"expected": revision.pk, "confirm": "on"})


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
    original = draft_theme(editor, "b", name="Synthetischer Verein")
    assert public.get("/").context["site_theme"].preset == "a"
    assert b"Synthetischer Verein" not in public.get("/").content
    preview = path("preview", revision_id=original.pk, layout="public")
    assert public.get(preview).status_code == 403
    response = editor.get(preview)
    assert response.context["site_theme"].preset == "b"
    assert "no-store" in response["Cache-Control"]
    assert publish(editor, "theme", original).status_code == 302
    assert public.get("/").context["site_theme"].preset == "b"
    assert b"Synthetischer Verein" in public.get("/").content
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


def test_csrf_recent_mfa_and_explicit_confirmation(local_cms):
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
    assert publish(client, "theme", draft).status_code == 403
    assert Publication.objects.count() == 0


def test_seed_keeps_existing_revisions_and_publish_rolls_back(local_cms):
    _, client = account("admin", EDIT_THEME, PUBLISH_THEME)
    draft = draft_theme(client)
    request = client.get(path("edit")).wsgi_request
    with patch("website.cms.Publication.objects.create", side_effect=RuntimeError("test failure")):
        with pytest.raises(RuntimeError):
            cms.publish_revision(request, "theme", draft.pk)
    assert Document.objects.get(pk="theme").published_id is None
    assert Document.objects.get(pk="theme").draft_id == draft.pk


def test_portal_navigation_consistent_and_permission_filtered(local_cms):
    user, both = account("both-navigation", EDIT_THEME)
    authority = RoleAdministration.objects.create(user=user, can_manage=True)
    _, cms_only = account("cms-navigation", EDIT_THEME)
    roles_user, roles_only = account("role-navigation")
    RoleAdministration.objects.create(user=roles_user, can_assign=True)
    _, ordinary = account("ordinary-navigation")
    role_url = reverse("accounts:role_admin")
    cms_url = reverse("website:cms")
    home_url = reverse("accounts:home")

    def assert_navigation(client, urls, *, roles, website):
        for url in urls:
            response = client.get(url)
            assert response.status_code == 200
            nav = response.content.decode().split('<nav class="nav" aria-label="Kontonavigation">', 1)[1].split("</nav>", 1)[0]
            assert (f'href="{role_url}"' in nav) == roles
            assert (f'href="{cms_url}"' in nav) == website
            assert nav.count('aria-current="page"') == 1

    assert_navigation(both, (home_url, role_url, cms_url, path("edit")), roles=True, website=True)
    assert_navigation(cms_only, (home_url, cms_url, path("edit")), roles=False, website=True)
    assert_navigation(roles_only, (home_url, role_url), roles=True, website=False)
    assert_navigation(ordinary, (home_url,), roles=False, website=False)
    assert cms_only.get(role_url).status_code == 403
    assert roles_only.get(cms_url).status_code == 403
    authority.revoked_at = timezone.now()
    authority.save(update_fields=["revoked_at"])
    assert_navigation(both, (home_url, cms_url, path("edit")), roles=False, website=True)
    assert both.get(role_url).status_code == 403
