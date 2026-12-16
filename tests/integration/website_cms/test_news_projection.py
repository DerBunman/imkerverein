"""Exact pagination and corruption fallback for validated publication metadata."""
from unittest.mock import patch

import pytest
from django.test import Client
from django.urls import reverse

from website import cms, news_projection
from website.models import Document, Revision

from .helpers import account

# Fixture accounts use force_login; real authentication tests retain Argon2.
pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]


def test_verified_news_sql_page_and_corrupt_fallback(local_cms):
    actor, _ = account("news-projection")
    docs = Document.objects.bulk_create([Document(key=f"news-{i:024x}") for i in range(35)])
    for i, doc in enumerate(docs):
        revision = Revision.objects.create(document=doc, author=actor, payload={
            "title": f"Nachricht {i:02d}", "description": "", "body": "Text", "audience": "public",
        })
        cms.validate(doc.pk, revision.payload)
        assert news_projection.stamp_validated(revision) == 1
        doc.published = revision
        doc.save(update_fields=["published"])
    url = reverse("website:news_list")
    calls = []
    original = cms.validate

    def counted(key, payload, **kwargs):
        if cms.is_news(key):
            calls.append(key)
        return original(key, payload, **kwargs)

    with patch("website.cms.validate", side_effect=counted):
        page = Client().get(url, {"page": 2})
    assert page.status_code == 200 and page.context["total_count"] == 35
    assert len(page.context["entries"]) == 10
    assert len(calls) == 10
    bad = docs[0].published
    Revision.objects.filter(pk=bad.pk).update(payload={**bad.payload, "title": ""})
    page = Client().get(url)
    assert page.context["total_count"] == 34
    assert bad.document_id not in {entry["key"] for entry in page.context["entries"]}
