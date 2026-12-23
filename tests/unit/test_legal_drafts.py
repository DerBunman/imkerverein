"""Legal page drafts are prefilled placeholders and stay within CMS limits."""
from pathlib import Path

from website import cms, legal_drafts

ROOT = Path(__file__).resolve().parents[2]


def test_legal_drafts_validate_and_keep_placeholders():
    for key in ("imprint", "privacy"):
        draft = legal_drafts.payload(key)
        assert draft["body"].startswith("ENTWURF")
        assert "[[" in draft["body"] and "]]" in draft["body"]
        validated = cms.validate(key, draft)
        assert validated["title"] == draft["title"]
        assert validated["description"] == draft["description"]
        assert len(validated["body"]) <= 20000


def test_default_payload_prefills_legal_pages_without_shared_mutation():
    original = legal_drafts.payload("imprint")
    default = cms.default_payload("imprint")
    assert default == original
    default["body"] = "geändert"
    assert legal_drafts.DRAFTS["imprint"]["body"].startswith("ENTWURF")
    assert cms.default_payload("imprint")["body"] == original["body"]
    assert cms.default_payload("privacy")["body"].startswith("ENTWURF")


def test_document_texts_match_cms_drafts():
    for key, name in (("imprint", "IMPRESSUM.md"), ("privacy", "DATENSCHUTZ.md")):
        text = (ROOT / "docs" / "rechtstexte" / name).read_text(encoding="utf-8")
        _, marker, body = text.partition("```text\n")
        assert marker
        assert body.removesuffix("\n```\n") == legal_drafts.payload(key)["body"]
