import json
from datetime import timedelta
from uuid import uuid4

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from events.models import Event
from website import richtext
from website.models import Document

from .helpers import (
    EDIT_CONTENT,
    PUBLISH_CONTENT,
    account,
    page_data,
    path,
    publish,
    rich_document,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]


def make_event(title, *, audience="public", published=True, cancelled=False, offset=0):
    start = timezone.now() + timedelta(days=10 + offset)
    return Event.objects.create(
        title=title, starts_at=start, ends_at=start + timedelta(hours=1),
        audience=audience, published=published, cancelled=cancelled, capacity=10,
    )


def event_link(event, label="Zum Termin"):
    return {"type": "clubLink", "attrs": {"target": f"event:{event.pk}", "label": label, "button": False}}


def test_public_event_targets_editor_group_search_and_bounds(local_cms):
    _, editor = account("event-link-editor", EDIT_CONTENT, PUBLISH_CONTENT)
    public_event = make_event("Bienenfest Öffentlich", offset=1)
    umlaut_event = make_event("Straßenfest Öffentlich", offset=2)
    hidden = (
        make_event("Mitgliederziel geheim", audience="member"),
        make_event("Vorstandsziel geheim", audience="board"),
        make_event("Unveröffentlichter Entwurf geheim", published=False),
        make_event("Abgesagter Termin geheim", cancelled=True),
    )
    response = editor.get(path("edit", "goals"))
    assert response.status_code == 200
    groups = response.context["editor_target_groups"]
    assert [group["kind"] for group in groups] == ["page", "news", "event", "action"]
    event_group = groups[2]
    assert event_group["prefix"] == "Termin"
    assert (f"event:{public_event.pk}", "Bienenfest Öffentlich") in event_group["targets"]
    assert ("action:calendar", "Terminkalender") in groups[3]["targets"]
    html = response.content.decode()
    assert "Termin: Bienenfest Öffentlich" in html
    assert 'data-target-filter="event"' in html
    assert "geheim" not in html

    search_url = reverse("website:editor_targets", kwargs={"key": "goals"})
    found = editor.get(search_url, {"q": "BIENEN"}).json()["targets"]
    assert [f"event:{public_event.pk}", "Bienenfest Öffentlich"] in found
    folded = editor.get(search_url, {"q": "STRASSE"}).json()["targets"]
    assert [f"event:{umlaut_event.pk}", "Straßenfest Öffentlich"] in folded
    hidden_result = editor.get(search_url, {"q": "GEHEIM"})
    assert hidden_result.status_code == 200
    assert b"geheim" not in hidden_result.content.lower()
    assert all(not target.startswith("event:") for target, _ in hidden_result.json()["targets"])
    for event in hidden:
        assert f"event:{event.pk}" not in hidden_result.content.decode()

    for index in range(30):
        make_event(f"Weiterer Termin {index:02}", offset=20 + index)
    bounded = editor.get(search_url).json()["targets"]
    event_targets = [(target, label) for target, label in bounded if target.startswith("event:")]
    assert len(event_targets) == 30
    assert event_targets[:2] == [
        (f"event:{public_event.pk}", "Bienenfest Öffentlich"),
        (f"event:{umlaut_event.pk}", "Straßenfest Öffentlich"),
    ]
    assert editor.get(search_url, {"q": "x" * 500}).status_code == 200


