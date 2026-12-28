"""Static safety checks for the #73 production provisioning and operations scripts."""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
PRODUCTION = ROOT / "deploy" / "production"
INIT_NETWORK_BOUNDARY = "private Compose network boundary is the"
OPERATIONS_NETWORK_BOUNDARIES = (
    "internal Compose network `backend` (`internal: true`)",
    "publishes no database port",
)
COMPOSE_CONFIG_COMMAND = (
    "docker",
    "compose",
    "--env-file",
    os.devnull,
    "-f",
    "compose.production.yaml",
    "config",
    "--no-interpolate",
    "--format",
    "json",
)
COMPOSE_ENV_KEYS = ("PATH", "HOME")


def _run_compose_config(project_dir):
    env = {key: os.environ[key] for key in COMPOSE_ENV_KEYS if key in os.environ}
    env.setdefault("PATH", os.defpath)
    try:
        result = subprocess.run(
            COMPOSE_CONFIG_COMMAND,
            cwd=project_dir,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError as error:
        raise RuntimeError(
            "Docker Compose ist für den Produktionsnetz-Guard erforderlich; "
            "`docker compose` wurde nicht gefunden.",
        ) from error
    if result.returncode != 0:
        raise RuntimeError(
            "Docker Compose konnte compose.production.yaml nicht normalisieren "
            f"(Exit {result.returncode}).",
        )
    try:
        config = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise RuntimeError("Docker Compose lieferte kein gültiges JSON.") from error
    if not isinstance(config, dict):
        raise RuntimeError("Docker Compose lieferte kein JSON-Objekt.")
    return config


def _compose_config():
    """Return normalized production Compose JSON from an isolated project copy."""
    source = ROOT / "compose.production.yaml"
    try:
        content = source.read_text(encoding="utf-8")
    except OSError as error:
        raise RuntimeError("compose.production.yaml konnte nicht gelesen werden.") from error
    with tempfile.TemporaryDirectory(prefix="imkerverein-compose-guard-") as temp_dir:
        project_dir = Path(temp_dir)
        (project_dir / "compose.production.yaml").write_text(content, encoding="utf-8")
        return _run_compose_config(project_dir)


def _network_names(value):
    if isinstance(value, dict):
        keys = tuple(value)
        return set(keys) if all(isinstance(key, str) for key in keys) else None
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return set(value)
    return None


def _database_network_boundary_problems(config):
    problems = []
    services = config.get("services")
    db_service = services.get("db") if isinstance(services, dict) else None
    if not isinstance(db_service, dict):
        problems.append("Compose-Service `db` fehlt oder ist kein Mapping.")
    else:
        networks = _network_names(db_service.get("networks"))
        if networks is None:
            problems.append("Netzwerke des `db`-Service sind nicht strukturell auswertbar.")
        elif networks != {"backend"}:
            problems.append(
                "Der `db`-Service muss ausschließlich im internen `backend`-Netz liegen; "
                f"gefunden: {sorted(networks)!r}.",
            )
        if db_service.get("ports"):
            problems.append("Der `db`-Service darf keine Ports veröffentlichen.")
        if db_service.get("network_mode") not in (None, ""):
            problems.append("Der `db`-Service darf kein `network_mode` setzen.")
    networks = config.get("networks")
    backend = networks.get("backend") if isinstance(networks, dict) else None
    if not isinstance(backend, dict) or backend.get("internal") is not True:
        problems.append("Das Top-Level-Netz `backend` muss `internal: true` definieren.")
    return problems


def _database_network_documentation_problems(init_pg, operations):
    problems = []
    if INIT_NETWORK_BOUNDARY not in init_pg:
        problems.append("init-pg.sh dokumentiert die private Compose-Netzgrenze nicht.")
    problems.extend(
        f"OPERATIONS.md dokumentiert die Netzgrenze nicht: {phrase!r}."
        for phrase in OPERATIONS_NETWORK_BOUNDARIES
        if phrase not in operations
    )
    return problems


def _compose_config_fixture(*, db_fields=None, networks=None):
    return {
        "services": {
            "db": {"networks": {"backend": None}} if db_fields is None else db_fields,
        },
        "networks": {"backend": {"internal": True}} if networks is None else networks,
    }


class ProductionRunbookTests(unittest.TestCase):
    def test_shell_syntax_is_valid(self):
        for script in ("lib.sh", "init-pg.sh", "provision.sh", "ops.sh"):
            result = subprocess.run(["sh", "-n", str(PRODUCTION / script)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_provisioning_is_explicit_and_non_destructive(self):
        provision = (PRODUCTION / "provision.sh").read_text(encoding="utf-8")
        self.assertIn('confirm_required "provision-$IMKERVEREIN_INSTANCE_ID"', provision)
        self.assertIn("acquire_lock", provision)
        self.assertIn("volume create --label", provision)
        self.assertIn("Refusing existing volume with unexpected identity", provision)
        self.assertIn("Refusing existing state data without instance marker", provision)
        self.assertIn("Refusing incompatible PostgreSQL major", provision)
        for forbidden in ("volume rm", "volume prune", "--volumes", "rm -rf", "down -v"):
            self.assertNotIn(forbidden, provision)
        init_pg = (PRODUCTION / "init-pg.sh").read_text(encoding="utf-8")
        self.assertIn("Refusing to initialize: PostgreSQL data directory already initialized.", init_pg)
        self.assertIn("Refusing to initialize: PostgreSQL data directory is not empty.", init_pg)
        self.assertIn("--auth-local=trust --auth-host=scram-sha-256", init_pg)
        self.assertIn("host all all 0.0.0.0/0 scram-sha-256", init_pg)

    def test_database_network_boundary_is_documented_and_guarded(self):
        config = _compose_config()
        init_pg = (PRODUCTION / "init-pg.sh").read_text(encoding="utf-8")
        operations = (ROOT / "docs" / "OPERATIONS.md").read_text(encoding="utf-8")
        self.assertEqual(_database_network_boundary_problems(config), [])
        self.assertEqual(
            _database_network_documentation_problems(init_pg, operations), [],
        )

    def test_database_network_boundary_rejects_normalized_deviations(self):
        cases = {
            "additional-network": _compose_config_fixture(
                db_fields={"networks": {"backend": None, "frontend": None}},
            ),
            "missing-db-service": {
                "services": {},
                "networks": {"backend": {"internal": True}},
            },
            "missing-networks": _compose_config_fixture(db_fields={}),
            "unparseable-networks": _compose_config_fixture(db_fields={"networks": 42}),
            "published-ports": _compose_config_fixture(db_fields={
                "networks": {"backend": None},
                "ports": [{"target": 5432, "published": "5432"}],
            }),
            "network-mode-host": _compose_config_fixture(db_fields={
                "networks": {"backend": None},
                "network_mode": "host",
            }),
            "backend-internal-false": _compose_config_fixture(
                networks={"backend": {"internal": False}},
            ),
            "backend-internal-string": _compose_config_fixture(
                networks={"backend": {"internal": "true"}},
            ),
            "backend-network-missing": _compose_config_fixture(networks={"frontend": None}),
        }
        for name, config in cases.items():
            with self.subTest(name=name):
                self.assertTrue(_database_network_boundary_problems(config))

    def test_database_network_documentation_guard_rejects_missing_boundaries(self):
        init_pg = "private Compose network boundary is the"
        operations = (
            "internal Compose network `backend` (`internal: true`)\n"
            "publishes no database port\n"
        )
        self.assertEqual(
            _database_network_documentation_problems(init_pg, operations), [],
        )
        cases = {
            "missing-init-guard": ("", operations),
            "missing-port-statement": (
                init_pg, operations.replace("publishes no database port", ""),
            ),
            "wrong-internal-wording": (
                init_pg, operations.replace("`internal: true`", "`internal: false`"),
            ),
        }
        for name, (broken_init, broken_operations) in cases.items():
            with self.subTest(name=name):
                self.assertTrue(
                    _database_network_documentation_problems(broken_init, broken_operations),
                )

    def test_compose_config_failure_is_explicit(self):
        with (
            mock.patch("subprocess.run", side_effect=FileNotFoundError),
            self.assertRaisesRegex(RuntimeError, "Docker Compose"),
        ):
            _run_compose_config(ROOT)
        failed = subprocess.CompletedProcess([], 1, "", "secret-stderr-sentinel")
        with (
            mock.patch("subprocess.run", return_value=failed),
            self.assertRaisesRegex(RuntimeError, "Exit 1") as caught,
        ):
            _run_compose_config(ROOT)
        self.assertNotIn("secret-stderr-sentinel", str(caught.exception))

    def test_compose_config_isolated_from_dotenv_and_secret_environment(self):
        with tempfile.TemporaryDirectory(prefix="imkerverein-compose-dotenv-") as temp_dir:
            project_dir = Path(temp_dir)
            (project_dir / "compose.production.yaml").write_text(
                "services:\n  example:\n    image: alpine\n", encoding="utf-8",
            )
            (project_dir / ".env").write_text(
                "COMPOSE_PROJECT_NAME=leaked-from-dotenv\n", encoding="utf-8",
            )
            with mock.patch("subprocess.run", wraps=subprocess.run) as run:
                config = _run_compose_config(project_dir)
            args, kwargs = run.call_args
            self.assertEqual(kwargs["cwd"], project_dir)
            self.assertLessEqual(set(kwargs["env"]), set(COMPOSE_ENV_KEYS))
            self.assertIn("--env-file", args[0])
            self.assertIn(os.devnull, args[0])
            self.assertEqual(config.get("name"), project_dir.name)

    def test_operations_script_locks_pauses_writers_and_is_fail_closed(self):
        ops = (PRODUCTION / "ops.sh").read_text(encoding="utf-8")
        lib = (PRODUCTION / "lib.sh").read_text(encoding="utf-8")
        self.assertIn("flock -n 9", lib)
        self.assertIn("stop worker app", ops)
        self.assertIn("stop worker app caddy", ops)
        self.assertIn("Backup created and verified", ops)
        self.assertIn("Pre-migration backup failed; no migration was run", ops)
        self.assertIn("Rollback refused: applied database migrations differ", ops)
        self.assertIn('confirm_required "restore-$IMKERVEREIN_INSTANCE_ID"', ops)
        self.assertIn('confirm_required "rollback-$IMKERVEREIN_INSTANCE_ID"', ops)
        self.assertIn("mail_outbox --quarantine-restored", ops)
        self.assertIn('[ "$restore_state" = "blocked" ]', ops)
        self.assertIn("Worker remains stopped until reconciliation", ops)
        self.assertIn("trap cleanup EXIT", ops)
        for forbidden in ("volume rm", "volume prune", "--volumes", "down -v", "docker system prune"):
            self.assertNotIn(forbidden, ops)

    def test_backup_encryption_is_required_and_verified(self):
        ops = (PRODUCTION / "ops.sh").read_text(encoding="utf-8")
        lib = (PRODUCTION / "lib.sh").read_text(encoding="utf-8")
        self.assertIn("BACKUP_DEST", lib)
        self.assertIn("BACKUP_PASSPHRASE_FILE", lib)
        self.assertIn("backup_crypto.py", lib)
        self.assertIn("run_backup_crypto encrypt", ops)
        self.assertIn("run_backup_crypto verify", ops)
        self.assertIn("backup.tar.gz.enc", ops)
        self.assertIn("manifest.json", ops)

    def test_production_compose_passes_operations_flag_fail_closed(self):
        compose = (ROOT / "compose.production.yaml").read_text(encoding="utf-8")
        env_example = (ROOT / ".env.production.example").read_text(encoding="utf-8")
        self.assertIn('IMKERVEREIN_OPERATIONS_ENABLED: "${IMKERVEREIN_OPERATIONS_ENABLED:-}"', compose)
        self.assertIn("IMKERVEREIN_OPERATIONS_ENABLED=\n", env_example)
        self.assertIn("production/ops.sh", (ROOT / "docs/INSTALLATION.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
