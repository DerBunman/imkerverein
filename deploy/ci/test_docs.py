"""Lightweight consistency checks for public and administrator documentation."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ACTIVE_DOCS = (
    "README.md",
    "CONTRIBUTING.md",
    "SECURITY.md",
    "ASSET-LICENSES.md",
    "CHANGELOG.md",
    "docs/index.md",
    "docs/INSTALLATION.md",
    "docs/CONFIGURATION.md",
    "docs/ADMINISTRATION.md",
    "docs/BACKUP_RESTORE.md",
    "docs/TROUBLESHOOTING.md",
    "docs/SECURITY_OPERATIONS.md",
    "docs/MONITORING.md",
    "docs/LOCAL_DEVELOPMENT.md",
    "docs/PILOT_LOCAL.md",
    "docs/OPERATIONS.md",
    "docs/CI_SECURITY.md",
    "docs/RELEASE_GATES.md",
    "docs/CODE_QUALITY.md",
    "docs/TEST_CONCEPT.md",
    "docs/SECURITY_CONCEPT.md",
    "docs/PRIVACY_CONCEPT.md",
    "docs/rechtstexte/README.md",
    "docs/rechtstexte/IMPRESSUM.md",
    "docs/rechtstexte/DATENSCHUTZ.md",
    "docs/rechtstexte/VERARBEITUNGSVERZEICHNIS.md",
    "docs/rechtstexte/LOESCHMATRIX.md",
    "docs/rechtstexte/AVV.md",
    "docs/ROADMAP.md",
    "docs/ARCHITECTURE.md",
    "docs/agents/README.md",
    "docs/agents/PROJECT_ALIGNMENT.md",
    "docs/agents/CI_AND_TESTS.md",
    "docs/agents/OPERATIONS_AND_HOSTING.md",
    "docs/anleitung/NOTICE.md",
    "devtools/assets/NOTICE.md",
)
LINK_RE = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
ENV_LINE_RE = re.compile(r"^([A-Z][A-Z0-9_]*)=(.*)$")


def local_link_targets(path):
    text = path.read_text(encoding="utf-8")
    for target in LINK_RE.findall(text):
        if target.startswith(("http://", "https://", "mailto:", "#")):
            continue
        target = target.split("#", 1)[0]
        if target:
            yield target


class DocumentationConsistencyTests(unittest.TestCase):
    def test_active_documents_exist_and_local_links_resolve(self):
        missing = [
            f"missing document: {rel}" for rel in ACTIVE_DOCS if not (ROOT / rel).is_file()
        ]
        for rel in ACTIVE_DOCS:
            path = ROOT / rel
            if not path.is_file():
                continue
            missing.extend(
                f"{rel}: broken link {target}"
                for target in local_link_targets(path)
                if not (path.parent / target).resolve().exists()
            )
        self.assertEqual(missing, [])

    def test_env_templates_are_documented(self):
        config = (ROOT / "docs/CONFIGURATION.md").read_text(encoding="utf-8")
        for rel in (".env.example", ".env.production.example"):
            path = ROOT / rel
            self.assertTrue(path.is_file(), rel)
            for line in path.read_text(encoding="utf-8").splitlines():
                match = ENV_LINE_RE.match(line)
                if not match:
                    continue
                variable = match.group(1)
                self.assertIn(f"`{variable}`", config, f"{rel}: {variable} undocumented")

    def test_local_admin_targets_are_wired_and_documented(self):
        makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
        backup_doc = (ROOT / "docs/BACKUP_RESTORE.md").read_text(encoding="utf-8")
        admin_doc = (ROOT / "docs/ADMINISTRATION.md").read_text(encoding="utf-8")
        for target in ("backup", "backup-verify", "backup-list", "backup-prune", "restore", "status"):
            self.assertIn(target, makefile)
            self.assertTrue(
                f"make {target}" in backup_doc or f"make {target}" in admin_doc,
                f"make {target} not documented",
            )
        self.assertIn("CONFIRM=local-dev", backup_doc)
        self.assertIn("KEEP=7", backup_doc)

    def test_pilot_targets_are_wired_and_documented(self):
        makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
        pilot_doc = (ROOT / "docs/PILOT_LOCAL.md").read_text(encoding="utf-8")
        for target in (
            "pilot-init", "pilot-up", "pilot-down", "pilot-status", "pilot-bootstrap-admin",
            "pilot-backup", "pilot-backup-verify", "pilot-restore",
        ):
            self.assertIn(target, makefile)
            self.assertIn(f"make {target}", pilot_doc)
        self.assertIn("Mailpit", pilot_doc)
        self.assertIn("CONFIRM=pilot-local", pilot_doc)
        self.assertIn("IMKERVEREIN_OPERATIONS_ENABLED=1", pilot_doc)
        self.assertIn("127.0.0.1:8026", pilot_doc)

    def test_project_local_opencode_config_allows_only_ci_control_commands(self):
        config = (ROOT / "opencode.json").read_text(encoding="utf-8")
        self.assertIn('"resource": "gh workflow run *"', config)
        self.assertIn('"resource": "gh run rerun *"', config)
        self.assertEqual(config.count('"effect": "allow"'), 2)
        self.assertNotIn("git push", config)
        self.assertNotIn("gh pr merge", config)
        self.assertNotIn("gh api", config)

    def test_license_and_alignment_are_linked_from_readme_and_agents(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("ASSET-LICENSES.md", readme)
        self.assertIn("AGPL-3.0-or-later", readme)
        self.assertIn("Imkerverein Brohltal", readme)
        self.assertIn("PROJECT_ALIGNMENT.md", agents)
        self.assertIn("ASSET-LICENSES.md", agents)


if __name__ == "__main__":
    unittest.main()
