from html.parser import HTMLParser
from unittest.mock import patch

import pytest
from django.conf import settings
from django.test import Client, RequestFactory
from django.urls import reverse

from accounts.models import User
from website.context import PREVIEW_KEY
from website.theme import PRESETS

pytestmark = pytest.mark.django_db


class Page(HTMLParser):
    def __init__(self, content):
        super().__init__()
        self.ids = []
        self.links = []
        self.tags = []
        self.feed(content.decode())

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.tags.append((tag, attrs))
        if "id" in attrs:
            self.ids.append(attrs["id"])
        if tag in ("a", "link") and "href" in attrs:
            self.links.append(attrs["href"])


@pytest.fixture
def local_preview():
    with patch("website.context.local_preview_enabled", return_value=True):
        yield


def assert_page_contract(response, preset, *, portal=False):
    assert response.status_code == 200
    assert response.context["site_theme"] == PRESETS[preset]
    page = Page(response.content)
    assert ("html", {"lang": "de", "data-theme": "portal" if portal else preset}) in page.tags
    assert page.ids.count("main-content") == 1
    assert len(page.ids) == len(set(page.ids))
    assert "#main-content" in page.links
    assert any(tag == "main" for tag, _ in page.tags)
    assert any(tag == "meta" and attrs.get("name") == "viewport" for tag, attrs in page.tags)
    if portal:
        assert any(tag == "script" and attrs.get("src", "").endswith("/website/portal.js") for tag, attrs in page.tags)
    else:
        assert not any(tag == "script" for tag, _ in page.tags)
    assert not any(link.startswith(("http://", "https://", "//", "javascript:")) for link in page.links)
    assert response["Referrer-Policy"] == "same-origin"
    assert "no-store" in response["Cache-Control"]
    assert response["Content-Security-Policy"].startswith("default-src 'self';")
    assert "Content-Security-Policy-Report-Only" not in response
    return page


def test_early_upload_limit_html_error_keeps_enforced_csp():
    from website.media import UploadLimitMiddleware
    from website.security_headers import ContentSecurityPolicy

    assert settings.MIDDLEWARE.index("website.security_headers.ContentSecurityPolicy") < (
        settings.MIDDLEWARE.index("website.media.UploadLimitMiddleware")
    )
    request = RequestFactory().post(reverse("website:media_upload", kwargs={"key": "theme"}))
    request.META["CONTENT_LENGTH"] = str(100 * 1024 * 1024)
    response = ContentSecurityPolicy(UploadLimitMiddleware(lambda _request: None))(request)
    assert response.status_code == 413
    assert response["Content-Security-Policy"].startswith("default-src 'self';")


@pytest.mark.parametrize("preset", ["a", "b", "c"])
def test_public_and_login_theme_with_independent_portal(client, local_preview, preset):
    assert client.post(reverse("website:preview"), {
        "preset": preset, "return_to": "public",
    }).url == reverse("website:home")
    public = assert_page_contract(client.get(reverse("website:home")), preset)
    assert {"hero", "news", "events", "about", "contact"} <= set(public.ids)
    for link in public.links:
        if link.startswith(("/#", "#")):
            assert link.split("#", 1)[1] in public.ids
    assert_page_contract(client.get(reverse("accounts:login")), preset)
    assert client.get(reverse("accounts:home")).status_code == 302

    user = User.objects.create_user("theme-viewer@example.invalid")
    client.force_login(user)
    portal = assert_page_contract(client.get(reverse("accounts:home")), preset, portal=True)
    assert any(attrs.get("data-navigation") == "sidebar" for _, attrs in portal.tags)
    assert reverse("accounts:role_admin") not in portal.links
    assert any(tag == "form" and attrs.get("method") == "post" and attrs.get("action") == reverse("accounts:logout")
               for tag, attrs in portal.tags)
    icons = [attrs for tag, attrs in portal.tags if tag == "svg" and "data-portal-icon" in attrs]
    assert {attrs["data-portal-icon"] for attrs in icons} >= {"external", "dashboard", "account", "user", "lock", "logout", "chevron"}
    assert all(attrs.get("aria-hidden") == "true" and attrs.get("focusable") == "false" for attrs in icons)
    assert reverse("accounts:profile") in portal.links
    assert reverse("accounts:security") in portal.links
    assert b"<h1>Dashboard</h1>" in client.get(reverse("accounts:home")).content
    assert b"Designvorschau" not in client.get(reverse("accounts:home")).content
    assert "/static/website/portal.css" in portal.links
    assert "/static/website/styles.css" in portal.links
    assert "/static/website/portal.css" not in public.links
    assert b"Zwei-Faktor-Authentifizierung" in client.get(reverse("accounts:security")).content
    assert user.email.encode() in client.get(reverse("accounts:profile")).content
    assert client.get(reverse("accounts:logout")).status_code == 405
    assert client.get(reverse("accounts:role_admin")).status_code == 403
    assert client.post(reverse("website:preview"), {
        "preset": preset, "return_to": "account",
    }).url == reverse("accounts:home")


