import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "docs" / "tools"

ACTIVE_RULE_FILES = (
    "README.md",
    "DOMAIN_RULES.md",
    "UI_ACCEPTANCE.md",
    "CI_AND_TESTS.md",
    "PERFORMANCE_AND_CODE.md",
    "OPERATIONS_AND_HOSTING.md",
    "PROJECT_ALIGNMENT.md",
    "MODELS_AND_PROVIDERS.md",
)


def _load_tool(filename):
    path = TOOLS / filename
    spec = importlib.util.spec_from_file_location(f"agent_rule_tool_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


validate_agent_rules = _load_tool("validate_agent_rules.py")
validate_agent_models = _load_tool("validate_agent_models.py")


def _write_rules_repo(root, rules, anchors=("R1",), documented=("R1",)):
    agents_dir = root / "docs" / "agents"
    agents_dir.mkdir(parents=True)
    audits_dir = root / "docs" / "audits"
    audits_dir.mkdir(parents=True)
    for name in ACTIVE_RULE_FILES:
        body = "".join(f'<a id="{anchor}"></a>\n' for anchor in anchors)
        (agents_dir / name).write_text(body or "# Regeln\n", encoding="utf-8")
    (agents_dir / "models.allowlist").write_text(
        "[allowed]\ndeepseek/deepseek-flash\n[forbidden]\ndeepseek/deepseek-v4-pro\n",
        encoding="utf-8",
    )
    (agents_dir / "MIGRATION_MAP.md").write_text(
        " ".join(documented) + "\n", encoding="utf-8"
    )
    (audits_dir / "2026-12-20-agentenregeln-inventar.md").write_text(
        " ".join(documented) + "\n", encoding="utf-8"
    )
    (root / "AGENTS.md").write_text(rules, encoding="utf-8")


def test_validate_agent_rules_green_fixture(tmp_path, capsys):
    _write_rules_repo(
        tmp_path,
        "- **R1** Testregel. [Details](docs/agents/README.md#R1)\n",
    )
    assert validate_agent_rules.main(["--root", str(tmp_path)]) == 0
    output = capsys.readouterr().out
    assert "Kernregeln: 1 (R1-R1)" in output
    assert "OK:" in output


def test_validate_agent_rules_missing_anchor_fails(tmp_path, capsys):
    _write_rules_repo(
        tmp_path,
        "- **R1** Testregel. [Details](docs/agents/README.md#R1)\n",
        anchors=(),
    )
    assert validate_agent_rules.main(["--root", str(tmp_path)]) == 1
    output = capsys.readouterr().out
    assert "Anker #R1 fehlt" in output


def test_validate_agent_rules_unknown_rule_id_fails(tmp_path, capsys):
    rules = (
        "- **R1** Testregel eins. [Details](docs/agents/README.md#R1)\n"
        "- **R3** Testregel drei. [Details](docs/agents/README.md#R3)\n"
    )
    _write_rules_repo(tmp_path, rules, anchors=("R1", "R3"), documented=("R1", "R2", "R3"))
    assert validate_agent_rules.main(["--root", str(tmp_path)]) == 1
    output = capsys.readouterr().out
    assert "Regel-IDs nicht eindeutig/fortlaufend" in output


def test_validate_agent_rules_missing_inventory_id_fails(tmp_path, capsys):
    _write_rules_repo(
        tmp_path,
        "- **R1** Testregel. [Details](docs/agents/README.md#R1)\n",
        documented=(),
    )
    assert validate_agent_rules.main(["--root", str(tmp_path)]) == 1
    output = capsys.readouterr().out
    assert "MIGRATION_MAP.md: Kernregeln fehlen: R1" in output
    assert "Kernregeln fehlen: R1" in output


def test_validate_agent_rules_repository_is_consistent(capsys):
    assert validate_agent_rules.main(["--root", str(ROOT)]) == 0
    assert "OK:" in capsys.readouterr().out


def _write_models_repo(root, doc_text):
    agents_dir = root / "docs" / "agents"
    agents_dir.mkdir(parents=True)
    (agents_dir / "models.allowlist").write_text(
        "\n".join(
            [
                "[allowed]",
                "deepseek/deepseek-flash",
                "[forbidden]",
                "openai/gpt-6.1-terra",
                "openai/gpt-6-luna",
                "deepseek/deepseek-v4-pro",
                "[disabled]",
                "local-4090/qwen3-coder-local",
                "",
            ]
        ),
        encoding="utf-8",
    )
    (root / "AGENTS.md").write_text(doc_text, encoding="utf-8")


def test_validate_agent_models_green_fixture(tmp_path, capsys):
    _write_models_repo(
        tmp_path,
        "Standard ist `deepseek/deepseek-flash`.\n",
    )
    assert (
        validate_agent_models.main(
            ["--root", str(tmp_path), "--no-global-config"]
        )
        == 0
    )
    output = capsys.readouterr().out
    assert "OK: keine nicht erlaubten oder verbotenen Modellnamen" in output


def test_validate_agent_models_forbidden_model_in_docs_fails(tmp_path, capsys):
    _write_models_repo(
        tmp_path,
        "Wir nutzen `deepseek/deepseek-v4-pro` als Standard.\n",
    )
    assert (
        validate_agent_models.main(
            ["--root", str(tmp_path), "--no-global-config"]
        )
        == 1
    )
    output = capsys.readouterr().out
    assert "deepseek/deepseek-v4-pro [forbidden]" in output


def test_validate_agent_models_reads_temp_global_config_read_only(tmp_path, capsys):
    _write_models_repo(tmp_path / "repo", "Standard ist `deepseek/deepseek-flash`.\n")
    config = tmp_path / "opencode.json"
    original = json.dumps({"model": "openai/gpt-6.1-terra"})
    config.write_text(original, encoding="utf-8")
    agent_dir = tmp_path / "agents"
    agent_dir.mkdir()
    (agent_dir / "example.md").write_text(
        "---\nmodel: openai/gpt-6-luna\n---\n", encoding="utf-8"
    )
    args = [
        "--root",
        str(tmp_path / "repo"),
        "--global-config",
        str(config),
        "--agent-dir",
        str(agent_dir),
    ]
    assert validate_agent_models.main(args) == 0
    output = capsys.readouterr().out
    assert "openai/gpt-6.1-terra [forbidden]" in output
    assert "openai/gpt-6-luna [forbidden]" in output
    assert config.read_text(encoding="utf-8") == original
    assert validate_agent_models.main([*args, "--fail-on-config-mismatch"]) == 1


def test_validate_agent_models_repository_is_clean(capsys):
    assert (
        validate_agent_models.main(
            ["--root", str(ROOT), "--no-global-config"]
        )
        == 0
    )
    assert "OK: keine nicht erlaubten oder verbotenen Modellnamen" in capsys.readouterr().out
