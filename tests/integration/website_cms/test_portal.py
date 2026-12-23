from http import HTTPStatus
from unittest.mock import patch

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from accounts.models import RoleAdministration
from website import cms
from website.models import Document

from .helpers import (
    EDIT_CONTENT,
    EDIT_THEME,
    PUBLISH_CONTENT,
    account,
    page_data,
    path,
    publish,
)

# Fixture accounts use force_login; real authentication tests retain Argon2.
pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]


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


def test_portal_global_search_has_compact_icon_button(local_cms):
    _, client = account("search-shell")
    html = client.get(reverse("accounts:home")).content.decode()
    search = html.split('class="portal-global-search"', 1)[1].split("</form>", 1)[0]
    assert 'id="portal-global-search"' in search
    assert 'aria-label="Portal durchsuchen"' in search
    assert 'type="submit"' in search
    assert 'aria-label="Suche starten"' in search
    assert 'data-portal-icon="search"' in search
    assert "<span>Suchen</span>" not in search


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


def test_account_identity_in_shared_portal_shell(local_cms):
    user, editor = account("identity-editor", EDIT_THEME)
    user.first_name = "Portal"
    user.last_name = "Testkonto"
    user.save(update_fields=["first_name", "last_name"])
    for target in (reverse("accounts:home"), reverse("accounts:profile"), path("edit")):
        response = editor.get(target)
        assert response.status_code == 200
        html = response.content.decode()
        identity = html.split('<div class="account-identity">', 1)[1]
        assert "Angemeldet als" in identity
        assert "Portal Testkonto" in identity
        assert user.email in identity
        assert html.index('class="account-identity"') < html.index('class="portal-menu"')
    public = Client().get(reverse("website:home")).content.decode()
    assert 'class="account-identity"' not in public
    assert user.email not in public


def test_copyright_footer_and_license_page(local_cms):
    _, portal = account("legal-footer-portal")
    legal_url = reverse("website:license")
    copyright_line = '<span class="legal-footer"><span>© 2026 Imkerverein Brohltal und Lorenz Werner</span></span>'
    for client, target in (
        (Client(), reverse("website:home")),
        (Client(), reverse("accounts:login")),
        (portal, reverse("accounts:home")),
    ):
        response = client.get(target)
        assert response.status_code == HTTPStatus.OK
        html = response.content.decode()
        assert copyright_line in html
        assert f'href="{legal_url}#quellcode"' not in html
        assert f'href="{legal_url}#lizenztext"' not in html

    license_page = Client().get(legal_url)
    assert license_page.status_code == HTTPStatus.OK
    html = license_page.content.decode()
    assert 'href="https://github.com/DerBunman/imkerverein"' in html
    assert 'href="https://github.com/DerBunman/imkerverein/blob/main/LICENSE"' in html
    assert "AGPL-3.0-or-later" in html
    assert "Imkerverein Brohltal und Lorenz Werner" in html
    assert 'rel="noopener"' in html


def test_portal_mobile_menu_is_native_and_initially_closed(local_cms):
    _, client = account("mobile-navigation", EDIT_THEME)
    html = client.get(reverse("accounts:home")).content.decode()
    assert '<details class="portal-menu">' in html
    assert '<details class="portal-menu" open>' not in html
    menu = html.split('<details class="portal-menu">', 1)[1]
    assert 'data-portal-icon="menu"' in menu.split("</summary>", 1)[0]
    assert "<span>Menü</span>" in menu
    assert 'aria-label="Kontonavigation"' in menu
    assert html.index('class="account-identity"') < html.index('class="portal-menu"')
    assert html.index('class="portal-menu"') < html.index('class="portal-logout"')
    assert f'action="{reverse("accounts:logout")}"' in menu
    assert "portal.js" in html
