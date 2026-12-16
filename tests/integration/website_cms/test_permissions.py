from datetime import timedelta
from unittest.mock import patch

import pytest
from django.test import Client, RequestFactory
from django.urls import reverse
from django.utils import timezone

from accounts import mfa
from accounts.models import DirectPermissionGrant
from website import cms
from website.models import Publication

from .helpers import (
    EDIT_CONTENT,
    EDIT_THEME,
    PUBLISH_CONTENT,
    PUBLISH_THEME,
    account,
    draft_theme,
    path,
    publish,
    theme_data,
)

pytestmark = pytest.mark.django_db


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


def test_csrf_session_mfa_and_explicit_confirmation(local_cms):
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
    assert publish(client, "theme", draft).status_code == 302
    assert Publication.objects.count() == 1
    session = client.session
    marker = session[mfa.MARKER]
    marker["at"] -= 8 * 60 * 60
    session[mfa.MARKER] = marker
    session.save()
    assert publish(client, "theme", draft).status_code == 403
    assert Publication.objects.count() == 1


def test_read_only_page_projection_matches_object_policy(local_cms):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    user, scoped = account("page-projection", EDIT_CONTENT, scope=("content", "history"))
    session = dict(scoped.session)
    # Independent cold requests with the actual authenticated session, no portal rendering.
    projected_request = RequestFactory().get(reverse("accounts:home"))
    individual_request = RequestFactory().get(reverse("accounts:home"))
    for request in (projected_request, individual_request):
        request.user = user
        request.session = session.copy()
    with CaptureQueriesContext(connection) as projected:
        keys = cms.editable_page_keys(projected_request)
    with CaptureQueriesContext(connection) as individual:
        expected = tuple(key for key in cms.PAGES if any(
            cms.authorized(individual_request, key, publish=publish) for publish in (False, True)
        ))
    assert keys == expected == ("history",)
    assert len(projected) < len(individual)
    assert [entry["key"] for entry in scoped.get(reverse("website:cms")).context["entries"]] == ["history"]
    assert scoped.get(path("edit", "goals")).status_code == 403
    _, publisher = account("page-projection-publish", PUBLISH_CONTENT)
    assert cms.editable_page_keys(publisher.get(reverse("accounts:home")).wsgi_request) == tuple(
        key for key in cms.PAGES if key != cms.INTERNAL_DOWNLOADS
    )
    _, unverified = account("page-projection-mfa", EDIT_CONTENT, verified=False)
    assert not cms.editable_page_keys(unverified.get(reverse("accounts:home")).wsgi_request)
