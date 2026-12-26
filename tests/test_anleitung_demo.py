"""Checks for the synthetic member-manual demo data, screenshots and LaTeX scope."""
from __future__ import annotations

import importlib.util
import json
import re
from datetime import datetime
from pathlib import Path

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
ANLEITUNG = ROOT / "docs" / "anleitung"
ASSETS = ROOT / "devtools" / "assets"
DATA_PATH = ROOT / "devtools" / "demo-data.json"


def load_seed_module():
    spec = importlib.util.spec_from_file_location("seed_demo", ROOT / "devtools" / "seed_demo.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def demo_data():
    return json.loads(DATA_PATH.read_text(encoding="utf-8"))


def referenced_assets(data):
    files = {
        data["branding"]["logo_file"],
        data["branding"]["hero_file"],
    }
    for page in data.get("pages", []):
        if page.get("cover_file"):
            files.add(page["cover_file"])
    for news in data.get("news", []):
        if news.get("cover_file"):
            files.add(news["cover_file"])
    for profile in data.get("public_profiles", []):
        if profile.get("image_file"):
            files.add(profile["image_file"])
    return files


def test_declarative_data_is_synthetic_and_consistent(demo_data):
    text = DATA_PATH.read_text(encoding="utf-8")
    assert ("kein " + "echter " + "verkauf") not in text.lower()
    assert "BienenDemo-2027!" not in text
    assert "DEMO_SEED_CREDENTIALS" not in text
    # No credential material or long Base32 TOTP seeds in declarative data.
    assert not re.search(r"[A-Z2-7]{32}", text)

    members = demo_data["members"]
    keys = [member["key"] for member in members]
    assert len(keys) == len(set(keys))
    for member in members:
        assert member["email"].endswith("@example.invalid")
        assert member["family_name"]
        assert member["given_names"]
        assert member["person_kind"] == "adult"

    roles = {role["key"] for role in demo_data["roles"]}
    accounts_with_roles = set()
    for member in members:
        assert set(member.get("roles", [])) <= roles
        if member.get("account"):
            assert member.get("mfa") is True
            accounts_with_roles.update(member.get("roles", []))
    assert {"MEMBER", "CHAIR", "DEPUTY_CHAIR", "SECRETARY", "TREASURER",
            "EQUIPMENT_STEWARD", "FINANCE_AUDITOR", "MEMBERS_ADMIN",
            "ORDERS_ADMIN", "EDITOR"} <= accounts_with_roles

    member_keys = set(keys)
    for profile in demo_data.get("public_profiles", []):
        assert profile["member"] in member_keys
        assert "email" not in profile["fields"]

    equipment_types = {entry["key"] for entry in demo_data["equipment_types"]}
    assets = {entry["key"]: entry for entry in demo_data["equipment_assets"]}
    assert {entry["type_key"] for entry in assets.values()} <= equipment_types
    for loan in demo_data.get("equipment_loans", []):
        assert loan["member"] in member_keys and loan["asset"] in assets
    for reservation in demo_data.get("equipment_reservations", []):
        assert reservation["member"] in member_keys and reservation["asset"] in assets

    for event in demo_data.get("events", []):
        starts = datetime.fromisoformat(event["starts_at"])
        ends = datetime.fromisoformat(event["ends_at"])
        assert starts.tzinfo is not None and ends > starts

    catalog = demo_data["orders_catalog"]
    products = {entry["key"] for entry in catalog["products"]}
    categories = {entry["key"] for entry in catalog["categories"]}
    units = {entry["key"] for entry in catalog["units"]}
    suppliers = {entry["key"] for entry in catalog["suppliers"]}
    for product in catalog["products"]:
        assert product["category"] in categories
        assert product["unit"] in units
        assert product["supplier"] in suppliers
    assert any("Ameisensäure" in product["name"] for product in catalog["products"])
    for campaign in demo_data["orders_campaigns"]:
        assert {item["product"] for item in campaign["products"]} <= products
    assert demo_data["orders_campaigns"][0]["member_order"]["member"] in member_keys
    assert demo_data["colony_years"][0]["year"] == 2026
    assert {item["member"] for item in demo_data["colony_years"][0]["reports"]} >= {"maja"}
    assert any(item.get("audience") == "internal" for item in demo_data["news"])
    assert {item["key"] for item in demo_data["protected_documents"]} >= {"persoenlicher_bescheid", "vereinsprotokoll"}
    assert any(event.get("register_members") for event in demo_data["events"])
    assert any(item["key"] == "winter_feed" for item in demo_data["orders_catalog"]["products"])
    assert any(not item.get("publish", True) for item in demo_data["orders_campaigns"])

    for relative in referenced_assets(demo_data):
        path = ROOT / "devtools" / relative
        assert path.is_file(), path
        with Image.open(path) as image:
            assert image.width > 0 and image.height > 0


def test_seed_refuses_non_local_environment():
    module = load_seed_module()
    with pytest.raises(SystemExit):
        module.require_local_development()


def test_screenshot_manifest_is_complete_and_safe():
    manifest_text = (ANLEITUNG / "screenshots.yml").read_text(encoding="utf-8")
    assert ("kein " + "echter " + "verkauf") not in manifest_text.lower()
    entries = re.findall(r"^  - file: (.+)$", manifest_text, re.MULTILINE)
    assert 90 <= len(entries) <= 100
    assert "code: " not in manifest_text  # no TOTP/secret fields in manifest
    for entry in entries:
        path = ANLEITUNG / entry.strip()
        assert path.is_file(), path
        with Image.open(path) as image:
            if entry.endswith("16-mobil-geraetekatalog.png"):
                assert image.size == (360, 800)
            else:
                assert image.size == (1280, 800)
    assert "git_sha:" in manifest_text
    assert "role:" in manifest_text and "route:" in manifest_text and "state:" in manifest_text
    assert "screenshot_preparation:" in manifest_text
    assert "ausgeblendet" in manifest_text
    capture = (ROOT / "devtools" / "capture_anleitung.py").read_text(encoding="utf-8")
    assert "Lokaler Testmodus" in capture and ".preview-panel" in capture
    assert "display: none" in capture


def test_latex_scope_function_pdfs_and_style_contract():
    main = (ANLEITUNG / "main.tex").read_text(encoding="utf-8")
    preamble = (ANLEITUNG / "preamble.tex").read_text(encoding="utf-8")
    chapter_files = sorted((ANLEITUNG / "kapitel").glob("*.tex"))
    assert [path.name for path in chapter_files] == [
        "01-einladung-login-passwort.tex",
        "02-dashboard-mein-konto.tex",
        "03-geraete.tex",
        "04-sammelbestellungen.tex",
        "05-termine.tex",
        "06-voelker-jahresmeldungen.tex",
        "07-meine-beitraege.tex",
        "08-nachrichten.tex",
        "09-dokumente.tex",
        "10-suche-benachrichtigungen.tex",
        "11-mitgliederuebersicht.tex",
    ]
    function_files = sorted((ANLEITUNG / "funktionen").glob("*.tex"))
    assert [path.name for path in function_files] == [
        "dokumente.tex",
        "finanzen.tex",
        "geraeteverwaltung.tex",
        "jahresablauf.tex",
        "mitgliederverwaltung.tex",
        "redaktion.tex",
        "rollen-und-rechte.tex",
        "rundschreiben.tex",
        "sammelbestellungen.tex",
        "termine.tex",
        "vereinsauftritt.tex",
    ]
    decision_file = ANLEITUNG / "entscheidungen" / "vorstand.tex"
    assert decision_file.is_file()
    for path in (*chapter_files, *function_files, decision_file):
        text = path.read_text(encoding="utf-8")
        assert ("kein " + "echter " + "verkauf") not in text.lower()
        assert not re.search(r"\b(du|dein|deine|deinen|deiner|deinem|deines|dich|dir)\b", text)
    assert "\\input{kapitel/" not in "".join(path.read_text(encoding="utf-8") for path in chapter_files)
    assert "Ameisensäure" in (ANLEITUNG / "kapitel" / "04-sammelbestellungen.tex").read_text(encoding="utf-8")
    assert "ngerman" in preamble
    readme = (ANLEITUNG / "README-AGENTEN.md").read_text(encoding="utf-8")
    assert "make pdf" in readme
    assert "ausschließlich DeepSeek-Agenten" in readme
    assert "keine ChatGPT-/OpenAI-Agenten" in readme
    assert not (ANLEITUNG / "rollen.json").exists()
    config = json.loads((ANLEITUNG / "funktionen.json").read_text(encoding="utf-8"))
    chapter_keys = [chapter["slug"] for chapter in config["chapters"]]
    for key in chapter_keys[:11]:
        assert f"\\input{{kapitel/{key}}}" in main
    assert len(config["chapters"]) >= 22
    assert len(config["documents"]) == 13
    member = next(doc for doc in config["documents"] if doc.get("main"))
    assert member["output"] == "mitglied"
    assert member["chapters"] == chapter_keys[:11]
    function_keys = {doc["slug"] for doc in config["documents"] if not doc.get("main")}
    assert function_keys == {
        "geraeteverwaltung", "sammelbestellungen", "redaktion", "termine",
        "mitgliederverwaltung", "rollen-und-rechte", "finanzen", "vereinsauftritt",
        "dokumente", "rundschreiben", "jahresablauf", "vorstandsentscheidungen",
    }
    decision_doc = next(doc for doc in config["documents"] if doc["slug"] == "vorstandsentscheidungen")
    assert decision_doc["chapters"] == ["entscheidung-vorstand"]
    assert "B01" in decision_file.read_text(encoding="utf-8")
    assert all(
        doc["chapters"][0].startswith("funktion-")
        for doc in config["documents"] if not doc.get("main") and doc["slug"] != "vorstandsentscheidungen"
    )
    assert {chapter["slug"] for chapter in config["chapters"]} <= {
        key for doc in config["documents"] for key in doc["chapters"]
    }
    makefile = (ANLEITUNG / "Makefile").read_text(encoding="utf-8")
    assert "build_anleitung.py" in makefile and "pdf:" in makefile and "clean:" in makefile
    build = (ROOT / "devtools" / "build_anleitung.py").read_text(encoding="utf-8")
    assert "funktionen.json" in build and "OUT_FUNCTIONS" in build and "legacy_roles" in build
    assert "main.pdf" in build and "ausgaben" in build
    assert "chapter['key']" not in build and 'chapter["key"]' not in build
    assert "document['key']" not in build and 'document["key"]' not in build
    assert "docs/anleitung" in (ROOT / "AGENTS.md").read_text(encoding="utf-8")
