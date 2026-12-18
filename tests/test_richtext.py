import pytest
from django.core.exceptions import ValidationError

from website import richtext


def doc(*nodes):
    return {"type": "doc", "content": list(nodes)}


def para(*nodes):
    return {"type": "paragraph", "content": list(nodes)}


def text(value, marks=()):
    return {"type": "text", "text": value, **({"marks": list(marks)} if marks else {})}


def link(href):
    return {"type": "link", "attrs": {"href": href}}


def test_rich_renderer_escapes_text_and_uses_fixed_tags():
    value = doc(
        {"type": "heading", "attrs": {"level": 2}, "content": [text("<Titel>")]},
        para(text('<script>alert(1)</script>', [{"type": "bold"}]),
             text("extern", [link("https://example.invalid/a?x=1&y=2")])),
    )
    html = richtext.render_document(value)
    assert "<h2>&lt;Titel&gt;</h2>" in html
    assert "<strong>&lt;script&gt;" in html
    assert "<script>" not in html
    assert 'href="https://example.invalid/a?x=1&amp;y=2"' in html


@pytest.mark.parametrize("href", [
    "javascript:alert(1)", "data:text/html,hi", "//example.invalid", "http://example.invalid",
    "https://u:p@example.invalid", "https://@example.invalid", "https://example.invalid:8000",
    "https://example.invalid/\nabc", "https://example.invalid/\\abc",
])
def test_unsafe_external_urls_rejected(href):
    with pytest.raises(ValidationError):
        richtext.validate_document(doc(para(text("link", [link(href)]))))


@pytest.mark.parametrize("node", [
    {"type": "script", "content": []},
    {"type": "heading", "attrs": {"level": 1}},
    {"type": "heading", "attrs": {"level": "2"}},
    {"type": "paragraph", "attrs": {"style": "position:fixed"}},
    {"type": "paragraph", "content": [{"type": "text", "text": "x", "marks": [{"type": "onclick"}]}]},
    {"type": "paragraph", "content": [{"type": "text", "text": "x", "marks": [{"type": "bold", "attrs": {"style": "x"}}]}]},
    {"type": "paragraph", "content": [{"type": "clubLink", "attrs": {"target": "https://example.invalid", "label": "x", "button": True}}]},
    {"type": "mediaImage", "attrs": {"id": "../private", "alt": "x", "caption": ""}},
    {"type": "mediaImage", "attrs": {"id": "00000000-0000-0000-0000-000000000000", "alt": 1, "caption": ""}},
    {"type": "table", "content": [{"type": "tableRow", "content": [{"type": "tableCell", "attrs": {"rowspan": 2}, "content": [{"type": "paragraph"}]}]}]},
])
def test_unsupported_content_and_attributes_rejected(node):
    with pytest.raises(ValidationError):
        richtext.validate_document(doc(node))


def test_image_without_optional_text_is_valid():
    node = {"type": "mediaImage", "attrs": {"id": "00000000-0000-0000-0000-000000000000", "alt": "", "caption": ""}}
    assert richtext.validate_document(doc(node)) == doc(node)
    html = richtext.render_document(doc(node), key="history")
    assert 'alt=""' in html and "<figcaption>" not in html


def test_node_depth_and_text_limits_and_normalized_empty_document():
    nested = para(text("x"))
    for _ in range(20):
        nested = {"type": "blockquote", "content": [nested]}
    for value in (doc(nested), doc(para(text("x" * 20001))), doc(*[para() for _ in range(1201)])):
        with pytest.raises(ValidationError):
            richtext.validate_document(value)
    assert richtext.validate_document(doc()) == doc({"type": "paragraph"})


def test_internal_link_count_is_bounded():
    node = {"type": "clubLink", "attrs": {"target": "action:account", "label": "Konto", "button": False}}
    value = doc(para(*([node] * (richtext.MAX_CLUB_LINKS + 1))))
    with pytest.raises(ValidationError):
        richtext.validate_document(value)


@pytest.mark.parametrize("target", [
    "event:",
    "event:00000000-0000-0000-0000-000000000000/",
    "event:00000000-0000-0000-0000-00000000000g",
    "event:00000000-0000-0000-0000-000000000000?x=1",
    "event:00000000-0000-0000-0000-000000000000\n",
    "event:00000000000000000000000000000000",
    "event:AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAA",
    "event:{00000000-0000-0000-0000-000000000000}",
])
def test_malformed_event_targets_are_rejected(target):
    node = {"type": "clubLink", "attrs": {"target": target, "label": "Termin", "button": False}}
    with pytest.raises(ValidationError):
        richtext.validate_document(doc(para(node)))


def test_only_canonical_event_target_format_is_valid():
    valid = "event:00000000-0000-0000-0000-000000000000"
    assert richtext.valid_target(valid)
    assert not richtext.valid_target(valid + "x")
    assert not richtext.valid_target("event:not-a-uuid")
