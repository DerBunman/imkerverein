#!/usr/bin/env python3
"""Validate model names in agent docs/config against docs/agents/models.allowlist.

The script is read-only: it never edits the allowlist, documentation or any
OpenCode configuration and never prints secrets. It reports model identifiers
only. By default, mismatches in the global OpenCode config/agent definitions
are reported as warnings; documents and extra scanned files fail on violations.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

DEFAULT_ROOT = Path(__file__).resolve().parents[2]
PROVIDER_PREFIXES = r"deepseek|openai|anthropic|google|gemini|opencode|meta|mistral|qwen|local-\d+"
MODEL_TOKEN_RE = re.compile(
    rf"(?<![\w./-])(?P<model>(?:{PROVIDER_PREFIXES})/[A-Za-z0-9][A-Za-z0-9_.:#-]*)"
)
DISPLAY_PATTERNS = [re.compile(r"\bDeepSeek\s+V4(?:\.1)?\s+Pro\b", re.I)]
NEGATIVE_MARKERS = (
    "verboten",
    "nicht zugelassen",
    "nicht erlaubt",
    "nicht nutzen",
    "nicht verwenden",
    "nicht für",
    "nicht aktiv",
    "nicht als nutzbar",
    "nicht vorgesehen",
    "abgeschaltet",
    "deaktiviert",
    "historisch",
    "früher",
    "ersetzt",
    "aufgehoben",
    "entfernt",
    "unzulässig",
    "abweichend",
    "kein ",
    "keine ",
    "keinen ",
    "keiner ",
    "nie ",
    "niemals",
    "statt ",
    "alt ",
    "alte ",
    "alten ",
    "veraltet",
)


@dataclass
class Allowlist:
    allowed: list[str]
    forbidden: list[str]
    disabled: list[str]

    @classmethod
    def load(cls, path: Path) -> "Allowlist":
        sections: dict[str, list[str]] = {
            "allowed": [],
            "forbidden": [],
            "disabled": [],
        }
        current: str | None = None
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("[") and line.endswith("]"):
                current = line[1:-1].strip().lower()
                if current not in sections:
                    raise ValueError(f"Unknown allowlist section [{current}]")
                continue
            if current is None:
                raise ValueError("Allowlist entry outside a section")
            sections[current].append(line)
        return cls(
            allowed=sections["allowed"],
            forbidden=sections["forbidden"],
            disabled=sections["disabled"],
        )

    def classify(self, model: str) -> str:
        base = model.split("#", 1)[0].strip()
        if _matches(base, self.allowed):
            return "allowed"
        if _matches(base, self.forbidden):
            return "forbidden"
        if _matches(base, self.disabled):
            return "disabled"
        return "not_allowed"

    def bare_forbidden_tokens(self) -> list[str]:
        tokens: list[str] = []
        for entry in self.forbidden:
            if "*" in entry or "/" not in entry:
                continue
            suffix = entry.split("/", 1)[1]
            if suffix and suffix not in tokens:
                tokens.append(suffix)
        return tokens


def _matches(model: str, patterns: Iterable[str]) -> bool:
    return any(fnmatch.fnmatchcase(model, pattern) for pattern in patterns)


def _negative_context(line: str) -> bool:
    lowered = line.lower()
    return any(marker in lowered for marker in NEGATIVE_MARKERS)


def _trim_token(token: str) -> str:
    return token.rstrip(".,;:)")


def _model_tokens(line: str, bare_tokens: list[str]) -> list[str]:
    found: list[str] = []
    for match in MODEL_TOKEN_RE.finditer(line):
        token = _trim_token(match.group("model"))
        if token and token not in found:
            found.append(token)
    for pattern in DISPLAY_PATTERNS:
        for match in pattern.finditer(line):
            token = match.group(0)
            if token not in found:
                found.append(token)
    for bare in bare_tokens:
        pattern = re.compile(
            rf"(?<![\w./-]){re.escape(bare)}(?![\w.-])", re.IGNORECASE
        )
        for match in pattern.finditer(line):
            token = match.group(0)
            if token not in found:
                found.append(token)
    return found


def _decisions_context(heading: str) -> bool:
    """Return True while inside a historical section of DECISIONS.md."""
    date_match = re.match(r"^###\s+(\d{4}-\d{2}-\d{2})\b", heading)
    if date_match and date_match.group(1) < "2026-12-20":
        return True
    if "Zeitgebundene Verweise" in heading:
        return True
    if "Owner-bestätigte aus Audit 2026-12-18" in heading:
        return True
    return False


def scan_document(
    path: Path, allowlist: Allowlist, bare_tokens: list[str], unit: str = ""
) -> tuple[list[tuple[Path, int, str, str, str]], int, int]:
    """Return violations, negative/historical mentions and scanned non-empty lines."""
    violations: list[tuple[Path, int, str, str, str]] = []
    accepted_mentions = 0
    scanned = 0
    historical = False
    is_decisions = path.name == "DECISIONS.md"
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if is_decisions and line.startswith("### "):
            historical = _decisions_context(line)
        if not line.strip() or line.lstrip().startswith("#") and not line.startswith("### "):
            continue
        scanned += 1
        tokens = _model_tokens(line, bare_tokens)
        if not tokens:
            continue
        for token in tokens:
            status = allowlist.classify(token)
            if status == "allowed":
                continue
            if historical or _negative_context(line):
                accepted_mentions += 1
                continue
            violations.append((path, lineno, token, status, unit))
    return violations, accepted_mentions, scanned


def _iter_model_values(node: object, path: str = "") -> Iterable[tuple[str, str]]:
    """Yield (config-path label, model) pairs from explicit model/fallback keys."""
    if isinstance(node, dict):
        for key, value in node.items():
            child = f"{path}.{key}" if path else str(key)
            lowered = str(key).lower()
            if lowered in {"model", "default_model"} and isinstance(value, str):
                yield (child, value)
            elif lowered in {
                "fallback",
                "fallbacks",
                "fallback_chain",
                "fallback_models",
            }:
                if isinstance(value, str):
                    yield (child, value)
                elif isinstance(value, list):
                    for index, item in enumerate(value):
                        if isinstance(item, str):
                            yield (f"{child}[{index}]", item)
            else:
                yield from _iter_model_values(value, child)
    elif isinstance(node, list):
        for index, item in enumerate(node):
            if isinstance(item, dict):
                yield from _iter_model_values(item, f"{path}[{index}]")


def scan_global_config(
    config_path: Path, allowlist: Allowlist, generic_tokens: bool = True
) -> tuple[str, list[tuple[str, str]]]:
    """Read an OpenCode JSON config and return status + (source, model) mismatches.

    Only model identifiers are reported; no secret values or prompts are printed.
    """
    if not config_path.exists():
        return "not_found", []
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return f"unreadable ({type(exc).__name__})", [("config", "unreadable")]
    found: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def add(label: str, model: str) -> None:
        model = model.strip()
        if not model or (label, model) in seen:
            return
        seen.add((label, model))
        found.append((label, model))

    for label, model in _iter_model_values(data):
        add(label, model)
    # Also pick up explicit fallback chains embedded in plugin config strings only
    # when they match a known model token; never inspect prompts or secret fields.
    if generic_tokens and isinstance(data.get("plugins"), (dict, list)):
        def walk(node: object, label: str) -> None:
            if isinstance(node, dict):
                for key, value in node.items():
                    lowered = str(key).lower()
                    if lowered in {"fallback", "fallbacks", "fallback_chain", "fallback_models"}:
                        continue
                    if lowered in {"model", "default_model"} and isinstance(value, str):
                        add(f"plugins.{label}.{key}", value)
                        continue
                    # Only descend into keys that look model-related, not prompts.
                    if lowered in {"models", "plugins", "providers"}:
                        walk(value, f"{label}.{key}")
            elif isinstance(node, list):
                for idx, item in enumerate(node):
                    walk(item, f"{label}[{idx}]")

        walk(data.get("plugins"), "plugins")

    mismatches: list[tuple[str, str]] = []
    for label, model in found:
        status = allowlist.classify(model)
        if status != "allowed":
            mismatches.append((f"{label}: {model}", status))
    return "checked", mismatches


def scan_agent_definitions(
    agents_dir: Path, allowlist: Allowlist
) -> tuple[str, list[tuple[str, str]]]:
    if not agents_dir.exists():
        return "not_found", []
    mismatches: list[tuple[str, str]] = []
    for path in sorted(agents_dir.glob("*.md")):
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            match = re.match(r"^\s*model\s*:\s*([^\s#]+)", line)
            if not match:
                continue
            model = match.group(1).strip().strip("\"'")
            status = allowlist.classify(model)
            if status != "allowed":
                mismatches.append((f"{path.name}:{lineno}: {model}", status))
    return "checked", mismatches


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--allowlist", type=Path)
    parser.add_argument(
        "--scan-file",
        type=Path,
        action="append",
        default=[],
        help="Extra file to scan (can be repeated); overrides default doc set with --only-scan-files",
    )
    parser.add_argument(
        "--only-scan-files",
        action="store_true",
        help="Scan only files passed via --scan-file (useful for negative tests)",
    )
    parser.add_argument(
        "--global-config",
        type=Path,
        default=Path(os.path.expanduser("~/.config/opencode/opencode.json")),
    )
    parser.add_argument(
        "--agent-dir",
        type=Path,
        default=Path(os.path.expanduser("~/.config/opencode/agents")),
    )
    parser.add_argument(
        "--no-global-config",
        action="store_true",
        help="Do not read the global OpenCode config or agent definitions",
    )
    parser.add_argument(
        "--fail-on-config-mismatch",
        action="store_true",
        help="Return non-zero when global config/definitions mismatch the allowlist",
    )
    args = parser.parse_args(argv)

    root = args.root.resolve()
    allowlist_path = args.allowlist or (root / "docs/agents/models.allowlist")
    try:
        allowlist = Allowlist.load(allowlist_path)
    except (OSError, ValueError) as exc:
        print(f"ERROR: allowlist {allowlist_path}: {exc}", file=sys.stderr)
        return 2

    bare_tokens = allowlist.bare_forbidden_tokens()

    if args.only_scan_files or args.scan_file:
        files = [
            path.resolve() if path.is_absolute() else (Path.cwd() / path).resolve()
            for path in args.scan_file
        ]
        if not args.only_scan_files:
            files = [root / "AGENTS.md", *sorted((root / "docs/agents").glob("*.md"))] + files
    else:
        files = [root / "AGENTS.md", *sorted((root / "docs/agents").glob("*.md"))]

    violations: list[tuple[Path, int, str, str, str]] = []
    accepted = 0
    total_lines = 0
    missing = [p for p in files if not p.exists()]
    for path in files:
        if not path.exists():
            continue
        unit = ""
        try:
            rel = path.relative_to(root)
            unit = str(rel)
        except ValueError:
            unit = str(path)
        doc_violations, doc_accepted, scanned = scan_document(
            path, allowlist, bare_tokens, unit=unit
        )
        violations.extend(doc_violations)
        accepted += doc_accepted
        total_lines += scanned

    print(
        f"Allowlist: {allowlist_path} | gescannte Dateien: {len(files) - len(missing)}"
        f" | Zeilen: {total_lines} | akzeptierte Erwähnungen (historisch/verneint): {accepted}"
    )
    for path in missing:
        print(f"ERROR: scan file not found: {path}")
    if violations:
        print(f"FEHLER: {len(violations)} nicht erlaubte/verbotene Modellnennung(en):")
        for path, lineno, token, status, _unit in violations:
            print(f"  {path}:{lineno}: {token} [{status}]")
    else:
        print("OK: keine nicht erlaubten oder verbotenen Modellnamen in Doku/Regeln.")

    config_failed = False
    if not args.no_global_config:
        config_status, config_mismatches = scan_global_config(
            args.global_config, allowlist
        )
        agent_status, agent_mismatches = scan_agent_definitions(
            args.agent_dir, allowlist
        )
        print(
            f"Globale OpenCode-Konfiguration (nur lesend): {args.global_config} [{config_status}]"
        )
        if config_status == "checked":
            if config_mismatches:
                print(f"  Abweichungen ({len(config_mismatches)}):")
                for label, status in config_mismatches:
                    print(f"    {label} [{status}]")
            else:
                print("  keine Abweichungen")
        print(f"Agentendefinitionen (nur lesend): {args.agent_dir} [{agent_status}]")
        if agent_status == "checked":
            if agent_mismatches:
                print(f"  Abweichungen ({len(agent_mismatches)}):")
                for label, status in agent_mismatches:
                    print(f"    {label} [{status}]")
            else:
                print("  keine Abweichungen")
        config_failed = bool(config_mismatches or agent_mismatches)

    if violations or missing:
        return 1
    if config_failed and args.fail_on_config_mismatch:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
