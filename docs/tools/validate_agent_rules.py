#!/usr/bin/env python3
"""Local consistency check for core rule IDs and agent-rule documentation.

Checks:
- R1..RN are unique and sequential in AGENTS.md;
- every per-rule Details link resolves and, when it has an anchor, the anchor exists;
- local Markdown links in AGENTS.md/docs/agents/*.md resolve;
- README load table mentions existing paths;
- active rule files contain no issue-number/date time references outside file paths;
- all core IDs are documented in MIGRATION_MAP.md and the inventory.
Read-only; no network, no CI integration.
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

DEFAULT_ROOT = Path(__file__).resolve().parents[2]
RULE_RE = re.compile(r"^- \*\*(R\d+)\*\* (.+)$")
LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
ACTIVE_RULE_FILES = [
    "AGENTS.md",
    "docs/agents/README.md",
    "docs/agents/DOMAIN_RULES.md",
    "docs/agents/UI_ACCEPTANCE.md",
    "docs/agents/CI_AND_TESTS.md",
    "docs/agents/PERFORMANCE_AND_CODE.md",
    "docs/agents/OPERATIONS_AND_HOSTING.md",
    "docs/agents/PROJECT_ALIGNMENT.md",
    "docs/agents/MODELS_AND_PROVIDERS.md",
]
PATH_TOKEN_RE = re.compile(r"[A-Za-z0-9_./-]+\.(?:md|py|json|allowlist|yaml|yml|html|css|js|sh)")


def strip_paths(text: str) -> str:
    text = re.sub(r"<[^>]+>", "", text)
    text = LINK_RE.sub(lambda m: m.group(1), text)
    text = re.sub(r"`[^`]*`", "", text)
    return PATH_TOKEN_RE.sub("", text)


def resolve_link(base: Path, target: str) -> tuple[Path, str]:
    path_part, _, anchor = target.partition("#")
    path = (base / path_part).resolve() if path_part else base.resolve()
    return path, anchor


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument(
        "--inventory",
        type=Path,
        help="Override inventory path (default docs/audits/2026-12-20-agentenregeln-inventar.md)",
    )
    args = parser.parse_args(argv)
    root = args.root.resolve()
    errors: list[str] = []
    notes: list[str] = []

    agents_path = root / "AGENTS.md"
    agents_text = agents_path.read_text(encoding="utf-8")
    rules: list[tuple[str, str, int]] = []
    for lineno, line in enumerate(agents_text.splitlines(), 1):
        match = RULE_RE.match(line)
        if match:
            rules.append((match.group(1), match.group(2), lineno))
    if not rules:
        errors.append("AGENTS.md: keine nummerierten Kernregeln R* gefunden")
    ids = [rule_id for rule_id, _, _ in rules]
    expected = [f"R{i}" for i in range(1, len(rules) + 1)]
    if ids != expected:
        errors.append(
            f"AGENTS.md: Regel-IDs nicht eindeutig/fortlaufend: gefunden {ids}, erwartet {expected}"
        )
    notes.append(f"Kernregeln: {len(rules)} ({ids[0] if ids else '-'}-{ids[-1] if ids else '-'})")

    # Validate per-rule detail links and their anchors.
    for rule_id, text, lineno in rules:
        details = re.findall(r"\[Details\]\(([^)]+)\)", text)
        if not details:
            errors.append(f"AGENTS.md:{lineno}: {rule_id} hat keinen Details-Link")
        for target in details:
            path, anchor = resolve_link(agents_path.parent, target)
            if not path.exists():
                errors.append(f"AGENTS.md:{lineno}: {rule_id} Details-Ziel fehlt: {target}")
                continue
            if anchor:
                if path.suffix == ".md":
                    target_text = path.read_text(encoding="utf-8")
                    if f'id="{anchor}"' not in target_text:
                        errors.append(
                            f"AGENTS.md:{lineno}: {rule_id} Anker #{anchor} fehlt in {path.relative_to(root)}"
                        )

    # Validate all local markdown links in active and historical rule files.
    link_files = [
        *ACTIVE_RULE_FILES,
        "docs/agents/DECISIONS.md",
        "docs/agents/MIGRATION_MAP.md",
    ]
    for rel in ACTIVE_RULE_FILES:
        if not (root / rel).exists():
            errors.append(f"fehlende aktive Regeldatei: {rel}")
    for rel in link_files:
        path = root / rel
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        for _, target in LINK_RE.findall(text):
            if target.startswith(("http://", "https://", "mailto:")):
                continue
            link_path, anchor = resolve_link(path.parent, target)
            if not link_path.exists():
                errors.append(f"{rel}: Link-Ziel fehlt: {target}")
                continue
            if anchor and link_path.suffix == ".md":
                target_text = link_path.read_text(encoding="utf-8")
                if f'id="{anchor}"' not in target_text:
                    errors.append(f"{rel}: Link-Anker #{anchor} fehlt in {target}")

    # Active rule files must not carry issue/date references outside paths.
    issue_re = re.compile(r"(?<![\w/])#\d{2,}\b")
    date_re = re.compile(r"\b20\d{2}-\d{2}-\d{2}\b")
    for rel in ACTIVE_RULE_FILES:
        path = root / rel
        if not path.exists():
            continue
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            cleaned = strip_paths(line)
            if issue_re.search(cleaned):
                errors.append(f"{rel}:{lineno}: Issue-Bezug in Dauerregel: {line.strip()[:120]}")
            if date_re.search(cleaned):
                errors.append(f"{rel}:{lineno}: Datumsbezug in Dauerregel: {line.strip()[:120]}")

    allowlist = root / "docs/agents/models.allowlist"
    if not allowlist.exists():
        errors.append("docs/agents/models.allowlist fehlt")

    migration_map = root / "docs/agents/MIGRATION_MAP.md"
    if migration_map.exists():
        mm_text = migration_map.read_text(encoding="utf-8")
        missing_mm = [rid for rid in ids if not re.search(rf"\b{rid}\b", mm_text)]
        if missing_mm:
            errors.append(f"MIGRATION_MAP.md: Kernregeln fehlen: {', '.join(missing_mm)}")
    else:
        errors.append("docs/agents/MIGRATION_MAP.md fehlt")

    inventory = args.inventory or (
        root / "docs/audits/2026-12-20-agentenregeln-inventar.md"
    )
    if inventory.exists():
        inv_text = inventory.read_text(encoding="utf-8")
        missing_inv = [rid for rid in ids if not re.search(rf"\b{rid}\b", inv_text)]
        if missing_inv:
            errors.append(f"{inventory.name}: Kernregeln fehlen: {', '.join(missing_inv)}")
    else:
        errors.append(f"{inventory} fehlt")

    # README load table links are covered by the markdown link validation above.
    for note in notes:
        print(note)
    if errors:
        print(f"FEHLER: {len(errors)} Inkonsistenz(en):")
        for error in errors:
            print(f"  - {error}")
        return 1
    print("OK: Kernregeln, Details-Links, Anker, Ladetabelle und Inventarbezüge konsistent.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