def test_preview_is_session_local_not_publication(client, local_preview):
    client.post(reverse("website:preview"), {"preset": "c", "return_to": "public"})
    assert client.session[PREVIEW_KEY] == "c"
    assert_page_contract(client.get(reverse("website:home")), "c")
    assert_page_contract(Client().get(reverse("website:home")), "a")
    session = client.session
    session[PREVIEW_KEY] = "invalid"
    session.save()
    assert_page_contract(client.get(reverse("website:home")), "a")


def test_preview_disabled_outside_guarded_development(client):
    assert_page_contract(client.get(reverse("website:home")), "a")
    assert b"Designvorschau" not in client.get(reverse("website:home")).content
    assert client.post(reverse("website:preview"), {
        "preset": "b", "return_to": "public",
    }).status_code == 403
    assert PREVIEW_KEY not in client.session


def test_preview_requires_post_csrf_and_allowlisted_return(local_preview):
    client = Client(enforce_csrf_checks=True)
    path = reverse("website:preview")
    assert client.get(path).status_code == 405
    assert client.post(path, {"preset": "b", "return_to": "public"}).status_code == 403
    client.get(reverse("website:home"))
    token = client.cookies["csrftoken"].value
    data = {"csrfmiddlewaretoken": token, "preset": "b", "return_to": "public"}
    assert client.post(path, data, HTTP_ORIGIN="https://attacker.invalid").status_code == 403
    assert client.post(path, dict(data, preset="</style>"), HTTP_ORIGIN="http://testserver").status_code == 400
    assert client.post(path, dict(data, return_to="//attacker.invalid"), HTTP_ORIGIN="http://testserver").status_code == 400
    assert PREVIEW_KEY not in client.session
    assert client.post(path, data, HTTP_ORIGIN="http://testserver").url == reverse("website:home")
    assert client.session[PREVIEW_KEY] == "b"


def test_favicon_is_code_owned_and_read_only(client):
    response = client.get(reverse("website:favicon"))
    assert response.status_code == 200
    assert response["Content-Type"] == "image/svg+xml"
    assert b"<svg" in response.content
    assert b"<script" not in response.content
    assert client.post(reverse("website:favicon")).status_code == 405


def test_static_css_is_served_by_the_application(client):
    for path in ("/static/website/styles.css", "/static/website/portal.css"):
        response = client.get(path)
        assert response.status_code == 200
        assert response["Content-Type"].startswith("text/css")
        content = b"".join(response.streaming_content) if response.streaming else response.content
        assert b"{%" not in content
        if path.endswith("portal.css"):
            assert b"--paper:#f5f7f6" in content
        else:
            scene_rule = content.decode().split(".scene img {", 1)[1].split("}", 1)[0]
            assert "object-fit:contain" in scene_rule.replace(" ", "")