def test_public_event_link_resolution_and_visibility_revocation(local_cms):
    _, editor = account("event-link-resolve", EDIT_CONTENT, PUBLISH_CONTENT)
    event = make_event("Öffentliches Ziel")
    value = rich_document({"type": "paragraph", "content": [event_link(event)]})
    data = page_data()
    data["rich"] = json.dumps(value)
    assert editor.post(path("edit", "history"), data).status_code == 302
    draft = Document.objects.get(pk="history").draft
    assert publish(editor, "history", draft).status_code == 302

    page_url = reverse("website:page", kwargs={"key": "history"})
    detail_url = reverse("public_event_detail", kwargs={"event_id": event.pk})
    html = Client().get(page_url).content
    assert detail_url.encode() in html and b"Zum Termin" in html
    assert editor.get(path("edit", "history")).context["link_warnings"] == []
    check_url = reverse("website:editor_link_check", kwargs={"key": "history"})
    assert editor.post(check_url, {"rich": json.dumps(value), "audience": "public"}).json() == {"warnings": []}

    for changes in ({"audience": "member"}, {"audience": "public", "published": False},
                    {"published": True, "cancelled": True}):
        Event.objects.filter(pk=event.pk).update(**changes)
        assert richtext.target_url(f"event:{event.pk}") is None
        assert richtext.target_url(f"event:{event.pk}", request=None, source_audience="board") is None
        result = editor.post(check_url, {"rich": json.dumps(value), "audience": "public"})
        assert result.json() == {"warnings": ["Zum Termin"]}
        assert b"\xc3\x96ffentliches Ziel" not in result.content
        assert str(event.pk).encode() not in result.content
        html = Client().get(page_url).content
        assert b"Link nicht verf" in html and b"Zum Termin" not in html
        assert b"\xc3\x96ffentliches Ziel" not in html
        edit = editor.get(path("edit", "history"))
        assert edit.context["link_warnings"] == ["Zum Termin"]
        targets = editor.get(reverse("website:editor_targets", kwargs={"key": "history"})).json()["targets"]
        assert all(target != f"event:{event.pk}" for target, _ in targets)

    Event.objects.filter(pk=event.pk).update(audience="public", published=True, cancelled=False)
    assert editor.post(check_url, {"rich": json.dumps(value), "audience": "public"}).json() == {"warnings": []}
    assert detail_url.encode() in Client().get(page_url).content


def test_event_link_malformed_private_and_payload_limits(local_cms):
    _, editor = account("event-link-negative", EDIT_CONTENT, PUBLISH_CONTENT)
    private = make_event("Privater Termin geheim", audience="member")
    missing = uuid4()
    malformed = rich_document({"type": "paragraph", "content": [
        {"type": "clubLink", "attrs": {"target": "event:not-a-uuid", "label": "Kaputt", "button": True}},
    ]})
    check_url = reverse("website:editor_link_check", kwargs={"key": "history"})
    invalid = editor.post(check_url, {"rich": json.dumps(malformed), "audience": "public"})
    assert invalid.status_code == 400
    assert invalid.json() == {"error": "Der Inhalt konnte nicht geprüft werden."}
    data = page_data()
    data["rich"] = json.dumps(malformed)
    rejected = editor.post(path("edit", "history"), data)
    assert rejected.status_code == 200 and rejected.context["form"].errors
    assert not Document.objects.filter(pk="history", draft__isnull=False).exists()

    for event_id in (private.pk, missing):
        value = rich_document({"type": "paragraph", "content": [
            {"type": "clubLink", "attrs": {"target": f"event:{event_id}", "label": "Geschützt", "button": False}},
        ]})
        result = editor.post(check_url, {"rich": json.dumps(value), "audience": "public"})
        assert result.json() == {"warnings": ["Geschützt"]}
        assert str(event_id).encode() not in result.content
        assert b"Privater Termin geheim" not in result.content

    oversized = editor.post(check_url, {"rich": " " * 256001, "audience": "public"})
    assert oversized.status_code == 400
    assert oversized.json() == {"error": "Der Inhalt konnte nicht geprüft werden."}
    too_many = rich_document({"type": "paragraph", "content": [
        event_link(make_event(f"Grenze {index}"), label=f"Link {index}")
        for index in range(richtext.MAX_CLUB_LINKS + 1)
    ]})
    limited = editor.post(check_url, {"rich": json.dumps(too_many), "audience": "public"})
    assert limited.status_code == 400
